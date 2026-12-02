import pytest

from app.services.otp import OTPStore


class FakeRedis:
    def __init__(self, value: str | dict[str, str], attempts: int = 0) -> None:
        self.value = value
        self.attempts = attempts
        self.deleted: list[str] = []

    async def get(self, key: str) -> str | None:
        if ":code:" in key:
            return self.value.get(key) if isinstance(self.value, dict) else self.value
        if ":attempts:" in key:
            return str(self.attempts)
        return None

    async def incr(self, key: str) -> int:
        self.attempts += 1
        return self.attempts

    async def delete(self, *keys: str) -> int:
        self.deleted.extend(keys)
        return len(keys)


@pytest.mark.asyncio
async def test_otp_is_bound_to_phone_and_purpose() -> None:
    otp = OTPStore(FakeRedis(""), "test-secret")
    correct = otp._code_hash("+8801712345678", "register", "123456")
    redis = FakeRedis(correct)
    otp = OTPStore(redis, "test-secret")

    assert await otp.verify("+8801712345678", "123456", "register")
    assert not await otp.verify("+8801712345678", "123456", "password_reset")


@pytest.mark.asyncio
async def test_email_verification_code_uses_email_identity_namespace() -> None:
    email = "worker@example.com"
    code = "654321"
    otp = OTPStore(FakeRedis(""), "test-secret")
    key = otp._digest(f"email:{email}")
    redis = FakeRedis(
        {
            f"otp:code:email_verification:{key}": otp._code_hash(
                email, "email_verification", code
            )
        }
    )
    otp = OTPStore(redis, "test-secret")

    assert await otp.verify(
        email, code, purpose="email_verification", identifier_type="email"
    )
    assert not await otp.verify(
        email, code, purpose="email_verification", identifier_type="phone"
    )


@pytest.mark.asyncio
async def test_otp_attempts_are_limited() -> None:
    otp = OTPStore(FakeRedis("stored", attempts=5), "test-secret")

    assert not await otp.verify("+8801712345678", "000000")
