from __future__ import annotations

from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException
from pydantic import ValidationError
from pymongo.errors import DuplicateKeyError

from app.api.v1.routers import profiles as profiles_router
from app.models.category import Category
from app.schemas.profile import InterestsUpdate
from app.services import profiles


class QueryField:
    def __eq__(self, value: object) -> object:
        return value


def test_interests_update_requires_unique_selection_of_one_to_ten_categories() -> None:
    assert InterestsUpdate(interests=["design", "programming"]).interests == [
        "design",
        "programming",
    ]

    for interests in ([], ["design", "design"], [f"category-{index}" for index in range(11)]):
        with pytest.raises(ValidationError):
            InterestsUpdate(interests=interests)


@pytest.mark.asyncio
async def test_update_interests_persists_only_active_categories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeCategoryQuery:
        async def to_list(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(slug="programming")]

    class FakeUser(SimpleNamespace):
        async def save(self) -> None:
            self.saved = True

    monkeypatch.setattr(
        Category,
        "find",
        staticmethod(lambda _query: FakeCategoryQuery()),
    )
    user = FakeUser(interests=[], saved=False)

    response = await profiles_router.update_own_interests(
        InterestsUpdate(interests=["programming"]),
        user,  # type: ignore[arg-type]
    )

    assert response == {"interests": ["programming"]}
    assert user.saved


@pytest.mark.asyncio
async def test_update_interests_rejects_inactive_categories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class EmptyCategoryQuery:
        async def to_list(self) -> list[SimpleNamespace]:
            return []

    monkeypatch.setattr(
        Category,
        "find",
        staticmethod(lambda _query: EmptyCategoryQuery()),
    )
    user = SimpleNamespace(interests=[], save=lambda: pytest.fail("must not save"))

    with pytest.raises(HTTPException) as exc_info:
        await profiles_router.update_own_interests(
            InterestsUpdate(interests=["inactive"]),
            user,  # type: ignore[arg-type]
        )

    assert exc_info.value.status_code == 422


def test_worker_search_filter_matches_public_profile_details_case_insensitively() -> None:
    query = profiles.ProfileService._worker_search_filter("Design")

    assert query["public_worker"] is True
    assert query["$or"] == [
        {field: {"$regex": "Design", "$options": "i"}}
        for field in ("name_en", "name_bn", "bio_en", "bio_bn", "skills", "legacy_skills")
    ]


def test_worker_search_filter_escapes_regex_input_and_ignores_blank_search() -> None:
    service = profiles.ProfileService()

    assert service._worker_search_filter(".*")["$or"] == [
        {field: {"$regex": r"\.\*", "$options": "i"}}
        for field in ("name_en", "name_bn", "bio_en", "bio_bn", "skills", "legacy_skills")
    ]
    assert service._worker_search_filter("  ") == {"public_worker": True}


@pytest.mark.asyncio
async def test_get_or_create_own_profile_creates_missing_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = SimpleNamespace(id=ObjectId())
    inserted: list[FakeProfile] = []

    class FakeProfile:
        user_id = QueryField()

        def __init__(self, user_id: str) -> None:
            self.user_id = user_id

        @classmethod
        async def find_one(cls, _query: object) -> None:
            return None

        async def insert(self) -> None:
            inserted.append(self)

    monkeypatch.setattr(profiles, "UserProfile", FakeProfile)
    profile = await profiles.ProfileService().get_or_create_own_profile(user)  # type: ignore[arg-type]

    assert profile.user_id == str(user.id)
    assert inserted == [profile]


@pytest.mark.asyncio
async def test_get_or_create_own_profile_recovers_concurrent_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = SimpleNamespace(id=ObjectId())
    lookups = 0

    class FakeProfile:
        user_id = QueryField()
        existing: FakeProfile | None = None

        def __init__(self, user_id: str) -> None:
            self.user_id = user_id

        @classmethod
        async def find_one(cls, _query: object) -> FakeProfile | None:
            nonlocal lookups
            lookups += 1
            return None if lookups == 1 else cls.existing

        async def insert(self) -> None:
            raise DuplicateKeyError("profile already exists")

    FakeProfile.existing = FakeProfile(str(user.id))
    monkeypatch.setattr(profiles, "UserProfile", FakeProfile)

    profile = await profiles.ProfileService().get_or_create_own_profile(user)  # type: ignore[arg-type]

    assert profile is FakeProfile.existing
