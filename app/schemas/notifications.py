from datetime import datetime
from typing import Literal

from pydantic import Field

from app.core.input_validation import StrictModel


class NotificationResponse(StrictModel):
    id: str
    actor_id: str | None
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
    resource_type: Literal[
        "proposal", "order", "message", "dispute", "review", "report", "invitation"
    ]
    resource_id: str
    is_read: bool
    created_at: datetime


class NotificationList(StrictModel):
    items: list[NotificationResponse]
    next_cursor: str | None


class MarkNotificationsRead(StrictModel):
    notification_ids: list[str] = Field(min_length=1, max_length=100)
