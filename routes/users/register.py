import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal
import requests
import jwt
from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, EmailStr, Field, field_validator

from database.connection import mongodb
from secutiry.password import hash_password, validate_password

load_dotenv()
BACKEND_URL = os.getenv("BACKEND_URL")
JWT_SECRET = os.getenv("JWT_SECRET_TOKEN")
if not JWT_SECRET:
    raise RuntimeError("JWT_SECRET_TOKEN is not set in .env")
ALGORITHM = "HS256"

router = APIRouter(tags=["Registration Progress"])


class RegistrationRequestSchema(BaseModel):
    username: str = Field(min_length=3, max_length=30)
    email: EmailStr
    password: str = Field(min_length=8)
    age: int = Field(ge=15, le=70)
    phone_number: str = Field(pattern=r"^01[3-9]\d{8}$")  # 11-digit BD mobile
    account_type: Literal["seller", "buyer"]

    @field_validator("password")
    @classmethod
    def enforce_bcrypt_password_limit(cls, password: str) -> str:
        return validate_password(password)


def create_user_token(user_id: str, email: str, account_type: str) -> str:
    payload = {
        "sub": user_id,
        "email": email,
        "account_type": account_type,
        "exp": datetime.now(timezone.utc) + timedelta(days=7),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=ALGORITHM)

def verify_user(email):
    if mongodb.db is None:
        raise HTTPException(status_code=503, detail="Database not connected")

    users = mongodb.db["users"]
    result = users.update_one(
        {"email": email.lower()},
        {"$set": {"isVerified": True}},
    )
    return result.matched_count > 0
    
        
@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(data: RegistrationRequestSchema):
    if mongodb.db is None:
        raise HTTPException(status_code=503, detail="Database not connected")

    users = mongodb.db["users"]
    email = data.email.lower().strip()

    if users.find_one({"email": email}):
        raise HTTPException(status_code=409, detail="Email already registered")

    user_id = str(uuid.uuid4())
    hashed_pw = hash_password(data.password)

    users.insert_one({
        "user_id": user_id,
        "username": data.username,
        "email": email,
        "password": hashed_pw,
        "age": data.age,
        "phone_number": data.phone_number,
        "account_type": data.account_type,
        "isVerified": False,
        "created_at": datetime.now(timezone.utc),
    })

    token = create_user_token(user_id, email, data.account_type)

    return {
        "status": True,
        "message": "User registered successfully",
        "token": token,
    }

# Activate account
class ActivateAccountRequestSchema(BaseModel):
    email: EmailStr
    otp: str
@router.post("/security/activate")
def activate_account(data: ActivateAccountRequestSchema):
    if not BACKEND_URL:
        raise HTTPException(status_code=503, detail="BACKEND_URL is not configured")

    url = f"{BACKEND_URL.rstrip('/')}/verify-code"
    try:
        response = requests.post(
            url,
            json={"email": data.email.lower(), "code": data.otp},
            timeout=10,
        )
    except requests.Timeout as exc:
        raise HTTPException(
            status_code=504,
            detail="Verification service timed out",
        ) from exc
    except requests.RequestException as exc:
        raise HTTPException(
            status_code=502,
            detail="Could not reach verification service",
        ) from exc

    try:
        verification_result = response.json()
    except requests.exceptions.JSONDecodeError as exc:
        raise HTTPException(
            status_code=502,
            detail="Verification service returned an invalid response",
        ) from exc

    if not isinstance(verification_result, dict):
        raise HTTPException(
            status_code=502,
            detail="Verification service returned an invalid response",
        )

    if not response.ok:
        status_code = response.status_code if response.status_code < 500 else 502
        raise HTTPException(
            status_code=status_code,
            detail=verification_result.get("detail", "Code verification failed"),
        )

    if verification_result.get("status") is not True:
        return {
            "status": False,
            "message": "Could not activate the account",
        }

    if verify_user(data.email):
        return {
            "status": True,
            "message": "Account successfully verified",
        }

    return {
        "status": False,
        "message": "No account found for this email",
    }
