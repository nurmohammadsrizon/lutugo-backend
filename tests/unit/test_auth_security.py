import secrets
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException, Response
from starlette.requests import Request

import app.api.v1.routers.auth as auth_router
from app.core.config import Settings
from app.models.user import User
from app.schemas.auth import LoginRequest, PasswordRecoveryRequest, RefreshRequest
from app.services import auth as auth_service_module


class QueryField:
    def __eq__(self, value: object) -> object:
        return value


def make_request(path: str, headers: list[tuple[bytes, bytes]] | None = None) -> Request:
    return Request({
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": headers or [],
        "query_string": b"",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 1234),
        "scheme": "http",
        "http_version": "1.1",
    })


@pytest.mark.asyncio
async def test_refresh_rotation_preserves_original_session_expiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSession:
        def __init__(self, **values: object) -> None:
            self.values = values

        async def insert(self) -> None:
            return None

    monkeypatch.setattr(auth_service_module, "RefreshSession", FakeSession)
    created_at = datetime.now(UTC) - timedelta(days=4)
    expiry = datetime.now(UTC) + timedelta(days=12)
    service = auth_service_module.AuthService(object())  # type: ignore[arg-type]
    user = cast(User, SimpleNamespace(id="user-id"))

    _, _, session = await service._create_refresh(
        user,
        "127.0.0.1",
        "test-agent",
        family_id="family-id",
        session_id="session-id",
        created_at=created_at,
        expires_at=expiry,
    )

    assert session.values["session_id"] == "session-id"
    assert session.values["created_at"] == created_at
    assert session.values["expires_at"] == expiry


