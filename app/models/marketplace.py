from datetime import UTC, datetime
from typing import ClassVar, Literal

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, DESCENDING, IndexModel


class Gig(Document):
    worker_id: str
    title: str
    description: str
    category_slug: str
    kind: Literal["digital", "physical"]
    price_poisha: int
    delivery_days: int
    status: Literal["draft", "published", "paused", "archived"] = "published"
    moderation_hidden: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "gigs"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("status", ASCENDING), ("category_slug", ASCENDING), ("created_at", DESCENDING)]),
            IndexModel([("worker_id", ASCENDING), ("created_at", DESCENDING)]),
        ]


class JobPost(Document):
    client_id: str
    title: str
    description: str
    category_slug: str
    kind: Literal["digital", "physical"]
    budget_min_poisha: int
    budget_max_poisha: int
    tags: list[str] = Field(default_factory=list)
    image_file_ids: list[str] = Field(default_factory=list)
    division_code: str | None = None
    district_code: str | None = None
    upazila_code: str | None = None
    status: Literal["open", "closed", "filled"] = "open"
    moderation_hidden: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "job_posts"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("status", ASCENDING), ("category_slug", ASCENDING), ("created_at", DESCENDING)]),
            IndexModel([("client_id", ASCENDING), ("created_at", DESCENDING)]),
            IndexModel([("division_code", ASCENDING), ("district_code", ASCENDING), ("upazila_code", ASCENDING)]),
        ]


class Proposal(Document):
    job_id: str
    client_id: str
    worker_id: str
    amount_poisha: int
    delivery_days: int
    message: str
    status: Literal["submitted", "accepted", "rejected", "withdrawn"] = "submitted"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "proposals"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("job_id", ASCENDING), ("worker_id", ASCENDING)], unique=True),
            IndexModel([("client_id", ASCENDING), ("created_at", DESCENDING)]),
            IndexModel([("worker_id", ASCENDING), ("created_at", DESCENDING)]),
        ]


class WorkOrder(Document):
    client_id: str
    worker_id: str
    source_type: Literal["gig", "proposal", "custom_offer"]
    source_id: str
    proposal_id: str | None = None
    amount_poisha: int
    delivery_days: int | None = None
    currency: Literal["BDT"] = "BDT"
    status: Literal[
        "pending_payment", "in_progress", "delivered", "completed", "cancelled", "disputed"
    ] = "pending_payment"
    payment_status: Literal["pending", "funded", "released", "refunded"] = "pending"
    delivery_note: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "work_orders"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("client_id", ASCENDING), ("created_at", DESCENDING)]),
            IndexModel([("worker_id", ASCENDING), ("created_at", DESCENDING)]),
            IndexModel([("proposal_id", ASCENDING)], unique=True, sparse=True),
            IndexModel(
                [("source_type", ASCENDING), ("source_id", ASCENDING)],
                unique=True,
                partialFilterExpression={"source_type": "custom_offer"},
            ),
        ]


class OrderMessage(Document):
    order_id: str
    sender_id: str
    body: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "order_messages"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("order_id", ASCENDING), ("_id", DESCENDING)]),
        ]


class PaymentLedgerEntry(Document):
    order_id: str
    actor_id: str
    action: Literal["funded", "released", "refunded"]
    amount_poisha: int
    reference: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "payment_ledger"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("order_id", ASCENDING), ("created_at", ASCENDING)]),
            IndexModel([("order_id", ASCENDING), ("action", ASCENDING)], unique=True),
        ]


class OrderDispute(Document):
    order_id: str
    opened_by: str
    reason: str
    status: Literal["open", "resolved"] = "open"
    resolution: Literal["release", "refund"] | None = None
    resolution_note: str | None = None
    resolved_by: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    resolved_at: datetime | None = None

    class Settings:
        name = "order_disputes"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("order_id", ASCENDING)], unique=True),
            IndexModel([("status", ASCENDING), ("created_at", ASCENDING)]),
        ]


class Review(Document):
    order_id: str
    reviewer_id: str
    reviewee_id: str
    rating: int
    comment: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "reviews"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("order_id", ASCENDING), ("reviewer_id", ASCENDING)], unique=True),
            IndexModel([("reviewee_id", ASCENDING), ("created_at", DESCENDING)]),
        ]


class GigFavorite(Document):
    user_id: str
    gig_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "gig_favorites"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("user_id", ASCENDING), ("gig_id", ASCENDING)], unique=True),
            IndexModel([("user_id", ASCENDING), ("created_at", DESCENDING)]),
        ]


class ContentReport(Document):
    reporter_id: str
    target_type: Literal["gig", "job", "user"]
    target_id: str
    reason: Literal["spam", "fraud", "abuse", "inappropriate", "other"]
    details: str
    status: Literal["pending", "actioned", "dismissed", "restored"] = "pending"
    reviewed_by: str | None = None
    review_note: str | None = None
    previous_state: dict[str, str | bool] | None = None
    restored_by: str | None = None
    restore_note: str | None = None
    restored_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    reviewed_at: datetime | None = None

    class Settings:
        name = "content_reports"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("reporter_id", ASCENDING), ("target_type", ASCENDING), ("target_id", ASCENDING)], unique=True),
            IndexModel([("status", ASCENDING), ("created_at", ASCENDING)]),
        ]


class Notification(Document):
    recipient_id: str
    actor_id: str | None = None
    event: Literal[
        "proposal_received",
        "proposal_accepted",
        "proposal_rejected",
        "proposal_withdrawn",
        "order_created",
        "order_funded",
        "delivery_submitted",
        "order_completed",
        "order_cancelled",
        "new_message",
        "job_invitation",
        "dispute_opened",
        "dispute_resolved",
        "review_received",
        "report_reviewed",
    ]
    resource_type: Literal["proposal", "order", "message", "dispute", "review", "report", "invitation"]
    resource_id: str
    read_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "notifications"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("recipient_id", ASCENDING), ("_id", DESCENDING)]),
            IndexModel([("recipient_id", ASCENDING), ("read_at", ASCENDING)]),
        ]
