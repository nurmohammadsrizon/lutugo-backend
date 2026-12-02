from datetime import UTC, datetime
from typing import ClassVar, Literal

from beanie import Document
from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING, IndexModel

MessagingContext = Literal["gig", "profile", "proposal", "invitation"]


class OfferDetails(BaseModel):
    amount_poisha: int
    delivery_days: int
    description: str


class Conversation(Document):
    context_type: MessagingContext
    context_id: str
    client_id: str
    worker_id: str
    created_by: str
    last_seq: int = 0
    client_read_seq: int = 0
    worker_read_seq: int = 0
    client_delivered_seq: int = 0
    worker_delivered_seq: int = 0
    client_unread_count: int = 0
    worker_unread_count: int = 0
    last_message_seq: int = 0
    last_message_preview: str | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "conversations"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel(
                [
                    ("context_type", ASCENDING),
                    ("context_id", ASCENDING),
                    ("client_id", ASCENDING),
                    ("worker_id", ASCENDING),
                ],
                unique=True,
            ),
            IndexModel([("client_id", ASCENDING), ("updated_at", DESCENDING)]),
            IndexModel([("worker_id", ASCENDING), ("updated_at", DESCENDING)]),
        ]


class ChatMessage(Document):
    conversation_id: str
    sender_id: str
    client_message_id: str
    seq: int
    kind: Literal["text", "custom_offer"] = "text"
    body: str = ""
    offer: OfferDetails | None = None
    offer_status: Literal["pending", "accepted", "declined"] | None = None
    safety_categories: list[str] = Field(default_factory=list)
    deleted_for: list[str] = Field(default_factory=list)
    is_unsent: bool = False
    unsent_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "chat_messages"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("conversation_id", ASCENDING), ("seq", ASCENDING)], unique=True),
            IndexModel(
                [
                    ("conversation_id", ASCENDING),
                    ("sender_id", ASCENDING),
                    ("client_message_id", ASCENDING),
                ],
                unique=True,
            ),
            IndexModel([("conversation_id", ASCENDING), ("_id", DESCENDING)]),
            IndexModel(
                [("offer_status", ASCENDING), ("_id", DESCENDING)],
                partialFilterExpression={"kind": "custom_offer"},
            ),
        ]


class ChatBlock(Document):
    blocker_id: str
    blocked_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "chat_blocks"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("blocker_id", ASCENDING), ("blocked_id", ASCENDING)], unique=True),
            IndexModel([("blocked_id", ASCENDING), ("blocker_id", ASCENDING)]),
        ]


class JobInvitation(Document):
    job_id: str
    client_id: str
    worker_id: str
    conversation_id: str
    status: Literal["pending", "accepted", "declined"] = "pending"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "job_invitations"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("job_id", ASCENDING), ("worker_id", ASCENDING)], unique=True),
            IndexModel([("worker_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)]),
            IndexModel([("client_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)]),
        ]