@pytest.mark.asyncio
async def test_logout_revokes_the_entire_refresh_family(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = SimpleNamespace(family_id="login-family")

    class FakeSession:
        token_hash = QueryField()
        user_id = QueryField()

        @classmethod
        async def find_one(cls, *_: object) -> SimpleNamespace:
            return record

    monkeypatch.setattr(auth_service_module, "RefreshSession", FakeSession)
    service = auth_service_module.AuthService(object())  # type: ignore[arg-type]
    revoked: list[tuple[str, bool]] = []

    async def revoke_family(family_id: str, *, reused: bool = True) -> None:
        revoked.append((family_id, reused))

    monkeypatch.setattr(service, "_revoke_family", revoke_family)

    await service.revoke_refresh("refresh-secret", "user-id")

    assert revoked == [("login-family", False)]


@pytest.mark.asyncio
async def test_registration_is_rate_limited_by_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    class LimitedRedis:
        async def incr(self, _: str) -> int:
            return 11

        async def expire(self, *_: object) -> bool:
            return True

    monkeypatch.setattr(auth_service_module.redis, "redis_client", LimitedRedis())
    service = auth_service_module.AuthService(object())  # type: ignore[arg-type]

    with pytest.raises(HTTPException) as exc_info:
        await service.register(
            "+8801712345678",
            "strong-password",
            "user@example.com",
            "127.0.0.1",
        )

    assert exc_info.value.status_code == 429


@pytest.mark.asyncio
async def test_change_password_verifies_current_password_and_revokes_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeCollection:
        updates: list[tuple[object, object]] = []

        async def update_many(self, query: object, update: object) -> None:
            self.updates.append((query, update))

    collection = FakeCollection()

    class FakeRefreshSession:
        @classmethod
        def get_pymongo_collection(cls) -> FakeCollection:
            return collection

    class FakeUser:
        id = "user-id"
        password_hash = "old-hash"
        token_version = 0
        saves = 0

        async def save(self) -> None:
            self.saves += 1

    async def run_inline(function, *args):
        return function(*args)

    monkeypatch.setattr(auth_service_module, "RefreshSession", FakeRefreshSession)
    monkeypatch.setattr(auth_service_module, "run_in_threadpool", run_inline)
    monkeypatch.setattr(
        auth_service_module,
        "verify_password",
        lambda candidate, _hashed: candidate == "correct-current-password",
    )
    monkeypatch.setattr(
        auth_service_module, "hash_password", lambda password: f"hashed:{password}"
    )
    service = auth_service_module.AuthService(object())  # type: ignore[arg-type]
    user = FakeUser()

    assert not await service.change_password(
        user, "incorrect-password", "new-strong-password"
    )
    assert collection.updates == []

    assert await service.change_password(
        user, "correct-current-password", "new-strong-password"
    )
    assert user.password_hash == "hashed:new-strong-password"
    assert user.token_version == 1
    assert user.saves == 1
    assert collection.updates == [
        (
            {"user_id": "user-id", "revoked": False},
            {"$set": {"revoked": True}},
        )
    ]


@pytest.mark.asyncio
async def test_email_password_reset_verifies_code_and_revokes_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeCollection:
        updates: list[tuple[object, object]] = []

        async def update_many(self, query: object, update: object) -> None:
            self.updates.append((query, update))

    collection = FakeCollection()
    user = SimpleNamespace(
        id="user-id",
        email="worker@example.com",
        password_hash="old-hash",
        token_version=0,
        saves=0,
    )

    async def save() -> None:
        user.saves += 1

    user.save = save

    class FakeUser:
        email = QueryField()

        @classmethod
        async def find_one(cls, _query: object) -> SimpleNamespace:
            return user

    class FakeRefreshSession:
        @classmethod
        def get_pymongo_collection(cls) -> FakeCollection:
            return collection

    class FakeOTPStore:
        verified: tuple[object, ...] = ()

        async def verify(self, *args: object, **kwargs: object) -> bool:
            self.verified = (*args, kwargs)
            return True

    async def run_inline(function, *args):
        return function(*args)

    monkeypatch.setattr(auth_service_module, "User", FakeUser)
    monkeypatch.setattr(auth_service_module, "RefreshSession", FakeRefreshSession)
    monkeypatch.setattr(auth_service_module, "run_in_threadpool", run_inline)
    monkeypatch.setattr(
        auth_service_module, "hash_password", lambda password: f"hashed:{password}"
    )
    service = auth_service_module.AuthService(object())  # type: ignore[arg-type]
    otp = FakeOTPStore()

    assert await service.reset_password_by_email(
        "worker@example.com", "123456", "new-strong-password", otp
    )
    assert otp.verified == (
        "worker@example.com",
        "123456",
        {"purpose": "password_reset", "identifier_type": "email"},
    )
    assert user.password_hash == "hashed:new-strong-password"
    assert user.token_version == 1
    assert user.saves == 1
    assert collection.updates == [
        (
            {"user_id": "user-id", "revoked": False},
            {"$set": {"revoked": True}},
        )
    ]


@pytest.mark.asyncio
async def test_password_recovery_request_sends_email_code_without_disclosing_unknown_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email_delivery: list[tuple[object, ...]] = []
    user_exists = True
    otp_instances: list[object] = []

    class FakeUser:
        email = QueryField()

        @classmethod
        async def find_one(cls, _query: object) -> object | None:
            return object() if user_exists else None

    class FakeOTPStore:
        def __init__(self, *_args: object) -> None:
            otp_instances.append(self)

        async def send(self, *args: object, **kwargs: object) -> str:
            self.sent = (*args, kwargs)
            return "123456"

        async def discard(self, *_args: object) -> None:
            return None

    async def run_inline(function, *args):
        return function(*args)

    monkeypatch.setattr(auth_router, "User", FakeUser)
    monkeypatch.setattr(auth_router, "OTPStore", FakeOTPStore)
    monkeypatch.setattr(auth_router.redis, "redis_client", object())
    monkeypatch.setattr(auth_router.settings, "environment", "development")
    monkeypatch.setattr(auth_router, "run_in_threadpool", run_inline)
    monkeypatch.setattr(
        auth_router,
        "send_password_reset_email",
        lambda *args: email_delivery.append(args),
    )
    request = make_request("/api/v1/auth/password/forgot")
    payload = PasswordRecoveryRequest(email="worker@example.com")

    response = await auth_router.request_password_reset(payload, request)
    assert response == {"status": "sent", "development_code": "123456"}
    assert email_delivery[0][1:] == ("worker@example.com", "123456")

    user_exists = False
    response = await auth_router.request_password_reset(payload, request)
    assert response == {"status": "sent"}
    assert len(otp_instances) == 1
    assert len(email_delivery) == 1


def test_refresh_cookie_is_http_only_secure_and_same_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth_router.settings, "environment", "production")
    response = Response()
    expires_at = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())

    auth_router._set_refresh_cookie(response, "refresh-secret", expires_at)

    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "SameSite=strict" in cookie
    assert "Path=/api/v1/auth" in cookie


