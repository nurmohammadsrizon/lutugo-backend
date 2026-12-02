import asyncio
import hashlib
import json
import secrets
import time
import uuid
from typing import Any

import jwt
import structlog
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError
from redis.exceptions import RedisError

from app.api.deps import bearer_scheme, get_current_user, get_jwt_manager
from app.core.config import get_settings
from app.db import redis
from app.models.marketplace import WorkOrder
from app.models.messaging import ChatMessage, JobInvitation
from app.models.user import User
from app.schemas.marketplace import OrderResponse
from app.schemas.messaging import (
    ConversationCreate,
    ConversationResponse,
    JobInvitationCreate,
    JobInvitationResponse,
    MessageCreate,
    MessageResponse,
    ReadCursor,
    ReportCreate,
    WebSocketClientEvent,
)
from app.services.messaging import MessagingService

router = APIRouter(tags=["Messaging"])
messaging_service = MessagingService()
logger = structlog.get_logger(__name__)
_MAX_FRAME_BYTES = 16 * 1024
_CONNECTION_LIMIT = 5
_CONNECTION_RESERVATION_SCRIPT = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
local count = redis.call('ZCARD', KEYS[1])
if count >= tonumber(ARGV[3]) then return 0 end
redis.call('ZADD', KEYS[1], ARGV[2], ARGV[4])
redis.call('EXPIRE', KEYS[1], 70)
redis.call('SET', KEYS[2], '1', 'EX', 60)
return count + 1
"""
_CONNECTION_RELEASE_SCRIPT = """
redis.call('ZREM', KEYS[1], ARGV[1])
if redis.call('ZCARD', KEYS[1]) == 0 then
  redis.call('DEL', KEYS[2])
  return 1
