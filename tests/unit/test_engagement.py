from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.engagement import ContentReportCreate, FavoriteCreate, ReviewCreate
from app.services.engagement import EngagementService


def test_review_and_report_inputs_are_bounded() -> None:
    with pytest.raises(ValidationError):
        ReviewCreate(rating=6, comment="This review is long enough to validate.")
    with pytest.raises(ValidationError):
        FavoriteCreate(gig_id="not-an-object-id")
    with pytest.raises(ValidationError):
        ContentReportCreate(
            target_type="gig",
            target_id="a" * 24,
            reason="spam",
            details="short",
        )


@pytest.mark.asyncio
async def test_review_requires_completed_order_and_order_participant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker_id = str(ObjectId())
    client_id = str(ObjectId())
    order = SimpleNamespace(
        status="in_progress",
        payment_status="funded",
        client_id=client_id,
        worker_id=worker_id,
    )
    async def get_order(_self: EngagementService, _order_id: str) -> SimpleNamespace:
        return order

    monkeypatch.setattr(EngagementService, "_get_order", get_order)
    service = EngagementService()
    payload = ReviewCreate(rating=5, comment="The completed work was excellent.")

    with pytest.raises(HTTPException) as pending:
        await service.create_review(str(ObjectId()), SimpleNamespace(id=ObjectId()), payload)  # type: ignore[arg-type]
    assert pending.value.status_code == 409

    order.status = "completed"
    order.payment_status = "released"
    with pytest.raises(HTTPException) as outsider:
        await service.create_review(str(ObjectId()), SimpleNamespace(id=ObjectId()), payload)  # type: ignore[arg-type]
    assert outsider.value.status_code == 404
