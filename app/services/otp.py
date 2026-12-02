import hashlib
import hmac
import secrets
from collections.abc import Awaitable

from redis.asyncio import Redis


class OTPStore:
    DAILY_PHONE_LIMIT = 5
    DAILY_IP_LIMIT = 20

    def __init__(self, redis: Redis, secret: str) -> None:
        self.redis = redis
        self.secret = secret.encode()

    def _digest(self, value: str) -> str:
        return hmac.new(self.secret, value.encode(), hashlib.sha256).hexdigest()

    def _code_hash(self, phone: str, purpose: str, code: str) -> str:
        return self._digest(f"{phone}:{purpose}:{code}")

    async def send(
        self,
        phone: str,
        ip_address: str,
        purpose: str = "register",
        identifier_type: str = "phone",
    ) -> str:
        phone_key = self._digest(f"{identifier_type}:{phone}")
        ip_key = self._digest(f"ip:{ip_address}")
        daily_phone_key = f"otp:daily:{identifier_type}:{phone_key}"
        daily_ip_key = f"otp:daily:ip:{ip_key}"
        cooldown_key = f"otp:cooldown:{purpose}:{phone_key}"
        cooldown = await self.redis.get(cooldown_key)
        if cooldown:
            raise PermissionError("OTP resend cooldown")
        result = self.redis.eval(
            """
            local phone_count = redis.call('INCR', KEYS[1])
            if phone_count == 1 then redis.call('EXPIRE', KEYS[1], 86400) end
            local ip_count = redis.call('INCR', KEYS[2])
            if ip_count == 1 then redis.call('EXPIRE', KEYS[2], 86400) end
            if phone_count > tonumber(ARGV[1]) or ip_count > tonumber(ARGV[2]) then
                return 0
            end
            return 1
            """,
            2,
            daily_phone_key,
            daily_ip_key,
            str(self.DAILY_PHONE_LIMIT),
            str(self.DAILY_IP_LIMIT),
        )
        allowed = await result if isinstance(result, Awaitable) else result
        if not allowed:
            raise PermissionError("OTP daily limit exceeded")
        code = "".join(secrets.choice("0123456789") for _ in range(6))
        pipe = self.redis.pipeline(transaction=True)
        pipe.setex(f"otp:code:{purpose}:{phone_key}", 300, self._code_hash(phone, purpose, code))
        pipe.setex(f"otp:attempts:{purpose}:{phone_key}", 300, "0")
        pipe.setex(cooldown_key, 60, "1")
        await pipe.execute()
        return code

    async def verify(
        self,
        phone: str,
        code: str,
        purpose: str = "register",
        identifier_type: str = "phone",
    ) -> bool:
        phone_key = self._digest(f"{identifier_type}:{phone}")
        code_key = f"otp:code:{purpose}:{phone_key}"
        attempts_key = f"otp:attempts:{purpose}:{phone_key}"
        stored = await self.redis.get(code_key)
        if not stored:
            return False
        attempts_raw = await self.redis.get(attempts_key)
        attempts = int(attempts_raw or "0")
        if attempts >= 5:
            await self.redis.delete(code_key, attempts_key)
            return False
        await self.redis.incr(attempts_key)
        if not hmac.compare_digest(stored, self._code_hash(phone, purpose, code)):
            return False
        await self.redis.delete(code_key, attempts_key)
        return True

    async def discard(
        self, identifier: str, purpose: str, identifier_type: str
    ) -> None:
        identifier_key = self._digest(f"{identifier_type}:{identifier}")
        await self.redis.delete(
            f"otp:code:{purpose}:{identifier_key}",
            f"otp:attempts:{purpose}:{identifier_key}",
            f"otp:cooldown:{purpose}:{identifier_key}",
        )
