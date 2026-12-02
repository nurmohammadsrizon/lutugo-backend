import os
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, EmailStr, Field, field_validator

from database.connection import mongodb
from secutiry.password import validate_password, verify_password

load_dotenv()

router = APIRouter(tags=["Login Manage"])


class CreateLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)

    @field_validator("password")
    @classmethod
    def enforce_bcrypt_password_limit(cls, password: str) -> str:
        return validate_password(password)


JWT_SECRET = os.getenv("JWT_SECRET_TOKEN")
JWT_ALGORITHM = "HS256"
SESSION_DURATION = timedelta(days=20)

if not JWT_SECRET:
    raise RuntimeError("JWT_SECRET_TOKEN is not set in .env")

@router.post("/auth/create_login")
def create_login(data: CreateLoginRequest):
    if mongodb.db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database not connected",
        )

    email = str(data.email).strip().lower()
    user = mongodb.db["users"].find_one({"email": email})
    stored_hash = user.get("password") if user else None
    if not isinstance(stored_hash, str) or not verify_password(data.password, stored_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.get("isVerified", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email address is not verified",
        )

    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "sub": str(user["user_id"]),
            "email": email,
            "account_type": user["account_type"],
            "iat": now,
            "exp": now + SESSION_DURATION,
            "jti": secrets.token_urlsafe(16),
        },
        JWT_SECRET,
        algorithm=JWT_ALGORITHM,
    )

    return {
        "status": True,
        "message": "Login successful",
        "token_type": "bearer",
        "expires_in": int(SESSION_DURATION.total_seconds()),
        "token": token,
    }
