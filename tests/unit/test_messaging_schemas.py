from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.models.messaging import OfferDetails
from app.schemas.messaging import MessageCreate, WebSocketClientEvent
from app.services.messaging import MessagingService


def test_message_requires_text_or_offer_within_limit() -> None:
    with pytest.raises(ValidationError):
        MessageCreate(client_message_id="message_123", body=" ")

    with pytest.raises(ValidationError):
        MessageCreate(
            client_message_id="message_123",
            body="text",
            offer={
                "amount_poisha": 1000,
                "delivery_days": 3,
                "description": "offer",
            },
        )

    with pytest.raises(ValidationError):
        MessageCreate(client_message_id="message_123", body="x" * 2001)

    offer = MessageCreate(
        client_message_id="message_123",
        offer={
            "amount_poisha": 1000,
            "delivery_days": 3,
            "description": "Design package",
        },
    )
    assert offer.offer is not None
    assert offer.offer.amount_poisha == 1000


def test_websocket_event_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        WebSocketClientEvent.model_validate(
            {"v": 1, "type": "message.send", "id": "evt", "unexpected": True}
        )


def test_contact_safety_signals_are_visible_and_message_deletes_are_private() -> None:
    service = MessagingService()
    assert service._contact_flags("Reach me at +8801712345678 on WhatsApp") == [
        "bangladesh_phone",
        "off_platform_payment",
    ]
    assert service._contact_match_count("Reach me at +8801712345678 on WhatsApp") == 2

    message = SimpleNamespace(
        id="message-id",
        conversation_id="conversation-id",
        sender_id="worker-id",
        client_message_id="message_123",
        seq=1,
        kind="custom_offer",
        body="Private message",
        offer=OfferDetails(
            amount_poisha=1000,
            delivery_days=3,
            description="Private offer",
        ),
        deleted_for=["client-id"],
        offer_status="pending",
        safety_categories=[],
        created_at=datetime.now(UTC),
        is_unsent=False,
    )
    hidden = service.message_payload(message, "client-id")
    visible = service.message_payload(message, "worker-id")
    assert hidden["body"] == ""
    assert hidden["offer"] is None
    assert hidden["is_deleted_for_me"] is True
    assert visible["body"] == "Private message"
    assert visible["offer"] is not None
