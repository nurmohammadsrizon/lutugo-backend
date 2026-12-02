import hashlib
import smtplib
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_current_user, get_jwt_manager
from app.core.config import get_settings
from app.db import redis
from app.models.user import User
from app.schemas.auth import (
    EmailVerificationRequest,
    LoginRequest,
    OTPRequest,
    PasswordChangeRequest,
    PasswordRecoveryConfirmRequest,
    PasswordRecoveryRequest,
    PasswordResetRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    VerifyEmailRequest,
    VerifyOTPRequest,
)
from app.services.auth import AuthService
from app.services.email import send_password_reset_email, send_verification_email
from app.services.otp import OTPStore

router = APIRouter(prefix="/auth", tags=["Authentication"])
settings = get_settings()
auth_service = AuthService(get_jwt_manager(), settings.refresh_token_days)
REFRESH_COOKIE_NAME = "lutugo_refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth"


def _set_refresh_cookie(response: Response, refresh_token: str, expires_at: int) -> None:
    max_age = max(0, expires_at - int(datetime.now(UTC).timestamp()))
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=max_age,
        expires=datetime.fromtimestamp(expires_at, UTC),
        httponly=True,
        secure=(
            settings.refresh_cookie_secure
            if settings.refresh_cookie_secure is not None
            else settings.environment.lower() == "production"
        ),
        samesite=settings.refresh_cookie_samesite,
        path=REFRESH_COOKIE_PATH,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        httponly=True,
        secure=(
            settings.refresh_cookie_secure
            if settings.refresh_cookie_secure is not None
            else settings.environment.lower() == "production"
        ),
        samesite=settings.refresh_cookie_samesite,
        path=REFRESH_COOKIE_PATH,
    )


def _utc_datetime(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, request: Request) -> dict[str, object]:
    user = await auth_service.register(
        payload.phone,
        payload.password,
        payload.email,
        request.client.host if request.client else "",
    )
    return {
        "status": "registered",
        "user_id": str(user.id),
        "email_verified": user.email_verified,
    }


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest, request: Request, response: Response
) -> dict[str, object]:
    access, refresh, expires, session_expires_at = await auth_service.login(
        payload.phone or str(payload.email),
        payload.password,
        request.client.host if request.client else "",
        request.headers.get("user-agent", ""),
    )
    _set_refresh_cookie(response, refresh, session_expires_at)
    return {
        "access_token": access,
        "expires_in": expires,
        "session_expires_at": session_expires_at,
    }


@router.post("/otp/send", status_code=status.HTTP_202_ACCEPTED)
async def send_otp(payload: OTPRequest, request: Request) -> dict[str, str]:
    if payload.purpose == "register":
        raise HTTPException(
            status_code=400,
            detail="Use email verification to confirm a new account",
        )
    if redis.redis_client is None:
        raise RuntimeError("Redis is not initialized")
    otp = OTPStore(redis.redis_client, get_settings().secret_key)
    try:
        code = await otp.send(
            payload.phone,
            request.client.host if request.client else "unknown",
            payload.purpose,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    response = {"status": "sent"}
    if settings.environment != "production":
        response["development_code"] = code
    return response


@router.post("/otp/verify")
async def verify_otp(payload: VerifyOTPRequest) -> dict[str, str]:
    if payload.purpose == "register":
        raise HTTPException(
            status_code=400,
            detail="Use email verification to confirm a new account",
        )
    raise HTTPException(
        status_code=400,
        detail="Use password reset to verify password recovery codes",
    )


@router.post("/email/send", status_code=status.HTTP_202_ACCEPTED)
async def send_email_verification(
    payload: EmailVerificationRequest,
    request: Request,
) -> dict[str, str]:
    if redis.redis_client is None:
        raise HTTPException(status_code=503, detail="Authentication service unavailable")
    email = str(payload.email).lower()
    user = await User.find_one(User.email == email)
    response = {"status": "sent"}
    if user is None or user.email_verified:
        return response
    otp = OTPStore(redis.redis_client, settings.secret_key)
    try:
        code = await otp.send(
            email,
            request.client.host if request.client else "unknown",
            purpose="email_verification",
            identifier_type="email",
        )
    except PermissionError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    try:
        await run_in_threadpool(send_verification_email, settings, email, code)
    except (OSError, smtplib.SMTPException) as exc:
        await otp.discard(email, "email_verification", "email")
        raise HTTPException(status_code=503, detail="Email delivery is unavailable") from exc
    if settings.environment != "production":
        response["development_code"] = code
    return response


@router.post("/email/verify")
async def verify_email(payload: VerifyEmailRequest) -> dict[str, str]:
    if redis.redis_client is None:
        raise HTTPException(status_code=503, detail="Authentication service unavailable")
    email = str(payload.email).lower()
    otp = OTPStore(redis.redis_client, settings.secret_key)
    if not await otp.verify(
        email,
        payload.code,
        purpose="email_verification",
        identifier_type="email",
    ):
        raise HTTPException(status_code=400, detail="Invalid or expired code")
    user = await User.find_one(User.email == email)
    if user is None:
        raise HTTPException(status_code=400, detail="Invalid or expired code")
    user.email_verified = True
    if user.verification_level in {"unverified", "phone_verified"}:
        user.verification_level = "email_verified"
    await user.save()
    return {"status": "verified"}


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    payload: RefreshRequest, request: Request, response: Response
) -> dict[str, object]:
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME) or payload.refresh_token
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token is required")
    access, replacement_token, expires, session_expires_at = await auth_service.refresh(
        refresh_token,
        request.client.host if request.client else "",
        request.headers.get("user-agent", ""),
    )
    _set_refresh_cookie(response, replacement_token, session_expires_at)
    return {
        "access_token": access,
        "expires_in": expires,
        "session_expires_at": session_expires_at,
    }


