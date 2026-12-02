from typing import ClassVar, Literal

from beanie import Document
from pymongo import ASCENDING, IndexModel


class Location(Document):
    code: str
    level: Literal["division", "district", "upazila"]
    parent_code: str | None = None
    name_en: str
    name_bn: str
    point: dict[str, object] | None = None
    active: bool = True

    class Settings:
        name = "locations"
        indexes: ClassVar[list[IndexModel]] = [
            IndexModel([("code", ASCENDING)], unique=True),
            IndexModel([("level", ASCENDING), ("parent_code", ASCENDING)]),
            IndexModel([("point", "2dsphere")], sparse=True),
        ]
