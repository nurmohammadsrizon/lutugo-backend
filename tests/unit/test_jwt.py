from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.jwt import JWTKeyManager


def test_ed25519_access_token_round_trip() -> None:
    keys = JWTKeyManager("lutugo", "lutugo-api", "test-key")
    token, expires_in = keys.encode_access("507f1f77bcf86cd799439011", ["worker", "client"])
    claims = keys.decode_access(token)

    assert claims["sub"] == "507f1f77bcf86cd799439011"
    assert claims["type"] == "access"
    assert claims["roles"] == ["worker", "client"]
    assert expires_in == 900


def test_access_token_rejects_wrong_issuer_audience_and_type() -> None:
    keys = JWTKeyManager("lutugo", "lutugo-api", "test-key")
    now = datetime.now(UTC)
    cases = [
        {"iss": "attacker", "aud": "lutugo-api", "type": "access"},
        {"iss": "lutugo", "aud": "wrong-api", "type": "access"},
        {"iss": "lutugo", "aud": "lutugo-api", "type": "refresh"},
        {"iss": "lutugo", "aud": "lutugo-api", "type": "access", "exp": now - timedelta(seconds=1)},
    ]
    for override in cases:
        payload = {
            "sub": "507f1f77bcf86cd799439011",
            "roles": ["worker"],
            "jti": "token-id",
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=5),
            "iss": "lutugo",
            "aud": "lutugo-api",
        }
        payload.update(override)
        token = jwt.encode(payload, keys.private_key, algorithm="EdDSA", headers={"kid": "test-key"})
        with pytest.raises(jwt.PyJWTError):
            keys.decode_access(token)


def test_access_token_rejects_none_algorithm() -> None:
    keys = JWTKeyManager("lutugo", "lutugo-api", "test-key")
    token = jwt.encode({"sub": "123"}, key="", algorithm="none")

    with pytest.raises(jwt.PyJWTError):
        keys.decode_access(token)
