from collections.abc import Awaitable, Callable
from functools import lru_cache

import jwt
from bson import ObjectId
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pymongo.errors import PyMongoError
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.core.jwt import JWTKeyManager
from app.db import redis
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


@lru_cache
def get_jwt_manager() -> JWTKeyManager:
    settings = get_settings()
    return JWTKeyManager(
        settings.jwt_issuer,
        settings.jwt_audience,
        settings.jwt_kid,
        settings.jwt_private_key_pem,
        settings.jwt_public_key_pem,
        settings.jwt_public_keys,
        settings.access_token_minutes,
    )


def _authentication_required() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _resolve_current_user(
    credentials: HTTPAuthorizationCredentials | None,
) -> User | None:
    if credentials is None:
        return None
    if credentials.scheme.lower() != "bearer":
        raise _authentication_required()
    try:
        claims = get_jwt_manager().decode_access(credentials.credentials)
    except jwt.PyJWTError as exc:
        raise _authentication_required() from exc

    subject = claims.get("sub")
    if not isinstance(subject, str) or not ObjectId.is_valid(subject):
        raise _authentication_required()
    client = redis.redis_client
    if client is None:
        raise HTTPException(status_code=503, detail="Authentication service unavailable")
    try:
        if await client.exists(f"jwt:revoked:{claims['jti']}"):
            raise _authentication_required()
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from exc
    try:
        user = await User.get(ObjectId(subject))
    except (PyMongoError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from exc
    if (
        user is None
        or not user.is_active
        or claims.get("token_version", 0) != user.token_version
        or claims.get("roles") != user.roles
    ):
        raise _authentication_required()
    return user


async def get_optional_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),  # noqa: B008
) -> User | None:
    return await _resolve_current_user(credentials)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),  # noqa: B008
) -> User:
    user = await _resolve_current_user(credentials)
    if user is None:
        raise _authentication_required()
    return user


def require_roles(*roles: str) -> Callable[..., Awaitable[User]]:
    async def dependency(user: User = Depends(get_current_user)) -> User:  # noqa: B008
        if not set(user.roles).intersection(roles):
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user

    return dependency
