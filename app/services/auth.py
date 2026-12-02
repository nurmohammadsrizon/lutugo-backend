import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from app.core.jwt import JWTKeyManager
from app.core.password import hash_password, verify_password
from app.db import redis
from app.models.audit import AuditEvent
from app.models.session import RefreshSession
from app.models.user import User
from app.services.otp import OTPStore

_DUMMY_PASSWORD_HASH = hash_password("lutugo-invalid-account-password")


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class AuthService:
    REGISTER_IP_LIMIT = 10
    REGISTER_WINDOW_SECONDS = 3600

    def __init__(self, jwt_keys: JWTKeyManager, refresh_token_days: int = 30) -> None:
        self.jwt_keys = jwt_keys
        self.refresh_token_days = refresh_token_days

    @property
    def redis_client(self) -> Redis:
        if redis.redis_client is None:
            raise HTTPException(status_code=503, detail="Authentication service unavailable")
        return redis.redis_client

    async def register(
        self, phone: str, password: str, email: str | None, ip: str
    ) -> User:
        client = self.redis_client
        ip_digest = hashlib.sha256(ip.encode()).hexdigest()
        try:
            attempts = await client.incr(f"auth:register:ip:{ip_digest}")
            if attempts == 1:
                await client.expire(
                    f"auth:register:ip:{ip_digest}", self.REGISTER_WINDOW_SECONDS
                )
        except RedisError as exc:
            raise HTTPException(
                status_code=503, detail="Authentication service unavailable"
            ) from exc
        if attempts > self.REGISTER_IP_LIMIT:
            raise HTTPException(status_code=429, detail="Too many registration attempts")

        password_hash = await run_in_threadpool(hash_password, password)
        user = User(
            phone=phone,
            email=email.lower() if email else None,
            password_hash=password_hash,
        )
        try:
            await user.insert()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="Account already exists") from exc
        return user

    async def login(
        self, identity: str, password: str, ip: str, user_agent: str
    ) -> tuple[str, str, int, int]:
        normalized_identity = identity.strip().lower()
        identity_hash = hashlib.sha256(normalized_identity.encode()).hexdigest()
        rate_key = f"auth:login:failures:{identity_hash}"
        lock_key = f"auth:login:locked:{identity_hash}"
        client = self.redis_client
        try:
            if await client.exists(lock_key):
                raise HTTPException(status_code=429, detail="Invalid credentials")
            if "@" in normalized_identity:
                user = await User.find_one(User.email == normalized_identity)
            else:
                user = await User.find_one(User.phone == normalized_identity)
            valid_password = await run_in_threadpool(
                verify_password,
                password,
                user.password_hash if user else _DUMMY_PASSWORD_HASH,
            )
            if not user or not valid_password:
                failure_count = await client.incr(rate_key)
                if failure_count == 1:
                    await client.expire(rate_key, 86_400)
                if failure_count >= 5:
                    backoff_seconds = min(3600, 30 * (2 ** min(failure_count - 5, 7)))
                    await client.setex(lock_key, backoff_seconds, "1")
                await AuditEvent(
                    event="login_failed",
                    actor_id=str(user.id) if user else None,
                    ip_address=ip,
                    details={"identity_sha256": identity_hash},
                ).insert()
                raise HTTPException(status_code=401, detail="Invalid credentials")
            await client.delete(rate_key, lock_key)
        except RedisError as exc:
            raise HTTPException(
                status_code=503, detail="Authentication service unavailable"
            ) from exc
        if not user.is_active:
            raise HTTPException(status_code=403, detail="Account is inactive")
        if user.email and not user.email_verified:
            raise HTTPException(status_code=403, detail="Email verification required")
        if not user.email and not user.phone_verified:
            raise HTTPException(status_code=403, detail="Account verification required")
        jti = secrets.token_urlsafe(24)
        access, expires = self.jwt_keys.encode_access(
            str(user.id), user.roles, user.token_version, jti
        )
        await AuditEvent(
            event="login_succeeded",
            actor_id=str(user.id),
            ip_address=ip,
            details={},
        ).insert()
        refresh, _, session = await self._create_refresh(user, ip, user_agent)
        session.access_jti = jti
        session.access_expires_at = datetime.now(UTC) + timedelta(seconds=expires)
        await session.save()
        return access, refresh, expires, int(_as_utc(session.expires_at).timestamp())

    async def _create_refresh(
        self,
        user: User,
        ip: str,
        user_agent: str,
        family_id: str | None = None,
        session_id: str | None = None,
        created_at: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> tuple[str, str, RefreshSession]:
        raw = secrets.token_urlsafe(48)
        token_hash = hashlib.sha256(raw.encode()).hexdigest()
        now = datetime.now(UTC)
        family_id = family_id or secrets.token_urlsafe(24)
        session = RefreshSession(
            user_id=str(user.id),
            family_id=family_id,
            session_id=session_id or str(uuid4()),
            token_hash=token_hash,
            device_info=user_agent[:200],
            ip_address=ip,
            user_agent=user_agent,
            created_at=_as_utc(created_at) if created_at is not None else now,
            last_used_at=now,
            expires_at=_as_utc(expires_at)
            if expires_at is not None
            else now + timedelta(days=self.refresh_token_days),
        )
        await session.insert()
        return raw, family_id, session

    async def refresh(
        self, raw_refresh_token: str, ip: str, user_agent: str
    ) -> tuple[str, str, int, int]:
        token_hash = hashlib.sha256(raw_refresh_token.encode()).hexdigest()
        collection = RefreshSession.get_pymongo_collection()
        now = datetime.now(UTC)
        raw_session = await collection.find_one_and_update(
            {
                "token_hash": token_hash,
                "used": False,
                "revoked": False,
                "expires_at": {"$gt": now},
            },
            {"$set": {"used": True, "last_used_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        if raw_session is None:
            session = await RefreshSession.find_one(RefreshSession.token_hash == token_hash)
            if not session:
                raise HTTPException(status_code=401, detail="Refresh token is invalid")
            if session.used or session.revoked or session.reused:
                await self._revoke_family(session.family_id)
                raise HTTPException(status_code=401, detail="Refresh token reuse detected")
            if _as_utc(session.expires_at) <= now:
                raise HTTPException(status_code=401, detail="Refresh token is expired")
            raise HTTPException(status_code=401, detail="Refresh token is invalid")
        session = RefreshSession.model_validate(raw_session)
        user = await User.get(session.user_id)
        if not user or not user.is_active:
            raise HTTPException(status_code=403, detail="Account is inactive")
        session_expires_at = _as_utc(session.expires_at)
        jti = secrets.token_urlsafe(24)
        access, expires = self.jwt_keys.encode_access(
            str(user.id), user.roles, user.token_version, jti
        )
        raw, _, replacement = await self._create_refresh(
            user,
            ip,
            user_agent,
            family_id=session.family_id,
            session_id=session.session_id,
            created_at=session.created_at,
            expires_at=session_expires_at,
        )
        replacement.access_jti = jti
        replacement.access_expires_at = datetime.now(UTC) + timedelta(seconds=expires)
        await replacement.save()
        return access, raw, expires, int(session_expires_at.timestamp())

    async def revoke_refresh(self, raw_refresh_token: str, user_id: str) -> None:
        token_hash = hashlib.sha256(raw_refresh_token.encode()).hexdigest()
        session = await RefreshSession.find_one(
            RefreshSession.token_hash == token_hash,
            RefreshSession.user_id == user_id,
        )
        if session:
            await self._revoke_family(session.family_id, reused=False)

    async def revoke_access_token(self, jti: str, expires_at: int) -> None:
        remaining = expires_at - int(datetime.now(UTC).timestamp())
        if remaining <= 0:
            return
        try:
            await self.redis_client.setex(f"jwt:revoked:{jti}", remaining, "1")
        except RedisError as exc:
            raise HTTPException(
                status_code=503, detail="Authentication service unavailable"
            ) from exc

    async def list_sessions(self, user_id: str) -> list[RefreshSession]:
        sessions = await RefreshSession.find(
            RefreshSession.user_id == user_id,
            RefreshSession.revoked == False,
            RefreshSession.used == False,
            RefreshSession.expires_at > datetime.now(UTC),
        ).to_list()
        return sessions

    async def revoke_session(self, user_id: str, session_id: str) -> None:
        session = await RefreshSession.find_one(
            RefreshSession.user_id == user_id,
            RefreshSession.session_id == session_id,
        )
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found")
        await self._revoke_family(session.family_id, reused=False)

    async def revoke_all_sessions(self, user: User) -> None:
        await RefreshSession.get_pymongo_collection().update_many(
            {"user_id": str(user.id), "revoked": False},
            {"$set": {"revoked": True}},
        )
        user.token_version += 1
        await user.save()

    async def _revoke_family(self, family_id: str, *, reused: bool = True) -> None:
        sessions = await RefreshSession.find(RefreshSession.family_id == family_id).to_list()
        await RefreshSession.get_pymongo_collection().update_many(
            {"family_id": family_id},
            {"$set": {"revoked": True, "reused": reused}},
        )
        for session in sessions:
            if session.access_jti and session.access_expires_at:
                await self.revoke_access_token(
                    session.access_jti, int(_as_utc(session.access_expires_at).timestamp())
                )

    async def reset_password(
        self, phone: str, code: str, new_password: str, otp_store: OTPStore
    ) -> bool:
        if not await otp_store.verify(phone, code, purpose="password_reset"):
            return False
        user = await User.find_one(User.phone == phone)
        if user is None:
            return True
        await self._set_password_and_revoke_sessions(user, new_password)
        return True

    async def change_password(
        self, user: User, current_password: str, new_password: str
    ) -> bool:
        if not await run_in_threadpool(
            verify_password, current_password, user.password_hash
        ):
            return False
        await self._set_password_and_revoke_sessions(user, new_password)
        return True

    async def reset_password_by_email(
        self, email: str, code: str, new_password: str, otp_store: OTPStore
    ) -> bool:
        if not await otp_store.verify(
            email, code, purpose="password_reset", identifier_type="email"
        ):
            return False
        user = await User.find_one(User.email == email)
        if user is None:
            return True
        await self._set_password_and_revoke_sessions(user, new_password)
        return True

    async def _set_password_and_revoke_sessions(
        self, user: User, new_password: str
    ) -> None:
        user.password_hash = await run_in_threadpool(hash_password, new_password)
        await self.revoke_all_sessions(user)
