from datetime import UTC, datetime
from typing import ClassVar, Literal

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel


class FileAsset(Document):
    owner_id: str
    object_key: str
    purpose: Literal[
        "profile_photo",
        "portfolio",
        "gig_image",
        "job_attachment",
        "message_attachment",
        "nid_document",
        "profile_document",
        "skill_sample",
    ]
    content_type: Literal["image/jpeg", "image/png", "image/webp", "application/pdf"]
    filename: str | None = None
    private: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "file_assets"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("owner_id", ASCENDING), ("created_at", ASCENDING)]),
            IndexModel([("object_key", ASCENDING)], unique=True),
        ]
