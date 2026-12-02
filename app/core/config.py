from functools import lru_cache
from typing import Literal
from urllib.parse import urlparse

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "LutuGo"
    environment: str = "development"
    debug: bool = False
    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_db_name: str = "lutugo"
    mongodb_tls: bool = False
    redis_url: str = "redis://localhost:6379/0"
    jwt_public_key_pem: str | None = None
    jwt_private_key_pem: str | None = None
    jwt_public_keys: dict[str, str] = Field(default_factory=dict)
    jwt_kid: str = "lutugo-ed25519-v1"
    jwt_issuer: str = "lutugo"
    jwt_audience: str = "lutugo-api"
    access_token_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_days: int = Field(default=30, ge=1, le=90)
    refresh_cookie_secure: bool | None = None
    refresh_cookie_samesite: Literal["strict", "lax", "none"] = "strict"
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )
    allowed_hosts: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1", "testserver"])
    trusted_proxy_ips: list[str] = Field(default_factory=list)
    body_size_limit_bytes: int = Field(default=1_048_576, ge=1024, le=50_000_000)
    file_upload_limit_bytes: int = Field(default=11_000_000, ge=1024, le=15_000_000)
    chat_new_conversations_daily_limit: int = Field(default=20, ge=1, le=500)
    profile_skills_max_per_user: int = Field(default=20, ge=1, le=100)
    education_entries_max_per_user: int = Field(default=10, ge=1, le=50)
    training_entries_max_per_user: int = Field(default=10, ge=1, le=50)
    request_id_header: str = "X-Request-ID"
    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    mail_from: str = "noreply@lutugo.local"
    mail_from_name: str = "LutuGO"
    secret_key: str = "development-only-secret-key"
    data_encryption_key: str = "development-only-key"
    s3_endpoint_url: str = "http://localhost:9000"
    s3_region: str = "us-east-1"
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_bucket: str = "lutugo-private"
    clamav_host: str = "localhost"
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    clamav_timeout_seconds: float = Field(default=10, gt=0, le=60)

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        secure_cookie = (
            self.refresh_cookie_secure
            if self.refresh_cookie_secure is not None
            else self.environment.lower() == "production"
        )
        if self.environment.lower() == "production" and not secure_cookie:
            raise RuntimeError("Refresh cookies must be Secure in production")
        if self.refresh_cookie_samesite == "none" and not secure_cookie:
            raise RuntimeError("Cross-site refresh cookies require Secure")
        if self.environment.lower() == "production":
            if self.debug:
                raise RuntimeError("DEBUG must be disabled in production")
            if (
                len(self.secret_key.encode("utf-8")) < 32
                or self.secret_key == "development-only-secret-key"
            ):
                raise RuntimeError("A strong SECRET_KEY of at least 32 bytes is required in production")
            if (
                len(self.data_encryption_key.encode("utf-8")) < 32
                or self.data_encryption_key == "development-only-key"
            ):
                raise RuntimeError("A strong DATA_ENCRYPTION_KEY of at least 32 bytes is required in production")
            if not self.jwt_private_key_pem or not self.jwt_public_key_pem:
                raise RuntimeError("JWT Ed25519 public and private keys are required in production")
            try:
                private_key = serialization.load_pem_private_key(
                    self.jwt_private_key_pem.encode("utf-8"),
                    password=None,
                )
                public_key = serialization.load_pem_public_key(
                    self.jwt_public_key_pem.encode("utf-8")
                )
            except (TypeError, ValueError, UnsupportedAlgorithm) as exc:
                raise RuntimeError("Production JWT keys must be valid Ed25519 PEM keys") from exc
            if not isinstance(private_key, Ed25519PrivateKey) or not isinstance(
                public_key, Ed25519PublicKey
            ):
                raise RuntimeError("Production JWT keys must use Ed25519")
            if private_key.public_key().public_bytes(
                serialization.Encoding.Raw,
                serialization.PublicFormat.Raw,
            ) != public_key.public_bytes(
                serialization.Encoding.Raw,
                serialization.PublicFormat.Raw,
            ):
                raise RuntimeError("Production JWT public and private keys do not match")
            if (
                not self.smtp_username
                or not self.smtp_password
                or self.smtp_host.lower() in {"localhost", "127.0.0.1", "::1"}
            ):
                raise RuntimeError("A production SMTP host, username, and password are required")
            if not self.mongodb_tls:
                raise RuntimeError("MongoDB TLS must be enabled in production")
            mongo_uri = urlparse(self.mongodb_uri)
            if (
                mongo_uri.scheme not in {"mongodb", "mongodb+srv"}
                or not mongo_uri.hostname
                or mongo_uri.hostname in {"localhost", "127.0.0.1", "::1"}
            ):
                raise RuntimeError("A remote or private-network MongoDB URI is required in production")
            redis_uri = urlparse(self.redis_url)
            if redis_uri.scheme != "rediss" or not redis_uri.hostname:
                raise RuntimeError("Redis TLS (rediss://) is required in production")
            s3_endpoint = urlparse(self.s3_endpoint_url)
            if s3_endpoint.scheme != "https" or not s3_endpoint.hostname:
                raise RuntimeError("HTTPS object storage is required in production")
            local_hosts = {"localhost", "127.0.0.1", "::1", "testserver", "*"}
            if any(
                not host.strip()
                or "*" in host
                or "://" in host
                or "/" in host
                for host in self.allowed_hosts
            ):
                raise RuntimeError("Production ALLOWED_HOSTS must contain exact hostnames")
            if not any(host.lower() not in local_hosts for host in self.allowed_hosts):
                raise RuntimeError("Production ALLOWED_HOSTS must include the public hostname")
            origins = [urlparse(origin) for origin in self.cors_origins]
            if not origins or any(
                origin.scheme != "https"
                or not origin.hostname
                or origin.hostname.lower() in local_hosts
                or origin.path
                or origin.params
                or origin.query
                or origin.fragment
                or origin.username
                or origin.password
                for origin in origins
            ):
                raise RuntimeError("Production CORS_ORIGINS must contain HTTPS public origins only")
            allowed_hosts = {host.lower() for host in self.allowed_hosts}
            if any(origin.hostname.lower() not in allowed_hosts for origin in origins if origin.hostname):
                raise RuntimeError("Each production CORS origin must match an ALLOWED_HOSTS entry")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
