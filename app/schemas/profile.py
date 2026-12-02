from typing import Literal

from pydantic import Field, field_validator

from app.core.input_validation import StrictModel


class PointInput(StrictModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class ProfileUpdate(StrictModel):
    name_bn: str | None = Field(default=None, max_length=120)
    name_en: str | None = Field(default=None, max_length=120)
    bio_bn: str | None = Field(default=None, max_length=2000)
    bio_en: str | None = Field(default=None, max_length=2000)
    photo_key: str | None = Field(default=None, max_length=200)
    languages: list[str] | None = Field(default=None, max_length=10)
    division_code: str | None = Field(default=None, max_length=12)
    district_code: str | None = Field(default=None, max_length=12)
    upazila_code: str | None = Field(default=None, max_length=12)
    point: PointInput | None = None
    skills: list[str] | None = Field(default=None, max_length=50)
    experience_years: int | None = Field(default=None, ge=0, le=80)
    hourly_rate_poisha: int | None = Field(default=None, ge=0, le=10_000_000_000)
    daily_rate_poisha: int | None = Field(default=None, ge=0, le=10_000_000_000)
    availability: Literal["available", "busy", "unavailable"] | None = None
    portfolio: list[dict[str, str]] | None = Field(default=None, max_length=20)

    @field_validator("languages", "skills")
    @classmethod
    def validate_list_values(cls, values: list[str] | None) -> list[str] | None:
        if values is not None and any(not item.strip() or len(item) > 80 for item in values):
            raise ValueError("List values must be non-empty and at most 80 characters")
        return values


class InterestsUpdate(StrictModel):
    interests: list[str] = Field(min_length=1, max_length=10)

    @field_validator("interests")
    @classmethod
    def require_unique_interests(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("Interests must be unique")
        return values


class ProfileResponse(StrictModel):
    user_id: str
    public_worker: bool
    name_bn: str
    name_en: str
    bio_bn: str
    bio_en: str
    photo_key: str | None
    languages: list[str]
    division_code: str | None
    district_code: str | None
    upazila_code: str | None
    skills: list[str]
    experience_years: int
    hourly_rate_poisha: int | None
    daily_rate_poisha: int | None
    availability: str
    portfolio: list[dict[str, str]]
    verification_level: Literal[
        "unverified", "phone_verified", "email_verified", "nid_submitted", "nid_verified"
    ]


class ProfileSearchResult(StrictModel):
    items: list[ProfileResponse]
    next_cursor: str | None


class RoleActivation(StrictModel):
    role: Literal["worker", "client"]


class NIDSubmission(StrictModel):
    nid_number: str = Field(min_length=10, max_length=20, pattern=r"^[0-9]{10,20}$")
    file_id: str = Field(min_length=24, max_length=24)


class VerificationDecision(StrictModel):
    decision: Literal["approved", "rejected"]
    note: str = Field(min_length=1, max_length=1000)


class LocationResponse(StrictModel):
    code: str
    level: Literal["division", "district", "upazila"]
    parent_code: str | None
    name_en: str
    name_bn: str


class CategoryCreate(StrictModel):
    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name_en: str = Field(min_length=1, max_length=100)
    name_bn: str = Field(min_length=1, max_length=100)
    kind: Literal["digital", "physical"]
    parent_slug: str | None = Field(default=None, max_length=80)
