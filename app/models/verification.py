from datetime import UTC, datetime
from typing import ClassVar, Literal

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel


class VerificationRequest(Document):
    user_id: str
    encrypted_nid: str
    private_image_key: str
    status: Literal["pending", "approved", "rejected"] = "pending"
    reviewer_id: str | None = None
    review_note: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    reviewed_at: datetime | None = None

    class Settings:
        name = "verification_requests"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("user_id", ASCENDING), ("status", ASCENDING)]),
            IndexModel([("created_at", ASCENDING)]),
        ]