@pytest.mark.asyncio
async def test_login_and_refresh_keep_refresh_token_out_of_response_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(auth_router.settings, "environment", "development")
    expires_at = int((datetime.now(UTC) + timedelta(days=30)).timestamp())

    async def login(*_: object) -> tuple[str, str, int, int]:
        return "access-token", "refresh-token", 900, expires_at

    async def refresh(*_: object) -> tuple[str, str, int, int]:
        return "new-access-token", "new-refresh-token", 900, expires_at

    monkeypatch.setattr(auth_router.auth_service, "login", login)
    monkeypatch.setattr(auth_router.auth_service, "refresh", refresh)
    login_response = Response()

    login_body = await auth_router.login(
        LoginRequest(email="user@example.com", password="valid-password"),
        make_request("/api/v1/auth/login"),
        login_response,
    )
    assert "refresh_token" not in login_body
    assert "HttpOnly" in login_response.headers["set-cookie"]

    refresh_response = Response()
    refresh_body = await auth_router.refresh(
        RefreshRequest(),
        make_request(
            "/api/v1/auth/refresh",
            [(b"cookie", b"lutugo_refresh=refresh-token")],
        ),
        refresh_response,
    )
    assert "refresh_token" not in refresh_body
    assert "new-refresh-token" in refresh_response.headers["set-cookie"]


def test_refresh_request_supports_cookie_only_sessions() -> None:
    assert RefreshRequest().refresh_token is None


def test_insecure_cross_site_refresh_cookie_configuration_is_rejected() -> None:
    with pytest.raises(RuntimeError, match="Cross-site refresh cookies require Secure"):
        Settings(
            environment="development",
            refresh_cookie_secure=False,
            refresh_cookie_samesite="none",
        )


def test_production_refresh_cookie_cannot_disable_secure() -> None:
    with pytest.raises(RuntimeError, match="Refresh cookies must be Secure in production"):
        Settings(
            environment="production",
            refresh_cookie_secure=False,
            secret_key="production-secret",
            data_encryption_key="production-encryption-key",
            jwt_private_key_pem="configured",
            jwt_public_key_pem="configured",
        )


def test_production_rejects_short_signing_secrets() -> None:
    with pytest.raises(RuntimeError, match="strong SECRET_KEY"):
        Settings(
            environment="production",
            refresh_cookie_secure=True,
            secret_key="too-short",
            data_encryption_key="a" * 32,
            jwt_private_key_pem="configured",
            jwt_public_key_pem="configured",
            _env_file=None,
        )


def test_production_accepts_matching_ed25519_keys_and_secure_service_urls() -> None:
    private_key = Ed25519PrivateKey.generate()
    private_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    public_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")

    settings = Settings(
        environment="production",
        refresh_cookie_secure=True,
        secret_key=secrets.token_hex(32),
        data_encryption_key=secrets.token_hex(32),
        jwt_private_key_pem=private_pem,
        jwt_public_key_pem=public_pem,
        smtp_host="smtp.example.test",
        smtp_username="sender@example.test",
        smtp_password=secrets.token_urlsafe(32),
        mongodb_uri="mongodb+srv://cluster.example/lutugo",
        mongodb_tls=True,
        redis_url="rediss://redis.example:6380/0",
        s3_endpoint_url="https://storage.example",
        allowed_hosts=["lutugo.example"],
        cors_origins=["https://lutugo.example"],
        _env_file=None,
    )

    assert settings.environment == "production"
