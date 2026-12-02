import secrets
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey


class JWTKeyManager:
    def __init__(
        self,
        issuer: str,
        audience: str,
        kid: str,
        private_key_pem: str | None = None,
        public_key_pem: str | None = None,
        public_keys: dict[str, str] | None = None,
        access_token_minutes: int = 15,
    ) -> None:
        self.issuer = issuer
        self.audience = audience
        self.kid = kid
        self.access_token_minutes = access_token_minutes
        if private_key_pem:
            private_key = serialization.load_pem_private_key(
                private_key_pem.encode(), password=None
            )
            if not isinstance(private_key, Ed25519PrivateKey):
                raise ValueError("JWT private key must use Ed25519")
            self.private_key: Ed25519PrivateKey = private_key
            self.public_key = (
                serialization.load_pem_public_key(public_key_pem.encode())
                if public_key_pem
                else private_key.public_key()
            )
        elif public_key_pem:
            raise ValueError("A JWT private key is required when configuring a public key")
        else:
            self.private_key = Ed25519PrivateKey.generate()
            self.public_key = self.private_key.public_key()
        if not isinstance(self.public_key, Ed25519PublicKey):
            raise TypeError("JWT public key must use Ed25519")
        self.public_keys: dict[str, Ed25519PublicKey] = {kid: self.public_key}
        for key_id, pem in (public_keys or {}).items():
            key = serialization.load_pem_public_key(pem.encode())
            if not isinstance(key, Ed25519PublicKey):
                raise TypeError(f"JWT public key {key_id!r} must use Ed25519")
            self.public_keys[key_id] = key

    def encode_access(
        self,
        user_id: str,
        roles: Sequence[str],
        token_version: int = 0,
        jti: str | None = None,
    ) -> tuple[str, int]:
        now = datetime.now(UTC)
        lifetime = timedelta(minutes=self.access_token_minutes)
        payload = {
            "sub": user_id,
            "roles": roles,
            "token_version": token_version,
            "jti": jti or secrets.token_urlsafe(24),
            "type": "access",
            "iat": now,
            "exp": now + lifetime,
            "iss": self.issuer,
            "aud": self.audience,
        }
        token = jwt.encode(payload, self.private_key, algorithm="EdDSA", headers={"kid": self.kid})
        return token, int(lifetime.total_seconds())

    def decode_access(self, token: str) -> dict[str, Any]:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "EdDSA":
            raise jwt.InvalidAlgorithmError("Unexpected JWT signing algorithm")
        kid = header.get("kid")
        if not isinstance(kid, str) or kid not in self.public_keys:
            raise jwt.InvalidTokenError("Unknown JWT key ID")
        claims = jwt.decode(
            token,
            self.public_keys[kid],
            algorithms=["EdDSA"],
            issuer=self.issuer,
            audience=self.audience,
            options={"require": ["sub", "jti", "type", "iat", "exp", "iss", "aud"]},
        )
        if claims.get("type") != "access":
            raise jwt.InvalidTokenError("Unexpected JWT token type")
        if not isinstance(claims.get("roles"), list) or not all(
            isinstance(role, str) for role in claims["roles"]
        ):
            raise jwt.InvalidTokenError("Invalid JWT roles claim")
        return claims
