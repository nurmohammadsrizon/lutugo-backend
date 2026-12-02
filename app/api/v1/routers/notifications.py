from fastapi import APIRouter, Depends, Query

from app.api.deps import get_current_user
from app.models.marketplace import Notification
from app.models.user import User
from app.schemas.notifications import (
    MarkNotificationsRead,
    NotificationList,
    NotificationResponse,
)
from app.services.notifications import NotificationService

router = APIRouter(prefix="/notifications", tags=["Notifications"])
notification_service = NotificationService()


def _response(notification: Notification) -> NotificationResponse:
    return NotificationResponse(
        id=str(notification.id),
        actor_id=notification.actor_id,
        event=notification.event,
        resource_type=notification.resource_type,
        resource_id=notification.resource_id,
        is_read=notification.read_at is not None,
        created_at=notification.created_at,
    )


@router.get("/unread-count")
async def unread_notification_count(
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, int]:
    return {"unread_count": await notification_service.unread_count(user)}


@router.get("", response_model=NotificationList)
async def list_notifications(
    before: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=30, ge=1, le=100),
    user: User = Depends(get_current_user),  # noqa: B008
) -> NotificationList:
    notifications, next_cursor = await notification_service.list_for_user(
        user, before, limit
    )
    return NotificationList(
        items=[_response(item) for item in notifications],
        next_cursor=next_cursor,
    )


@router.patch("/read")
async def mark_notifications_read(
    payload: MarkNotificationsRead,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, int]:
    updated = await notification_service.mark_many_read(user, payload.notification_ids)
    return {"updated_count": updated}


@router.patch("/{notification_id}/read")
async def mark_notification_read(
    notification_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, int]:
    updated = await notification_service.mark_read(user, notification_id)
    return {"updated_count": updated}
