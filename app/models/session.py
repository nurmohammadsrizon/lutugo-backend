from datetime import datetime
from typing import ClassVar
from uuid import uuid4

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel


class RefreshSession(Document):
    session_id: str = Field(default_factory=lambda: str(uuid4()))
    user_id: str
    family_id: str
    token_hash: str
    access_jti: str | None = None
    access_expires_at: datetime | None = None
    used: bool = False
    revoked: bool = False
    reused: bool = False
    device_info: str | None = None
    ip_address: str | None = None
    user_agent: str | None = None
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime

    class Settings:
        name = "refresh_sessions"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("token_hash", ASCENDING)], unique=True),
            IndexModel([("family_id", ASCENDING)]),
            IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0),
        ]
