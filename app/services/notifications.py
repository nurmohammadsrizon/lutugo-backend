from datetime import UTC, datetime
from typing import Literal

import structlog
from bson import ObjectId
from fastapi import HTTPException
from pymongo.errors import PyMongoError
from pymongo.results import UpdateResult

from app.models.marketplace import Notification
from app.models.user import User

logger = structlog.get_logger(__name__)

NotificationEvent = Literal[
    "proposal_received",
    "proposal_accepted",
    "proposal_rejected",
    "proposal_withdrawn",
    "order_created",
    "order_funded",
    "delivery_submitted",
    "order_completed",
    "order_cancelled",
    "new_message",
    "job_invitation",
    "dispute_opened",
    "dispute_resolved",
    "review_received",
    "report_reviewed",
]
NotificationResource = Literal[
    "proposal", "order", "message", "dispute", "review", "report", "invitation"
]


async def notify(
    recipient_id: str,
    actor_id: str | None,
    event: NotificationEvent,
    resource_type: NotificationResource,
    resource_id: str,
) -> None:
    try:
        await Notification(
            recipient_id=recipient_id,
            actor_id=actor_id,
            event=event,
            resource_type=resource_type,
            resource_id=resource_id,
        ).insert()
    except PyMongoError:
        logger.exception(
            "notification_persistence_failed",
            event=event,
            recipient_id=recipient_id,
            resource_id=resource_id,
        )


class NotificationService:
    async def unread_count(self, user: User) -> int:
        return await Notification.find(
            {"recipient_id": str(user.id), "read_at": None}
        ).count()

    async def list_for_user(
        self, user: User, before: str | None, limit: int
    ) -> tuple[list[Notification], str | None]:
        query: dict[str, object] = {"recipient_id": str(user.id)}
        if before:
            if not ObjectId.is_valid(before):
                raise HTTPException(status_code=422, detail="Invalid notification cursor")
            query["_id"] = {"$lt": ObjectId(before)}
        notifications = (
            await Notification.find(query)
            .sort("-_id")
            .limit(limit + 1)
            .to_list()
        )
        next_cursor = None
        if len(notifications) > limit:
            notifications = notifications[:limit]
            next_cursor = str(notifications[-1].id)
        return notifications, next_cursor

    async def mark_read(self, user: User, notification_id: str) -> int:
        return await self.mark_many_read(user, [notification_id])

    async def mark_many_read(self, user: User, notification_ids: list[str]) -> int:
        if any(not ObjectId.is_valid(item) for item in notification_ids):
            raise HTTPException(status_code=422, detail="Invalid notification ID")
        result = await Notification.find(
            {
                "_id": {"$in": [ObjectId(item) for item in notification_ids]},
                "recipient_id": str(user.id),
                "read_at": None,
            }
        ).update_many({"$set": {"read_at": datetime.now(UTC)}})
        if not isinstance(result, UpdateResult):
            raise TypeError("Notification update returned an unexpected result")
        return result.modified_count
