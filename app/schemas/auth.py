from typing import Literal

from pydantic import EmailStr, Field, field_validator, model_validator

from app.core.input_validation import BANGLADESH_PHONE_RE, StrictModel
from app.core.password import validate_password


class RegisterRequest(StrictModel):
    phone: str = Field(min_length=14, max_length=14)
    password: str = Field(min_length=8, max_length=128)
    email: EmailStr

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        if not BANGLADESH_PHONE_RE.fullmatch(value):
            raise ValueError("Invalid Bangladesh phone number")
        return value

    @field_validator("password")
    @classmethod
    def enforce_password_policy(cls, value: str) -> str:
        return validate_password(value)


class LoginRequest(StrictModel):
    phone: str | None = Field(default=None, min_length=14, max_length=14)
    email: EmailStr | None = None
    password: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def require_one_identity(self) -> "LoginRequest":
        if (self.phone is None) == (self.email is None):
            raise ValueError("Provide either phone or email")
        if self.phone is not None and not BANGLADESH_PHONE_RE.fullmatch(self.phone):
            raise ValueError("Invalid Bangladesh phone number")
        return self


class OTPRequest(StrictModel):
    phone: str = Field(min_length=14, max_length=14)
    purpose: Literal["register", "password_reset"] = "register"

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        if not BANGLADESH_PHONE_RE.fullmatch(value):
            raise ValueError("Invalid Bangladesh phone number")
        return value


class EmailVerificationRequest(StrictModel):
    email: EmailStr


class VerifyEmailRequest(EmailVerificationRequest):
    code: str = Field(pattern=r"^\d{6}$")


class VerifyOTPRequest(OTPRequest):
    code: str = Field(pattern=r"^\d{6}$")


class PasswordResetRequest(StrictModel):
    phone: str = Field(min_length=14, max_length=14)
    code: str = Field(pattern=r"^\d{6}$")
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        if not BANGLADESH_PHONE_RE.fullmatch(value):
            raise ValueError("Invalid Bangladesh phone number")
        return value

    @field_validator("new_password")
    @classmethod
    def enforce_password_policy(cls, value: str) -> str:
        return validate_password(value)


class PasswordChangeRequest(StrictModel):
    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def enforce_password_policy(cls, value: str) -> str:
        return validate_password(value)

    @model_validator(mode="after")
    def require_new_password(self) -> "PasswordChangeRequest":
        if self.current_password == self.new_password:
            raise ValueError("New password must be different from the current password")
        return self


class PasswordRecoveryRequest(StrictModel):
    email: EmailStr


class PasswordRecoveryConfirmRequest(StrictModel):
    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$")
    new_password: str = Field(min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def enforce_password_policy(cls, value: str) -> str:
        return validate_password(value)


class RefreshRequest(StrictModel):
    refresh_token: str | None = Field(default=None, min_length=32, max_length=512)


class TokenResponse(StrictModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    session_expires_at: int
