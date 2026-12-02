import json
from pathlib import Path
from typing import Any

from pymongo import UpdateOne
from pymongo.asynchronous.database import AsyncDatabase

CATEGORIES = [
    ("programming", "Programming", "প্রোগ্রামিং", "digital", None),
    ("graphic-design", "Graphic Design", "গ্রাফিক ডিজাইন", "digital", None),
    ("video-editing", "Video Editing", "ভিডিও এডিটিং", "digital", None),
    ("writing", "Writing", "লেখালেখি", "digital", None),
    ("marketing", "Marketing", "মার্কেটিং", "digital", None),
    ("data-entry", "Data Entry", "ডাটা এন্ট্রি", "digital", None),
    ("construction", "Construction", "নির্মাণ", "physical", None),
    ("day-labour", "Day Labour", "দৈনিক শ্রম", "physical", "construction"),
    ("electrical", "Electrical", "ইলেকট্রিক্যাল", "physical", None),
    ("plumbing", "Plumbing", "প্লাম্বিং", "physical", None),
    ("driving", "Driving", "গাড়ি চালনা", "physical", None),
    ("domestic-work", "Domestic Work", "গৃহকর্ম", "physical", None),
    ("agriculture", "Agriculture", "কৃষিকাজ", "physical", None),
    ("tutoring", "Tutoring", "শিক্ষাদান", "physical", None),
]

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "bangladesh"
EXPECTED_COUNTS = {"division": 8, "district": 64, "upazila": 495}


def load_location_records() -> list[dict[str, Any]]:
    source_files = {
        "division": DATA_DIR / "divisions.json",
        "district": DATA_DIR / "districts.json",
        "upazila": DATA_DIR / "upazilas.json",
    }
    records: list[dict[str, Any]] = []
    for level, path in source_files.items():
        rows = json.loads(path.read_text(encoding="utf-8"))
        if len(rows) != EXPECTED_COUNTS[level]:
            raise ValueError(f"{level} data must contain {EXPECTED_COUNTS[level]} rows")
        for row in rows:
            code = row.get("code", {}).get("id")
            name = row.get("name", {})
            parent = row.get("parent") or {}
            geo = row.get("geo", {})
            if not isinstance(code, str) or not name.get("en") or not name.get("local"):
                raise ValueError(f"Invalid {level} record")
            records.append(
                {
                    "code": code,
                    "level": level,
                    "parent_code": parent.get("id"),
                    "name_en": name["en"],
                    "name_bn": name["local"],
                    "point": {
                        "type": "Point",
                        "coordinates": [float(geo["lon"]), float(geo["lat"])],
                    },
                    "active": True,
                }
            )
    records_by_code = {record["code"]: record for record in records}
    if len(records_by_code) != len(records):
        raise ValueError("Location codes must be unique")
    for record in records:
        parent_code = record["parent_code"]
        if record["level"] == "division" and parent_code is not None:
            raise ValueError("Division cannot have a parent")
        expected_parent = {"district": "division", "upazila": "district"}.get(record["level"])
        if expected_parent and records_by_code.get(parent_code, {}).get("level") != expected_parent:
            raise ValueError(f"Unknown parent for {record['code']}")
    return records


async def seed_categories(database: AsyncDatabase[dict[str, Any]]) -> None:
    operations = [
        UpdateOne(
            {"slug": slug},
            {
                "$setOnInsert": {
                    "slug": slug,
                    "name_en": name_en,
                    "name_bn": name_bn,
                    "kind": kind,
                    "parent_slug": parent_slug,
                    "active": True,
                }
            },
            upsert=True,
        )
        for slug, name_en, name_bn, kind, parent_slug in CATEGORIES
    ]
    await database["categories"].bulk_write(operations, ordered=False)


async def seed_locations(database: AsyncDatabase[dict[str, Any]]) -> int:
    records = load_location_records()
    operations = [
        UpdateOne(
            {"code": record["code"]},
            {"$setOnInsert": record},
            upsert=True,
        )
        for record in records
    ]
    if operations:
        await database["locations"].bulk_write(operations, ordered=False)
    return len(records)


async def seed_reference_data(database: AsyncDatabase[dict[str, Any]]) -> None:
    await seed_categories(database)
    await seed_locations(database)
