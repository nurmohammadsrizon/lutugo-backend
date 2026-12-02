from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.core.input_validation import StrictModel

Proficiency = Literal["beginner", "intermediate", "advanced", "expert"]
Visibility = Literal["public", "clients_only", "private"]
VerificationStatus = Literal["pending", "verified", "rejected"]


class SkillCatalogCreate(StrictModel):
    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name_en: str = Field(min_length=1, max_length=100)
    name_bn: str = Field(min_length=1, max_length=100)
    category_slug: str | None = Field(default=None, max_length=80)
    synonyms: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("synonyms")
    @classmethod
    def validate_synonyms(cls, values: list[str]) -> list[str]:
        if any(not item.strip() or len(item) > 100 for item in values):
            raise ValueError("Skill synonyms must be non-empty and at most 100 characters")
        return values


class SkillCatalogUpdate(StrictModel):
    name_en: str | None = Field(default=None, min_length=1, max_length=100)
    name_bn: str | None = Field(default=None, min_length=1, max_length=100)
    category_slug: str | None = Field(default=None, max_length=80)
    synonyms: list[str] | None = Field(default=None, max_length=10)
    active: bool | None = None

    @field_validator("synonyms")
    @classmethod
    def validate_synonyms(cls, values: list[str] | None) -> list[str] | None:
        if values is not None and any(not item.strip() or len(item) > 100 for item in values):
            raise ValueError("Skill synonyms must be non-empty and at most 100 characters")
        return values


class SkillCatalogResponse(StrictModel):
    id: str
    slug: str
    name_en: str
    name_bn: str
    category_slug: str | None
    synonyms: list[str]
    active: bool


class SkillSuggestionCreate(StrictModel):
    name_en: str = Field(min_length=2, max_length=100)
    name_bn: str = Field(min_length=1, max_length=100)
    category_slug: str | None = Field(default=None, max_length=80)


