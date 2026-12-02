from __future__ import annotations

from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.deps import get_current_user, get_optional_current_user
from app.api.v1.routers.marketplace import _job_poster_summary
from app.models.file import FileAsset
from app.models.marketplace import Gig, JobPost
from app.schemas.marketplace import GigUpdate, JobCreate, JobUpdate, MessageCreate, ProposalCreate
from app.services.marketplace import MarketplaceService
from app.services.orders import OrderService


def test_job_budget_range_must_be_ordered() -> None:
    with pytest.raises(ValidationError):
        JobCreate(
            title="Repair kitchen sink",
            description="Need an experienced plumber to repair a leaking kitchen sink.",
            category_slug="plumbing",
            kind="physical",
            budget_min_poisha=5000,
            budget_max_poisha=4000,
        )


def test_job_create_normalizes_tags_and_limits_tags_and_images() -> None:
    payload = JobCreate(
        title="Design a product landing page",
        description="Create a clear landing page for a new product launch.",
        category_slug="graphic-design",
        kind="digital",
        budget_min_poisha=5000,
        budget_max_poisha=10000,
        tags=["  landing page ", "Product Design"],
        image_file_ids=["64a000000000000000000001"],
    )

    assert payload.tags == ["landing page", "Product Design"]
    assert payload.image_file_ids == ["64a000000000000000000001"]

    with pytest.raises(ValidationError):
        JobCreate(
            title="Design a product landing page",
            description="Create a clear landing page for a new product launch.",
            category_slug="graphic-design",
            kind="digital",
            budget_min_poisha=5000,
            budget_max_poisha=10000,
            tags=[f"tag-{index}" for index in range(11)],
        )
    with pytest.raises(ValidationError):
        JobCreate(
            title="Design a product landing page",
            description="Create a clear landing page for a new product launch.",
            category_slug="graphic-design",
            kind="digital",
            budget_min_poisha=5000,
            budget_max_poisha=10000,
            image_file_ids=[f"64a00000000000000000000{index}" for index in range(6)],
        )
    with pytest.raises(ValidationError):
        JobCreate(
            title="Design a product landing page",
            description="Create a clear landing page for a new product launch.",
            category_slug="graphic-design",
            kind="digital",
            budget_min_poisha=5000,
            budget_max_poisha=10000,
            tags=["Branding", "branding"],
        )


def test_job_poster_summary_only_exposes_public_identity_fields() -> None:
    user = SimpleNamespace(
        is_active=True,
        roles=["client"],
        email_verified=True,
        verification_level="unverified",
    )
    profile = SimpleNamespace(
        user_id="64a000000000000000000001",
        name_en="Client Name",
        name_bn="ক্লায়েন্ট",
        bio_en="Private client-only bio",
        photo_key="64a000000000000000000002",
        public_worker=False,
    )

    summary = _job_poster_summary(user, profile)

    assert summary.name_en == "Client Name"
    assert summary.photo_available
    assert summary.verification_level == "email_verified"
    assert not summary.has_public_worker_profile
    assert set(summary.model_dump()) == {
        "name_en",
        "name_bn",
        "photo_available",
        "verification_level",
        "has_public_worker_profile",
    }


@pytest.mark.asyncio
async def test_recommendations_filter_both_post_types_by_selected_categories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: dict[str, dict[str, object]] = {}
    limits: list[int] = []
    gig_items = [object()]
    job_items = [object()]

    class FakeQuery:
        def __init__(self, items: list[object]) -> None:
            self.items = items

        def sort(self, _field: str) -> FakeQuery:
            return self

        def limit(self, _limit: int) -> FakeQuery:
            limits.append(_limit)
            return self

        async def to_list(self) -> list[object]:
            return self.items

    def fake_find(name: str, items: list[object]):
        def find(query: dict[str, object]) -> FakeQuery:
            queries[name] = query
            return FakeQuery(items)

        return staticmethod(find)

    monkeypatch.setattr(Gig, "find", fake_find("gigs", gig_items))
    monkeypatch.setattr(JobPost, "find", fake_find("jobs", job_items))

    gigs, jobs = await MarketplaceService().list_recommendations(
        ["programming", "graphic-design"],
        limit=4,
    )

    assert gigs == gig_items
    assert jobs == job_items
    assert queries == {
        "gigs": {
            "status": "published",
            "moderation_hidden": False,
            "category_slug": {"$in": ["programming", "graphic-design"]},
        },
        "jobs": {
            "status": "open",
            "moderation_hidden": False,
            "category_slug": {"$in": ["programming", "graphic-design"]},
        },
    }
    assert limits == [4, 4]


@pytest.mark.asyncio
async def test_empty_interests_skip_recommendation_queries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_query(*_args: object) -> None:
        pytest.fail("Empty interests must not query marketplace posts")

    monkeypatch.setattr(Gig, "find", staticmethod(unexpected_query))
    monkeypatch.setattr(JobPost, "find", staticmethod(unexpected_query))

    assert await MarketplaceService().list_recommendations([]) == ([], [])


@pytest.mark.asyncio
async def test_optional_auth_allows_anonymous_but_required_auth_does_not() -> None:
    assert await get_optional_current_user(None) is None

    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(None)

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_job_create_rejects_an_image_not_owned_by_the_client(monkeypatch) -> None:
    async def skip_category_validation(_category_slug: str, _kind: str) -> None:
        return None

    class EmptyAssetQuery:
        async def to_list(self) -> list[FileAsset]:
            return []

    monkeypatch.setattr(
        MarketplaceService,
        "_validate_category",
        staticmethod(skip_category_validation),
    )
    monkeypatch.setattr(FileAsset, "find", staticmethod(lambda _query: EmptyAssetQuery()))
    payload = JobCreate(
        title="Design a product landing page",
        description="Create a clear landing page for a new product launch.",
        category_slug="graphic-design",
        kind="digital",
        budget_min_poisha=5000,
        budget_max_poisha=10000,
        image_file_ids=["64a000000000000000000001"],
    )

    with pytest.raises(HTTPException) as exc_info:
        await MarketplaceService().create_job(
            SimpleNamespace(id=ObjectId()),
            payload,
        )

    assert exc_info.value.status_code == 422


def test_job_update_rejects_explicit_null_and_reversed_budget() -> None:
    with pytest.raises(ValidationError):
        JobUpdate(status=None)
    with pytest.raises(ValidationError):
        JobUpdate(budget_min_poisha=5000, budget_max_poisha=4000)


def test_gig_update_rejects_nulls_and_proposals_bound_text() -> None:
    with pytest.raises(ValidationError):
        GigUpdate(status=None)
    with pytest.raises(ValidationError):
        ProposalCreate(amount_poisha=0, delivery_days=1, message="Too short")
    with pytest.raises(ValidationError):
        MessageCreate(body="x" * 4001)


def test_sanitization_rejects_text_that_becomes_empty() -> None:
    with pytest.raises(HTTPException):
        MarketplaceService._clean_text("<p></p>")
    with pytest.raises(HTTPException):
        OrderService._clean("<script></script>")
