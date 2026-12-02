from datetime import UTC, datetime
from typing import Any, ClassVar

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel


class AuditEvent(Document):
    event: str
    actor_id: str | None = None
    ip_address: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "security_audit"
        indexes: ClassVar[list[IndexModel]] = [IndexModel([("created_at", ASCENDING)])]
