from datetime import datetime
from typing import Literal

from pydantic import Field

from app.core.input_validation import StrictModel


class ReviewCreate(StrictModel):
    rating: int = Field(ge=1, le=5)
    comment: str = Field(min_length=10, max_length=2000)


class ReviewResponse(StrictModel):
    id: str
    order_id: str
    reviewer_id: str
    reviewee_id: str
    rating: int
    comment: str
    created_at: datetime


class RatingSummary(StrictModel):
    user_id: str
    review_count: int
    average_rating: float | None


class FavoriteCreate(StrictModel):
    gig_id: str = Field(min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")


class FavoriteResponse(StrictModel):
    gig_id: str
    saved_at: datetime
    title: str
    category_slug: str
    price_poisha: int


class ContentReportCreate(StrictModel):
    target_type: Literal["gig", "job", "user"]
    target_id: str = Field(min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")
    reason: Literal["spam", "fraud", "abuse", "inappropriate", "other"]
    details: str = Field(min_length=10, max_length=2000)


class ContentReportResponse(StrictModel):
    id: str
    target_type: Literal["gig", "job", "user"]
    target_id: str
    reason: Literal["spam", "fraud", "abuse", "inappropriate", "other"]
    details: str
    status: Literal["pending", "actioned", "dismissed", "restored"]
    created_at: datetime


class ContentReportDecision(StrictModel):
    action: Literal["hide", "dismiss"]
    note: str = Field(min_length=5, max_length=1000)


class RestoreReportRequest(StrictModel):
    note: str = Field(min_length=5, max_length=1000)
