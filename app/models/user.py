from datetime import UTC, datetime
from typing import ClassVar, Literal

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel

UserRole = Literal["worker", "client", "moderator", "admin", "super_admin"]
DEFAULT_ROLES: list[UserRole] = ["client"]


class User(Document):
    phone: str
    email: str | None = None
    password_hash: str
    roles: list[UserRole] = Field(default_factory=lambda: list(DEFAULT_ROLES))
    interests: list[str] = Field(default_factory=list)
    phone_verified: bool = False
    email_verified: bool = False
    is_active: bool = True
    token_version: int = 0
    deleted_at: datetime | None = None
    verification_level: Literal[
        "unverified", "phone_verified", "email_verified", "nid_submitted", "nid_verified"
    ] = "unverified"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "users"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel(
                [("phone", ASCENDING)],
                unique=True,
                partialFilterExpression={"phone": {"$type": "string"}},
            ),
            IndexModel(
                [("email", ASCENDING)],
                unique=True,
                partialFilterExpression={"email": {"$type": "string"}},
            ),
        ]