class SkillCreate(StrictModel):
    skill_catalog_id: str | None = Field(default=None, min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")
    custom_name_en: str | None = Field(default=None, min_length=2, max_length=100)
    custom_name_bn: str | None = Field(default=None, min_length=1, max_length=100)
    proficiency: Proficiency = "intermediate"
    years_experience: int = Field(default=0, ge=0, le=80)
    rate_poisha: int | None = Field(default=None, ge=0, le=10_000_000_000)
    description: str = Field(default="", max_length=2000)
    sample_file_ids: list[str] = Field(default_factory=list, max_length=5)
    video_links: list[str] = Field(default_factory=list, max_length=5)
    certificate_file_id: str | None = Field(default=None, min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")
    featured: bool = False

    @model_validator(mode="after")
    def validate_skill_source(self) -> "SkillCreate":
        catalog_selected = self.skill_catalog_id is not None
        custom_selected = self.custom_name_en is not None or self.custom_name_bn is not None
        if catalog_selected == custom_selected:
            raise ValueError("Choose either a catalog skill or a custom skill name")
        if custom_selected and (not self.custom_name_en or not self.custom_name_bn):
            raise ValueError("Both English and Bangla names are required for a custom skill")
        return self

    @field_validator("sample_file_ids")
    @classmethod
    def validate_sample_ids(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values) or any(
            len(value) != 24 or any(character not in "0123456789abcdefABCDEF" for character in value)
            for value in values
        ):
            raise ValueError("Sample file IDs must be unique valid IDs")
        return values

    @field_validator("video_links")
    @classmethod
    def validate_video_links(cls, values: list[str]) -> list[str]:
        if any(not _is_http_url(value) for value in values):
            raise ValueError("Video links must use http or https")
        return values


class SkillUpdate(StrictModel):
    proficiency: Proficiency | None = None
    years_experience: int | None = Field(default=None, ge=0, le=80)
    rate_poisha: int | None = Field(default=None, ge=0, le=10_000_000_000)
    description: str | None = Field(default=None, max_length=2000)
    sample_file_ids: list[str] | None = Field(default=None, max_length=5)
    video_links: list[str] | None = Field(default=None, max_length=5)
    certificate_file_id: str | None = Field(default=None, min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")
    featured: bool | None = None

    @field_validator("sample_file_ids")
    @classmethod
    def validate_sample_ids(cls, values: list[str] | None) -> list[str] | None:
        if values is not None and (
            len(set(values)) != len(values)
            or any(
                len(value) != 24
                or any(character not in "0123456789abcdefABCDEF" for character in value)
                for value in values
            )
        ):
            raise ValueError("Sample file IDs must be unique valid IDs")
        return values

    @field_validator("video_links")
    @classmethod
    def validate_video_links(cls, values: list[str] | None) -> list[str] | None:
        if values is not None and any(not _is_http_url(value) for value in values):
            raise ValueError("Video links must use http or https")
        return values


class SkillOrder(StrictModel):
    skill_ids: list[str] = Field(min_length=1, max_length=100)


class SkillResponse(StrictModel):
    id: str
    skill_catalog_id: str | None
    name_en: str
    name_bn: str
    category_slug: str | None
    proficiency: Proficiency
    years_experience: int
    rate_poisha: int | None
    description: str
    sample_file_ids: list[str]
    video_links: list[str]
    certificate_file_id: str | None
    status: Literal["pending", "approved", "rejected"]
    verified: bool
    verification_status: VerificationStatus
    featured: bool
    display_order: int


class PublicSkillResponse(StrictModel):
    id: str
    name_en: str
    name_bn: str
    category_slug: str | None
    proficiency: Proficiency
    years_experience: int
    rate_poisha: int | None
    description: str
    sample_file_ids: list[str]
    video_links: list[str]
    verified: bool
    featured: bool
    display_order: int


class PublicEducationResponse(StrictModel):
    id: str
    level: str
    institution: str
    field_of_study: str
    start_year: int
    end_year: int | None
    ongoing: bool
    result: str | None
    description: str
    visibility: Visibility
    verification_status: VerificationStatus


class PublicTrainingResponse(StrictModel):
    id: str
    name: str
    provider: str
    completion_year: int
    credential_id: str | None
    credential_url: str | None
    description: str
    visibility: Visibility
    verification_status: VerificationStatus


class ProfileVerificationQueueItem(StrictModel):
    entry_type: Literal["skill", "education", "training"]
    entry_id: str
    user_id: str
    label: str
    verification_status: Literal["pending"]
    has_certificate: bool
    created_at: datetime


class SkillSuggestionDecision(StrictModel):
    decision: Literal["approved", "rejected"]
    category_slug: str | None = Field(default=None, max_length=80)
    note: str = Field(min_length=5, max_length=1000)


class SkillSuggestionResponse(StrictModel):
    id: str
    name_en: str
    name_bn: str
    category_slug: str | None
    submitted_by: str
    status: Literal["pending", "approved", "rejected"]
    created_at: datetime


class EducationCreate(StrictModel):
    level: Literal[
        "secondary",
        "higher_secondary",
        "diploma",
        "bachelors",
        "masters",
        "doctorate",
        "other",
    ]
    institution: str = Field(min_length=2, max_length=160)
    field_of_study: str = Field(min_length=1, max_length=120)
    start_year: int = Field(ge=1950, le=2100)
    end_year: int | None = Field(default=None, ge=1950, le=2100)
    ongoing: bool = False
    result: str | None = Field(default=None, max_length=80)
    description: str = Field(default="", max_length=2000)
    visibility: Visibility = "public"
    certificate_file_id: str | None = Field(default=None, min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")

    @model_validator(mode="after")
    def validate_years(self) -> "EducationCreate":
        if self.ongoing and self.end_year is not None:
            raise ValueError("Ongoing education cannot have an end year")
        if not self.ongoing and self.end_year is not None and self.end_year < self.start_year:
            raise ValueError("End year must not precede start year")
        return self


class EducationUpdate(StrictModel):
    level: Literal[
        "secondary",
        "higher_secondary",
        "diploma",
        "bachelors",
        "masters",
        "doctorate",
        "other",
    ] | None = None
    institution: str | None = Field(default=None, min_length=2, max_length=160)
    field_of_study: str | None = Field(default=None, min_length=1, max_length=120)
    start_year: int | None = Field(default=None, ge=1950, le=2100)
    end_year: int | None = Field(default=None, ge=1950, le=2100)
    ongoing: bool | None = None
    result: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=2000)
    visibility: Visibility | None = None
    certificate_file_id: str | None = Field(default=None, min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")


class TrainingCreate(StrictModel):
    name: str = Field(min_length=2, max_length=160)
    provider: str = Field(min_length=2, max_length=160)
    completion_year: int = Field(ge=1950, le=2100)
    credential_id: str | None = Field(default=None, max_length=120)
    credential_url: str | None = Field(default=None, max_length=2048)
    description: str = Field(default="", max_length=2000)
    visibility: Visibility = "public"
    certificate_file_id: str | None = Field(default=None, min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")

    @field_validator("credential_url")
    @classmethod
    def validate_credential_url(cls, value: str | None) -> str | None:
        if value is not None and not _is_http_url(value):
            raise ValueError("Credential URLs must use http or https")
        return value


class TrainingUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    provider: str | None = Field(default=None, min_length=2, max_length=160)
    completion_year: int | None = Field(default=None, ge=1950, le=2100)
    credential_id: str | None = Field(default=None, max_length=120)
    credential_url: str | None = Field(default=None, max_length=2048)
    description: str | None = Field(default=None, max_length=2000)
    visibility: Visibility | None = None
    certificate_file_id: str | None = Field(default=None, min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")

    @field_validator("credential_url")
    @classmethod
    def validate_credential_url(cls, value: str | None) -> str | None:
        if value is not None and not _is_http_url(value):
            raise ValueError("Credential URLs must use http or https")
        return value


class EducationResponse(StrictModel):
    id: str
    level: str
    institution: str
    field_of_study: str
    start_year: int
    end_year: int | None
    ongoing: bool
    result: str | None
    description: str
    visibility: Visibility
    certificate_file_id: str | None = None
    verification_status: VerificationStatus


class TrainingResponse(StrictModel):
    id: str
    name: str
    provider: str
    completion_year: int
    credential_id: str | None
    credential_url: str | None
    description: str
    visibility: Visibility
    certificate_file_id: str | None = None
    verification_status: VerificationStatus


class VerificationDecision(StrictModel):
    decision: Literal["verified", "rejected"]
    note: str = Field(min_length=5, max_length=1000)


class ProfileCompleteness(StrictModel):
    score: int = Field(ge=0, le=100)
    completed_sections: list[str]
    missing_sections: list[str]


def _is_http_url(value: str) -> bool:
    from urllib.parse import urlsplit

    parsed = urlsplit(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
