import pytest
from pydantic import ValidationError

from app.schemas.auth import (
    EmailVerificationRequest,
    PasswordChangeRequest,
    PasswordRecoveryConfirmRequest,
    RegisterRequest,
    VerifyEmailRequest,
)


def test_registration_requires_email() -> None:
    with pytest.raises(ValidationError):
        RegisterRequest(phone="+8801712345678", password="secure-password-01")


def test_email_verification_requires_six_digit_code() -> None:
    with pytest.raises(ValidationError):
        VerifyEmailRequest(email="worker@example.com", code="12345")

    assert EmailVerificationRequest(email="worker@example.com").email == "worker@example.com"


def test_password_change_requires_a_different_valid_password() -> None:
    with pytest.raises(ValidationError):
        PasswordChangeRequest(
            current_password="Strong-password-1",
            new_password="Strong-password-1",
        )

    with pytest.raises(ValidationError):
        PasswordRecoveryConfirmRequest(
            email="worker@example.com",
            code="12345",
            new_password="Strong-password-2",
        )
