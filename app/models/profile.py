from datetime import UTC, datetime
from typing import ClassVar, Literal

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel


class UserProfile(Document):
    user_id: str
    name_bn: str = ""
    name_en: str = ""
    bio_bn: str = ""
    bio_en: str = ""
    photo_key: str | None = None
    languages: list[str] = Field(default_factory=list)
    division_code: str | None = None
    district_code: str | None = None
    upazila_code: str | None = None
    location_point: dict[str, object] | None = None
    public_worker: bool = False
    skills: list[str] = Field(default_factory=list)
    legacy_skills: list[str] | None = None
    experience_years: int = 0
    hourly_rate_poisha: int | None = None
    daily_rate_poisha: int | None = None
    availability: Literal["available", "busy", "unavailable"] = "unavailable"
    portfolio: list[dict[str, str]] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "profiles"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("user_id", ASCENDING)], unique=True),
            IndexModel([("availability", ASCENDING), ("skills", ASCENDING)]),
            IndexModel([("location_point", "2dsphere")], sparse=True),
        ]
