from datetime import UTC, datetime
from typing import ClassVar, Literal

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel


class SkillCatalog(Document):
    slug: str
    name_en: str
    name_bn: str
    category_slug: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    active: bool = True
    created_by: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "skill_catalog"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("slug", ASCENDING)], unique=True),
            IndexModel([("active", ASCENDING), ("category_slug", ASCENDING)]),
        ]


class SkillSuggestion(Document):
    name_en: str
    name_bn: str
    normalized_name: str
    category_slug: str | None = None
    submitted_by: str
    status: Literal["pending", "approved", "rejected"] = "pending"
    reviewed_by: str | None = None
    review_note: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    reviewed_at: datetime | None = None

    class Settings:
        name = "skill_suggestions"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("normalized_name", ASCENDING)], unique=True),
            IndexModel([("status", ASCENDING), ("created_at", ASCENDING)]),
        ]


class UserSkill(Document):
    user_id: str
    skill_catalog_id: str | None = None
    custom_name_en: str | None = None
    custom_name_bn: str | None = None
    normalized_name: str
    category_slug: str | None = None
    proficiency: Literal["beginner", "intermediate", "advanced", "expert"] = "intermediate"
    years_experience: int = 0
    rate_poisha: int | None = None
    description: str = ""
    sample_file_ids: list[str] = Field(default_factory=list)
    video_links: list[str] = Field(default_factory=list)
    certificate_file_id: str | None = None
    status: Literal["pending", "approved", "rejected"] = "pending"
    verified: bool = False
    verification_status: Literal["pending", "verified", "rejected"] = "pending"
    featured: bool = False
    display_order: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "user_skills"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("user_id", ASCENDING), ("normalized_name", ASCENDING)], unique=True),
            IndexModel([("user_id", ASCENDING), ("status", ASCENDING), ("display_order", ASCENDING)]),
            IndexModel([("skill_catalog_id", ASCENDING), ("status", ASCENDING)]),
        ]


class EducationEntry(Document):
    user_id: str
    level: Literal[
        "secondary",
        "higher_secondary",
        "diploma",
        "bachelors",
        "masters",
        "doctorate",
        "other",
    ]
    institution: str
    field_of_study: str
    start_year: int
    end_year: int | None = None
    ongoing: bool = False
    result: str | None = None
    description: str = ""
    visibility: Literal["public", "clients_only", "private"] = "public"
    certificate_file_id: str | None = None
    verification_status: Literal["pending", "verified", "rejected"] = "pending"
    verified_by: str | None = None
    verification_note: str | None = None
    verified_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "education_entries"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("user_id", ASCENDING), ("start_year", ASCENDING)]),
            IndexModel([("user_id", ASCENDING), ("visibility", ASCENDING)]),
            IndexModel([("verification_status", ASCENDING), ("created_at", ASCENDING)]),
        ]


class TrainingEntry(Document):
    user_id: str
    name: str
    provider: str
    completion_year: int
    credential_id: str | None = None
    credential_url: str | None = None
    description: str = ""
    visibility: Literal["public", "clients_only", "private"] = "public"
    certificate_file_id: str | None = None
    verification_status: Literal["pending", "verified", "rejected"] = "pending"
    verified_by: str | None = None
    verification_note: str | None = None
    verified_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "training_entries"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("user_id", ASCENDING), ("completion_year", ASCENDING)]),
            IndexModel([("user_id", ASCENDING), ("visibility", ASCENDING)]),
            IndexModel([("verification_status", ASCENDING), ("created_at", ASCENDING)]),
        ]
