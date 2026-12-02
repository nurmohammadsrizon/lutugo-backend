from datetime import UTC, datetime
from typing import ClassVar, Literal

from beanie import Document
from pydantic import Field
from pymongo import ASCENDING, IndexModel


class Category(Document):
    slug: str
    name_en: str
    name_bn: str
    kind: Literal["digital", "physical"]
    parent_slug: str | None = None
    active: bool = True
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "categories"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("slug", ASCENDING)], unique=True),
            IndexModel([("parent_slug", ASCENDING), ("active", ASCENDING)]),
        ]
