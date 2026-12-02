from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.core.input_validation import StrictModel

MAX_PRICE_POISHA = 10_000_000_000


class GigCreate(StrictModel):
    title: str = Field(min_length=5, max_length=160)
    description: str = Field(min_length=20, max_length=10_000)
    category_slug: str = Field(min_length=2, max_length=80)
    kind: Literal["digital", "physical"]
    price_poisha: int = Field(ge=1, le=MAX_PRICE_POISHA)
    delivery_days: int = Field(ge=1, le=365)
    status: Literal["draft", "published"] = "published"


class GigUpdate(StrictModel):
    title: str | None = Field(default=None, min_length=5, max_length=160)
    description: str | None = Field(default=None, min_length=20, max_length=10_000)
    category_slug: str | None = Field(default=None, min_length=2, max_length=80)
    kind: Literal["digital", "physical"] | None = None
    price_poisha: int | None = Field(default=None, ge=1, le=MAX_PRICE_POISHA)
    delivery_days: int | None = Field(default=None, ge=1, le=365)
    status: Literal["draft", "published", "paused", "archived"] | None = None

    @model_validator(mode="after")
    def reject_null_updates(self) -> "GigUpdate":
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Updated values cannot be null")
        return self


class JobCreate(StrictModel):
    title: str = Field(min_length=5, max_length=160)
    description: str = Field(min_length=20, max_length=10_000)
    category_slug: str = Field(min_length=2, max_length=80)
    kind: Literal["digital", "physical"]
    budget_min_poisha: int = Field(ge=1, le=MAX_PRICE_POISHA)
    budget_max_poisha: int = Field(ge=1, le=MAX_PRICE_POISHA)
    tags: list[str] = Field(default_factory=list, max_length=10)
    image_file_ids: list[str] = Field(default_factory=list, max_length=5)
    division_code: str | None = Field(default=None, max_length=12)
    district_code: str | None = Field(default=None, max_length=12)
    upazila_code: str | None = Field(default=None, max_length=12)

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for tag in value:
            cleaned = tag.strip()
            key = cleaned.casefold()
            if not cleaned or len(cleaned) > 32:
                raise ValueError("Tags must contain 1 to 32 characters")
            if key in seen:
                raise ValueError("Tags must be unique")
            seen.add(key)
            normalized.append(cleaned)
        return normalized

    @field_validator("image_file_ids")
    @classmethod
    def validate_image_file_ids(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Job images must be unique")
        return value

    @model_validator(mode="after")
    def validate_budget_range(self) -> "JobCreate":
        if self.budget_min_poisha > self.budget_max_poisha:
            raise ValueError("Minimum budget cannot exceed maximum budget")
        return self


class JobUpdate(StrictModel):
    title: str | None = Field(default=None, min_length=5, max_length=160)
    description: str | None = Field(default=None, min_length=20, max_length=10_000)
    category_slug: str | None = Field(default=None, min_length=2, max_length=80)
    kind: Literal["digital", "physical"] | None = None
    budget_min_poisha: int | None = Field(default=None, ge=1, le=MAX_PRICE_POISHA)
    budget_max_poisha: int | None = Field(default=None, ge=1, le=MAX_PRICE_POISHA)
    division_code: str | None = Field(default=None, max_length=12)
    district_code: str | None = Field(default=None, max_length=12)
    upazila_code: str | None = Field(default=None, max_length=12)
    status: Literal["open", "closed"] | None = None

    @model_validator(mode="after")
    def reject_null_updates(self) -> "JobUpdate":
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Updated values cannot be null")
        return self

    @model_validator(mode="after")
    def validate_budget_range(self) -> "JobUpdate":
        if (
            self.budget_min_poisha is not None
            and self.budget_max_poisha is not None
            and self.budget_min_poisha > self.budget_max_poisha
        ):
            raise ValueError("Minimum budget cannot exceed maximum budget")
        return self


class GigResponse(StrictModel):
    id: str
    worker_id: str
    title: str
    description: str
    category_slug: str
    kind: Literal["digital", "physical"]
    price_poisha: int
    delivery_days: int
    status: Literal["draft", "published", "paused", "archived"]
    created_at: datetime
    updated_at: datetime


class JobPosterSummary(StrictModel):
    name_en: str
    name_bn: str
    photo_available: bool
    verification_level: Literal[
        "unverified", "phone_verified", "email_verified", "nid_submitted", "nid_verified"
    ]
    has_public_worker_profile: bool


class JobResponse(StrictModel):
    id: str
    client_id: str
    poster: JobPosterSummary
    title: str
    description: str
    category_slug: str
    kind: Literal["digital", "physical"]
    budget_min_poisha: int
    budget_max_poisha: int
    tags: list[str] = Field(default_factory=list)
    image_file_ids: list[str] = Field(default_factory=list)
    division_code: str | None
    district_code: str | None
    upazila_code: str | None
    status: Literal["open", "closed", "filled"]
    created_at: datetime
    updated_at: datetime


class PersonalizedRecommendations(StrictModel):
    gigs: list[GigResponse] = Field(default_factory=list)
    jobs: list[JobResponse] = Field(default_factory=list)


class ProposalCreate(StrictModel):
    amount_poisha: int = Field(ge=1, le=MAX_PRICE_POISHA)
    delivery_days: int = Field(ge=1, le=365)
    message: str = Field(min_length=10, max_length=4000)


class ProposalResponse(StrictModel):
    id: str
    job_id: str
    client_id: str
    worker_id: str
    amount_poisha: int
    delivery_days: int
    message: str
    status: Literal["submitted", "accepted", "rejected", "withdrawn"]
    created_at: datetime
    updated_at: datetime


class ProposalDecision(StrictModel):
    decision: Literal["accept", "reject"]


class GigOrderCreate(StrictModel):
    note: str | None = Field(default=None, max_length=2000)


class OrderResponse(StrictModel):
    id: str
    client_id: str
    worker_id: str
    source_type: Literal["gig", "proposal", "custom_offer"]
    source_id: str
    amount_poisha: int
    delivery_days: int | None = None
    currency: Literal["BDT"]
    status: Literal[
        "pending_payment", "in_progress", "delivered", "completed", "cancelled", "disputed"
    ]
    payment_status: Literal["pending", "funded", "released", "refunded"]
    delivery_note: str | None
    created_at: datetime
    updated_at: datetime


class DeliverySubmission(StrictModel):
    note: str = Field(min_length=10, max_length=4000)


class MessageCreate(StrictModel):
    body: str = Field(min_length=1, max_length=4000)


class MessageResponse(StrictModel):
    id: str
    order_id: str
    sender_id: str
    body: str
    created_at: datetime


class DisputeCreate(StrictModel):
    reason: str = Field(min_length=10, max_length=4000)


class DisputeDecision(StrictModel):
    resolution: Literal["release", "refund"]
    note: str = Field(min_length=10, max_length=2000)


class DisputeResponse(StrictModel):
    id: str
    order_id: str
    opened_by: str
    reason: str
    status: Literal["open", "resolved"]
    resolution: Literal["release", "refund"] | None
    resolution_note: str | None
    created_at: datetime
    resolved_at: datetime | None


class FundingConfirmation(StrictModel):
    reference: str = Field(min_length=3, max_length=120, pattern=r"^[A-Za-z0-9._:/-]+$")


class PaymentLedgerResponse(StrictModel):
    id: str
    order_id: str
    actor_id: str
    action: Literal["funded", "released", "refunded"]
    amount_poisha: int
    reference: str
    created_at: datetime