end
return 0
"""


def _message_response(message: ChatMessage, viewer_id: str) -> MessageResponse:
    return MessageResponse.model_validate(
        messaging_service.message_payload(message, viewer_id)
    )


def _invitation_response(invitation: JobInvitation) -> JobInvitationResponse:
    return JobInvitationResponse(
        id=str(invitation.id),
        job_id=invitation.job_id,
        client_id=invitation.client_id,
        worker_id=invitation.worker_id,
        conversation_id=invitation.conversation_id,
        status=invitation.status,
        created_at=invitation.created_at,
    )


def _order_response(order: WorkOrder) -> OrderResponse:
    return OrderResponse(
        id=str(order.id),
        client_id=order.client_id,
        worker_id=order.worker_id,
        source_type=order.source_type,
        source_id=order.source_id,
        amount_poisha=order.amount_poisha,
        delivery_days=order.delivery_days,
        currency=order.currency,
        status=order.status,
        payment_status=order.payment_status,
        delivery_note=order.delivery_note,
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


@router.post(
    "/messages/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation(
    payload: ConversationCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> ConversationResponse:
    conversation = await messaging_service.create_conversation(user, payload)
    response = await messaging_service.conversation_summary(conversation, user)
    return ConversationResponse.model_validate(response)


@router.get("/messages/conversations", response_model=list[ConversationResponse])
async def list_conversations(
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[ConversationResponse]:
    return [
        ConversationResponse.model_validate(row)
        for row in await messaging_service.list_conversations(user)
    ]


@router.get(
    "/messages/conversations/{conversation_id}/messages",
    response_model=list[MessageResponse],
)
async def list_conversation_messages(
    conversation_id: str,
    before_seq: int | None = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[MessageResponse]:
    messages = await messaging_service.list_messages(
        conversation_id, user, before_seq, limit
    )
    return [_message_response(message, str(user.id)) for message in messages]


@router.post(
    "/messages/conversations/{conversation_id}/messages",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def send_conversation_message(
    conversation_id: str,
    payload: MessageCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> MessageResponse:
    conversation = await messaging_service.get_conversation_for_user(
        conversation_id, user
    )
    message, _ = await messaging_service.send_message(conversation, user, payload)
    return _message_response(message, str(user.id))


@router.post("/messages/conversations/{conversation_id}/read")
async def mark_conversation_read(
    conversation_id: str,
    payload: ReadCursor,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, int]:
    seq = await messaging_service.mark_read(conversation_id, user, payload.seq)
    return {"read_seq": seq}


@router.post("/messages/ws-ticket")
async def create_websocket_ticket(
    user: User = Depends(get_current_user),  # noqa: B008
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),  # noqa: B008
) -> dict[str, Any]:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        claims = get_jwt_manager().decode_access(credentials.credentials)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Authentication required") from exc
    jti = claims.get("jti")
    if not isinstance(jti, str):
        raise HTTPException(status_code=401, detail="Authentication required")
    ticket = secrets.token_urlsafe(32)
    digest = hashlib.sha256(ticket.encode()).hexdigest()
    value = json.dumps(
        {
            "user_id": str(user.id),
            "token_version": user.token_version,
            "jti": jti,
        }
    )
    try:
        stored = await messaging_service.redis_client.set(
            f"chat:ticket:{digest}", value, ex=30, nx=True
        )
    except RedisError as exc:
        raise HTTPException(status_code=503, detail="Messaging service unavailable") from exc
    if not stored:
        raise HTTPException(status_code=503, detail="Could not create messaging ticket")
    return {"ticket": ticket, "expires_in": 30}


@router.delete("/messages/messages/{message_id}/for-me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_message_for_me(
    message_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> None:
    await messaging_service.delete_for_me(message_id, user, unsend=False)


@router.post(
    "/messages/messages/{message_id}/unsend",
    response_model=MessageResponse,
)
async def unsend_message(
    message_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> MessageResponse:
    message = await messaging_service.delete_for_me(message_id, user, unsend=True)
    return _message_response(message, str(user.id))


@router.post(
    "/messages/messages/{message_id}/accept-offer",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
)
async def accept_custom_offer(
    message_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> OrderResponse:
    return _order_response(await messaging_service.accept_offer(message_id, user))


@router.post("/messages/users/{user_id}/block", status_code=status.HTTP_204_NO_CONTENT)
async def block_user(
    user_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> None:
    await messaging_service.block_user(user, user_id)


@router.delete("/messages/users/{user_id}/block", status_code=status.HTTP_204_NO_CONTENT)
async def unblock_user(
    user_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> None:
    await messaging_service.unblock_user(user, user_id)


@router.post(
    "/messages/conversations/{conversation_id}/report",
    status_code=status.HTTP_201_CREATED,
)
async def report_conversation(
    conversation_id: str,
    payload: ReportCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, str]:
    await messaging_service.report_conversation(
        conversation_id, user, payload.details
    )
    return {"status": "reported"}


@router.post(
    "/jobs/{job_id}/invitations",
    response_model=JobInvitationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def invite_worker(
    job_id: str,
    payload: JobInvitationCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> JobInvitationResponse:
    invitation, _ = await messaging_service.create_invitation(
        user, job_id, payload.worker_id, payload.message
    )
    return _invitation_response(invitation)


@router.get(
    "/messages/invitations",
    response_model=list[JobInvitationResponse],
)
async def list_invitations(
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[JobInvitationResponse]:
    invitations = (
        await JobInvitation.find(
            {"$or": [{"worker_id": str(user.id)}, {"client_id": str(user.id)}]}
        )
        .sort("-created_at")
        .limit(100)
        .to_list()
    )
    return [_invitation_response(invitation) for invitation in invitations]


@router.post(
    "/messages/invitations/{invitation_id}/accept",
    response_model=JobInvitationResponse,
)
async def accept_invitation(
    invitation_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> JobInvitationResponse:
    return _invitation_response(
        await messaging_service.update_invitation(user, invitation_id, accept=True)
    )


@router.post(
    "/messages/invitations/{invitation_id}/decline",
    response_model=JobInvitationResponse,
)
async def decline_invitation(
    invitation_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> JobInvitationResponse:
    return _invitation_response(
        await messaging_service.update_invitation(user, invitation_id, accept=False)
    )


@router.websocket("/messages/ws")
async def messaging_websocket(websocket: WebSocket, ticket: str = Query(default="")) -> None:
    origin = websocket.headers.get("origin")
    if origin not in get_settings().cors_origins:
        await websocket.close(code=4403)
        return
    client = redis.redis_client
    if client is None or not ticket:
        await websocket.close(code=4401)
        return
    digest = hashlib.sha256(ticket.encode()).hexdigest()
    try:
        ticket_json = await client.getdel(f"chat:ticket:{digest}")
    except RedisError:
        await websocket.close(code=1011)
        return
    if ticket_json is None:
        await websocket.close(code=4401)
        return
    try:
        ticket_data = json.loads(ticket_json)
    except json.JSONDecodeError:
        await websocket.close(code=4401)
        return
    if not isinstance(ticket_data, dict):
        await websocket.close(code=4401)
        return
    user_id = ticket_data.get("user_id")
    token_version = ticket_data.get("token_version")
    jti = ticket_data.get("jti")
    if (
        not isinstance(user_id, str)
        or not ObjectId.is_valid(user_id)
        or not isinstance(token_version, int)
        or not isinstance(jti, str)
    ):
        await websocket.close(code=4401)
        return
    user = await User.get(ObjectId(user_id))
    if user is None or not user.is_active or user.token_version != token_version:
        await websocket.close(code=4401)
        return

    connection_id = uuid.uuid4().hex
    connection_key = f"chat:connections:{user_id}"
    now = time.time()
    try:
        registered = await client.eval(
            _CONNECTION_RESERVATION_SCRIPT,
            2,
            connection_key,
            f"chat:presence:{user_id}",
            now,
            now + 60,
            _CONNECTION_LIMIT,
            connection_id,
        )
    except RedisError:
        await websocket.close(code=1011)
        return
    if not registered:
        await websocket.close(code=4429)
        return

    await websocket.accept()
    outbound: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    pubsub = client.pubsub()
    await pubsub.subscribe(f"chat:user:{user_id}")

    async def send_events() -> None:
        while True:
            event = await outbound.get()
            if event is None:
                return
            if event.get("type") == "server.disconnect":
                await websocket.close(code=int(event.get("code", 4401)))
                return
            await websocket.send_json(event)

    async def pump_events() -> None:
        while True:
            item = await pubsub.get_message(
                ignore_subscribe_messages=True, timeout=1.0
            )
            if item is None or item.get("data") is None:
                continue
            try:
                event = json.loads(item["data"])
            except (TypeError, json.JSONDecodeError):
                continue
            if isinstance(event, dict):
                await outbound.put(event)

    sender_task = asyncio.create_task(send_events())
    pump_task = asyncio.create_task(pump_events())
    await outbound.put({"v": 1, "type": "server.ready", "heartbeat_seconds": 20})
    if registered == 1:
        try:
            await messaging_service.broadcast_presence(user_id, True)
        except HTTPException:
            await outbound.put({"v": 1, "type": "server.disconnect", "code": 1011})
    last_checked = time.monotonic()
    last_heartbeat = last_checked

    async def maintain_connection() -> bool:
        nonlocal last_checked, last_heartbeat
        try:
            if await client.exists(f"jwt:revoked:{jti}"):
                await outbound.put(
                    {"v": 1, "type": "server.disconnect", "code": 4401}
                )
                return False
            now = time.time()
            await client.zadd(connection_key, {connection_id: now + 60})
            await client.expire(connection_key, 70)
            await client.set(f"chat:presence:{user_id}", "1", ex=60)
        except RedisError:
            await outbound.put(
                {"v": 1, "type": "server.disconnect", "code": 1011}
            )
            return False
        now_monotonic = time.monotonic()
        if now_monotonic - last_checked >= 60:
            fresh_user = await User.get(ObjectId(user_id))
            if (
                fresh_user is None
                or not fresh_user.is_active
                or fresh_user.token_version != token_version
            ):
                await outbound.put(
                    {"v": 1, "type": "server.disconnect", "code": 4401}
                )
                return False
            last_checked = now_monotonic
        last_heartbeat = now_monotonic
        await outbound.put({"v": 1, "type": "server.ping"})
        return True

    try:
        while True:
            if sender_task.done():
                await sender_task
                break
            if pump_task.done():
                await pump_task
                break
            try:
                frame = await asyncio.wait_for(websocket.receive(), timeout=20)
            except TimeoutError:
                if not await maintain_connection():
                    break
                continue
            if frame.get("type") == "websocket.disconnect":
                break
            raw = frame.get("text")
            if not isinstance(raw, str):
                await outbound.put(
                    {"v": 1, "type": "server.disconnect", "code": 1003}
                )
                break
            if (
                time.monotonic() - last_heartbeat >= 20
                and not await maintain_connection()
            ):
                break
            if len(raw.encode("utf-8")) > _MAX_FRAME_BYTES:
                await outbound.put(
                    {"v": 1, "type": "server.disconnect", "code": 1009}
                )
                break
            try:
                event = WebSocketClientEvent.model_validate_json(raw)
            except ValidationError:
                await outbound.put(
                    {"v": 1, "type": "event.error", "detail": "Invalid event"}
                )
                continue
            if event.type == "pong":
                continue
            try:
                payload = event.payload
                if event.type == "message.send":
                    message_payload = dict(payload)
                    conversation_id = message_payload.pop("conversation_id", None)
                    if not isinstance(conversation_id, str):
                        raise HTTPException(status_code=422, detail="Invalid conversation")
                    message_input = MessageCreate.model_validate(message_payload)
                    conversation = await messaging_service.get_conversation_for_user(
                        conversation_id, user
                    )
                    message, warnings = await messaging_service.send_message(
                        conversation, user, message_input
                    )
                    await outbound.put(
                        {
                            "v": 1,
                            "type": "message.ack",
                            "id": event.id,
                            "message": messaging_service.message_payload(
                                message, user_id
                            ),
                            "safety_warning": bool(warnings),
                        }
                    )
                elif event.type == "conversation.join":
                    conversation_id = payload.get("conversation_id")
                    if not isinstance(conversation_id, str):
                        raise HTTPException(status_code=422, detail="Invalid conversation")
                    conversation = await messaging_service.get_conversation_for_user(
                        conversation_id, user
                    )
                    await outbound.put(
                        {
                            "v": 1,
                            "type": "conversation.joined",
                            "conversation_id": str(conversation.id),
                        }
                    )
                elif event.type == "typing":
                    conversation_id = payload.get("conversation_id")
                    if not isinstance(conversation_id, str):
                        raise HTTPException(status_code=422, detail="Invalid conversation")
                    conversation = await messaging_service.check_typing(
                        conversation_id, user
                    )
                    allowed = await client.set(
                        f"chat:typing:{conversation_id}:{user_id}",
                        "1",
                        ex=2,
                        nx=True,
                    )
                    if allowed:
                        other_id = (
                            conversation.worker_id
                            if user_id == conversation.client_id
                            else conversation.client_id
                        )
                        await client.publish(
                            f"chat:user:{other_id}",
                            json.dumps(
                                {
                                    "v": 1,
                                    "type": "typing",
                                    "conversation_id": conversation_id,
                                    "user_id": user_id,
                                }
                            ),
                        )
                elif event.type == "message.read":
                    conversation_id = payload.get("conversation_id")
                    seq = payload.get("seq")
                    if not isinstance(conversation_id, str) or not isinstance(seq, int) or isinstance(seq, bool):
                        raise HTTPException(status_code=422, detail="Invalid read cursor")
                    await messaging_service.mark_read(conversation_id, user, seq)
                elif event.type == "ack":
                    conversation_id = payload.get("conversation_id")
                    seq = payload.get("seq")
                    if not isinstance(conversation_id, str) or not isinstance(seq, int) or isinstance(seq, bool):
                        raise HTTPException(status_code=422, detail="Invalid delivery cursor")
                    await messaging_service.acknowledge_delivery(
                        conversation_id, user, seq
                    )
            except HTTPException as exc:
                await outbound.put(
                    {
                        "v": 1,
                        "type": "event.error",
                        "id": event.id,
                        "status": exc.status_code,
                        "detail": exc.detail,
                    }
                )
            except ValidationError:
                await outbound.put(
                    {
                        "v": 1,
                        "type": "event.error",
                        "id": event.id,
                        "status": 422,
                        "detail": "Invalid event payload",
                    }
                )
    except WebSocketDisconnect:
        pass
    finally:
        sender_task.cancel()
        pump_task.cancel()
        await asyncio.gather(sender_task, pump_task, return_exceptions=True)
        await pubsub.aclose()
        try:
            went_offline = await client.eval(
                _CONNECTION_RELEASE_SCRIPT,
                2,
                connection_key,
                f"chat:presence:{user_id}",
                connection_id,
            )
            if went_offline:
                await messaging_service.broadcast_presence(user_id, False)
        except (RedisError, HTTPException):
            logger.warning("chat_connection_cleanup_failed", user_id=user_id)