@router.post("/logout")
async def logout(
    payload: RefreshRequest,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, str]:
    authorization = request.headers.get("authorization", "")
    scheme, _, access_token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not access_token:
        raise HTTPException(status_code=401, detail="Authentication required")
    claims = get_jwt_manager().decode_access(access_token)
    await auth_service.revoke_access_token(claims["jti"], claims["exp"])
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME) or payload.refresh_token
    if refresh_token:
        await auth_service.revoke_refresh(refresh_token, str(user.id))
    _clear_refresh_cookie(response)
    return {"status": "logged_out"}


@router.get("/sessions")
async def sessions(
    request: Request,
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[dict[str, Any]]:
    records = await auth_service.list_sessions(str(user.id))
    current_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    current_hash = (
        hashlib.sha256(current_refresh.encode()).hexdigest() if current_refresh else None
    )
    return [
        {
            "session_id": record.session_id,
            "device_info": record.device_info or record.user_agent,
            "ip_address": record.ip_address,
            "user_agent": record.user_agent,
            "created_at": _utc_datetime(record.created_at),
            "last_used_at": _utc_datetime(record.last_used_at),
            "expires_at": _utc_datetime(record.expires_at),
            "is_current": record.token_hash == current_hash,
        }
        for record in records
    ]


@router.delete("/sessions/{session_id}")
async def revoke_session(
    session_id: str, user: User = Depends(get_current_user)  # noqa: B008
) -> dict[str, str]:
    await auth_service.revoke_session(str(user.id), session_id)
    return {"status": "session_revoked"}


@router.post("/logout-all")
async def logout_all(
    response: Response,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, str]:
    await auth_service.revoke_all_sessions(user)
    _clear_refresh_cookie(response)
    return {"status": "logged_out"}


@router.post("/password/reset")
async def reset_password(payload: PasswordResetRequest) -> dict[str, str]:
    if redis.redis_client is None:
        raise HTTPException(status_code=503, detail="Authentication service unavailable")
    otp = OTPStore(redis.redis_client, settings.secret_key)
    if not await auth_service.reset_password(
        payload.phone,
        payload.code,
        payload.new_password,
        otp,
    ):
        raise HTTPException(status_code=400, detail="Invalid or expired code")
    return {"status": "password_reset"}


@router.post("/password/change")
async def change_password(
    payload: PasswordChangeRequest,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, str]:
    if not await auth_service.change_password(
        user, payload.current_password, payload.new_password
    ):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    return {"status": "password_changed"}


@router.post("/password/forgot", status_code=status.HTTP_202_ACCEPTED)
async def request_password_reset(
    payload: PasswordRecoveryRequest,
    request: Request,
) -> dict[str, str]:
    if redis.redis_client is None:
        raise HTTPException(status_code=503, detail="Authentication service unavailable")
    email = str(payload.email).lower()
    user = await User.find_one(User.email == email)
    response = {"status": "sent"}
    if user is None:
        return response

    otp = OTPStore(redis.redis_client, settings.secret_key)
    try:
        code = await otp.send(
            email,
            request.client.host if request.client else "unknown",
            purpose="password_reset",
            identifier_type="email",
        )
    except PermissionError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    try:
        await run_in_threadpool(send_password_reset_email, settings, email, code)
    except (OSError, smtplib.SMTPException) as exc:
        await otp.discard(email, "password_reset", "email")
        raise HTTPException(status_code=503, detail="Email delivery is unavailable") from exc
    if settings.environment != "production":
        response["development_code"] = code
    return response


@router.post("/password/reset-email")
async def reset_password_by_email(
    payload: PasswordRecoveryConfirmRequest,
) -> dict[str, str]:
    if redis.redis_client is None:
        raise HTTPException(status_code=503, detail="Authentication service unavailable")
    otp = OTPStore(redis.redis_client, settings.secret_key)
    if not await auth_service.reset_password_by_email(
        str(payload.email).lower(), payload.code, payload.new_password, otp
    ):
        raise HTTPException(status_code=400, detail="Invalid or expired code")
    return {"status": "password_reset"}
