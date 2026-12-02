from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from app.core.input_validation import StrictModel

MAX_PRICE_POISHA = 10_000_000_000


class ConversationCreate(StrictModel):
    context_type: Literal["gig", "profile", "proposal"]
    context_id: str = Field(min_length=1, max_length=64)


class OfferInput(StrictModel):
    amount_poisha: int = Field(ge=1, le=MAX_PRICE_POISHA)
    delivery_days: int = Field(ge=1, le=365)
    description: str = Field(min_length=1, max_length=2000)


class MessageCreate(StrictModel):
    client_message_id: str = Field(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    body: str = Field(default="", max_length=2000)
    offer: OfferInput | None = None

    @model_validator(mode="after")
    def require_message_content(self) -> "MessageCreate":
        if self.offer is None and not self.body.strip():
            raise ValueError("Message cannot be empty")
        if self.offer is not None and self.body.strip():
            raise ValueError("Choose either a text message or a custom offer")
        return self


class ConversationResponse(StrictModel):
    id: str
    context_type: Literal["gig", "profile", "proposal", "invitation"]
    context_id: str
    other_user_id: str
    other_user_name: str
    viewer_role: Literal["client", "worker"]
    is_online: bool
    last_seq: int
    unread_count: int
    last_message_preview: str | None
    updated_at: datetime


class MessageResponse(StrictModel):
    id: str
    conversation_id: str
    sender_id: str
    client_message_id: str
    seq: int
    kind: Literal["text", "custom_offer"]
    body: str
    offer: OfferInput | None
    offer_status: Literal["pending", "accepted", "declined"] | None
    safety_categories: list[str]
    created_at: datetime
    is_deleted_for_me: bool
    is_unsent: bool


class JobInvitationCreate(StrictModel):
    worker_id: str = Field(min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")
    message: str | None = Field(default=None, max_length=2000)


class JobInvitationResponse(StrictModel):
    id: str
    job_id: str
    client_id: str
    worker_id: str
    conversation_id: str
    status: Literal["pending", "accepted", "declined"]
    created_at: datetime


class BlockCreate(StrictModel):
    user_id: str = Field(min_length=24, max_length=24, pattern=r"^[a-fA-F0-9]{24}$")


class ReportCreate(StrictModel):
    details: str = Field(min_length=10, max_length=2000)


class ReadCursor(StrictModel):
    seq: int = Field(ge=0)


class WebSocketClientEvent(StrictModel):
    v: Literal[1]
    type: Literal[
        "message.send",
        "conversation.join",
        "typing",
        "message.read",
        "ack",
        "pong",
    ]
    id: str = Field(min_length=1, max_length=80)
    payload: dict[str, object] = Field(default_factory=dict)
