import json
import re
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import bleach  # type: ignore[import-untyped]
from beanie.odm.queries.update import UpdateResponse
from bson import ObjectId
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError, PyMongoError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.db import redis
from app.models.audit import AuditEvent
from app.models.marketplace import ContentReport, Gig, JobPost, Proposal, WorkOrder
from app.models.messaging import (
    ChatBlock,
    ChatMessage,
    Conversation,
    JobInvitation,
    MessagingContext,
    OfferDetails,
)
from app.models.profile import UserProfile
from app.models.user import User
from app.schemas.messaging import ConversationCreate, MessageCreate
from app.services.notifications import notify

_DAILY_RESERVATION_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
if count > tonumber(ARGV[2]) then
  redis.call('DECR', KEYS[1])
  return 0
end
return count
"""
_CONTACT_PATTERNS = {
    "external_link": re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE),
    "bangladesh_phone": re.compile(r"(?<!\d)(?:\+?880|0)?1[3-9](?:[\s.-]?\d){8}(?!\d)"),
    "off_platform_payment": re.compile(r"\b(?:bkash|b-kash|nagad|rocket|whatsapp)\b", re.IGNORECASE),
}


class MessagingService:
    @property
    def redis_client(self) -> Redis:
        if redis.redis_client is None:
            raise HTTPException(status_code=503, detail="Messaging service unavailable")
        return redis.redis_client

    async def create_conversation(self, user: User, payload: ConversationCreate) -> Conversation:
        user_id = str(user.id)
        if payload.context_type == "gig":
            gig_object_id = self._object_id(payload.context_id, "Gig not found")
            context_id = str(gig_object_id)
            gig = await Gig.get(gig_object_id)
            if gig is None or gig.status != "published" or gig.moderation_hidden:
                raise HTTPException(status_code=404, detail="Gig not found")
            worker = await User.get(self._object_id(gig.worker_id, "Gig not found"))
            if worker is None or not worker.is_active or "worker" not in worker.roles:
                raise HTTPException(status_code=404, detail="Gig not found")
            if gig.worker_id == user_id:
                raise HTTPException(status_code=403, detail="Cannot message yourself")
            self._require_role(user, "client")
            client_id, worker_id = user_id, gig.worker_id
        elif payload.context_type == "profile":
            worker_id = str(self._object_id(payload.context_id, "Worker profile not found"))
            context_id = worker_id
            profile = await UserProfile.find_one(UserProfile.user_id == worker_id)
            worker = await User.get(ObjectId(worker_id))
            if (
                profile is None
                or not profile.public_worker
                or worker is None
                or not worker.is_active
                or "worker" not in worker.roles
            ):
                raise HTTPException(status_code=404, detail="Worker profile not found")
            if worker_id == user_id:
                raise HTTPException(status_code=403, detail="Cannot message yourself")
            self._require_role(user, "client")
            client_id = user_id
        else:
            proposal_id = self._object_id(payload.context_id, "Proposal not found")
            context_id = str(proposal_id)
            proposal = await Proposal.get(proposal_id)
            if proposal is None or proposal.status not in {"submitted", "accepted"}:
                raise HTTPException(status_code=404, detail="Proposal not found")
            if user_id not in {proposal.client_id, proposal.worker_id}:
                raise HTTPException(status_code=404, detail="Proposal not found")
            client_id, worker_id = proposal.client_id, proposal.worker_id

        return await self._create_for_pair(
            user,
            payload.context_type,
            context_id,
            client_id,
            worker_id,
        )

    async def create_invitation(
        self, user: User, job_id: str, worker_id: str, initial_message: str | None
    ) -> tuple[JobInvitation, Conversation]:
        self._require_role(user, "client")
        job = await self._get_job(job_id)
        if job.client_id != str(user.id):
            raise HTTPException(status_code=404, detail="Job not found")
        if job.status != "open" or job.moderation_hidden:
            raise HTTPException(status_code=409, detail="Job is not open for invitations")
        worker_object_id = self._object_id(worker_id, "Worker not found")
        worker_id = str(worker_object_id)
        worker = await User.get(worker_object_id)
        profile = await UserProfile.find_one(UserProfile.user_id == worker_id)
        if (
            worker is None
            or not worker.is_active
            or "worker" not in worker.roles
            or profile is None
            or not profile.public_worker
        ):
            raise HTTPException(status_code=404, detail="Worker not found")
        await self._require_unblocked(str(user.id), worker_id)

        existing = await JobInvitation.find_one(
            JobInvitation.job_id == job_id,
            JobInvitation.worker_id == worker_id,
        )
        if existing is not None:
            if not existing.conversation_id:
                conversation = await self._create_for_pair(
                    user,
                    "invitation",
                    str(existing.id),
                    existing.client_id,
                    existing.worker_id,
                )
                existing.conversation_id = str(conversation.id)
                await existing.save()
                return existing, conversation
            conversation = await self._get_conversation(existing.conversation_id)
            return existing, conversation

        reservation_key = await self._reserve_new_conversation(str(user.id))
        invitation = JobInvitation(
            job_id=job_id,
            client_id=str(user.id),
            worker_id=worker_id,
            conversation_id="",
        )
        try:
            await invitation.insert()
        except DuplicateKeyError:
            await self._release_reservation(reservation_key)
            existing = await JobInvitation.find_one(
                JobInvitation.job_id == job_id,
                JobInvitation.worker_id == worker_id,
            )
            if existing is None:
                raise HTTPException(status_code=409, detail="Invitation is already processing")
            if not existing.conversation_id:
                conversation = await self._create_for_pair(
                    user,
                    "invitation",
                    str(existing.id),
                    existing.client_id,
                    existing.worker_id,
                )
                existing.conversation_id = str(conversation.id)
                await existing.save()
                return existing, conversation
            return existing, await self._get_conversation(existing.conversation_id)
        except PyMongoError:
            await self._release_reservation(reservation_key)
            raise
        try:
            conversation = await self._create_for_pair(
                user,
                "invitation",
                str(invitation.id),
                invitation.client_id,
                invitation.worker_id,
            reservation_key=reservation_key,
            )
            invitation.conversation_id = str(conversation.id)
            invitation.updated_at = datetime.now(UTC)
            await invitation.save()
        except PyMongoError:
            await invitation.delete()
            raise

        await notify(
            worker_id,
            str(user.id),
            "job_invitation",
            "invitation",
            str(invitation.id),
        )
        await self._publish(
            worker_id,
            {
                "v": 1,
                "type": "invitation.new",
                "invitation_id": str(invitation.id),
                "conversation_id": str(conversation.id),
            },
        )
        if initial_message and initial_message.strip():
            await self.send_message(
                conversation,
                user,
                MessageCreate(
                    client_message_id=f"invite_{uuid.uuid4().hex}",
                    body=initial_message,
                ),
            )
        return invitation, conversation

    async def update_invitation(
        self, user: User, invitation_id: str, accept: bool
    ) -> JobInvitation:
        invitation = await self._get_invitation(invitation_id)
        if invitation.worker_id != str(user.id):
            raise HTTPException(status_code=404, detail="Invitation not found")
        target_status = "accepted" if accept else "declined"
        result = await JobInvitation.find_one(
            {"_id": ObjectId(invitation_id), "status": "pending"}
        ).update(
            {"$set": {"status": target_status, "updated_at": datetime.now(UTC)}},
            response_type=UpdateResponse.NEW_DOCUMENT,
        )
        if not isinstance(result, JobInvitation):
            if invitation.status == target_status:
                return invitation
            raise HTTPException(status_code=409, detail="Invitation is no longer pending")
        await self._publish(
            invitation.client_id,
            {
                "v": 1,
                "type": "invitation.updated",
                "invitation_id": invitation_id,
                "status": target_status,
            },
        )
        await notify(
            invitation.client_id,
            str(user.id),
            "job_invitation",
            "invitation",
            invitation_id,
        )
        return result

    async def list_conversations(self, user: User) -> list[dict[str, Any]]:
        user_id = str(user.id)
        conversations = (
            await Conversation.find(
                {"$or": [{"client_id": user_id}, {"worker_id": user_id}]}
            )
            .sort("-updated_at")
            .limit(100)
            .to_list()
        )
        other_ids = [
            conversation.worker_id
            if user_id == conversation.client_id
            else conversation.client_id
            for conversation in conversations
        ]
        try:
            online_values = (
                await self.redis_client.mget(
                    [f"chat:presence:{other_id}" for other_id in other_ids]
                )
                if other_ids
                else []
            )
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Messaging service unavailable") from exc
        results: list[dict[str, Any]] = []
        for conversation, other_id, online_value in zip(
            conversations, other_ids, online_values, strict=True
        ):
            profile = await UserProfile.find_one(UserProfile.user_id == other_id)
            name = (
                profile.name_en or profile.name_bn
                if profile is not None
                else "LutuGo member"
            )
            unread = (
                conversation.client_unread_count
                if user_id == conversation.client_id
                else conversation.worker_unread_count
            )
            results.append(
                {
                    "id": str(conversation.id),
                    "context_type": conversation.context_type,
                    "context_id": conversation.context_id,
                    "other_user_id": other_id,
                    "other_user_name": name,
                    "viewer_role": (
                        "client" if user_id == conversation.client_id else "worker"
                    ),
                    "is_online": online_value is not None,
                    "last_seq": conversation.last_seq,
                    "unread_count": unread,
                    "last_message_preview": conversation.last_message_preview,
                    "updated_at": conversation.updated_at,
                }
            )
        return results

    async def conversation_summary(
        self, conversation: Conversation, user: User
    ) -> dict[str, Any]:
        self._require_participant(conversation, user)
        user_id = str(user.id)
        other_id = (
            conversation.worker_id
            if user_id == conversation.client_id
            else conversation.client_id
        )
        profile = await UserProfile.find_one(UserProfile.user_id == other_id)
        try:
            is_online = bool(
                await self.redis_client.exists(f"chat:presence:{other_id}")
            )
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Messaging service unavailable") from exc
        return {
            "id": str(conversation.id),
            "context_type": conversation.context_type,
            "context_id": conversation.context_id,
            "other_user_id": other_id,
            "other_user_name": (
                profile.name_en or profile.name_bn
                if profile is not None
                else "LutuGo member"
            ),
            "viewer_role": "client" if user_id == conversation.client_id else "worker",
            "is_online": is_online,
            "last_seq": conversation.last_seq,
            "unread_count": (
                conversation.client_unread_count
                if user_id == conversation.client_id
                else conversation.worker_unread_count
            ),
            "last_message_preview": conversation.last_message_preview,
            "updated_at": conversation.updated_at,
        }

    async def list_messages(
        self, conversation_id: str, user: User, before_seq: int | None, limit: int
    ) -> list[ChatMessage]:
        conversation = await self._get_conversation(conversation_id)
        self._require_participant(conversation, user)
        query: dict[str, Any] = {"conversation_id": conversation_id}
        if before_seq is not None:
            query["seq"] = {"$lt": before_seq}
        messages = (
            await ChatMessage.find(query)
            .sort("-seq")
            .limit(limit)
            .to_list()
        )
        return list(reversed(messages))

    async def send_message(
        self, conversation: Conversation, user: User, payload: MessageCreate
    ) -> tuple[ChatMessage, list[str]]:
        sender_id = str(user.id)
        self._require_participant(conversation, user)
        await self._require_unblocked(conversation.client_id, conversation.worker_id)
        previous = await ChatMessage.find_one(
            ChatMessage.conversation_id == str(conversation.id),
            ChatMessage.sender_id == sender_id,
            ChatMessage.client_message_id == payload.client_message_id,
        )
        if previous is not None:
            flags = self._contact_flags(previous.body)
            await self._broadcast_message(conversation, previous)
            return previous, flags
        await self._check_message_rate(sender_id)

        if payload.offer is not None:
            if sender_id != conversation.worker_id:
                raise HTTPException(status_code=403, detail="Only workers can send custom offers")
            kind = "custom_offer"
            body = self._clean(payload.offer.description)
            offer = OfferDetails(
                amount_poisha=payload.offer.amount_poisha,
                delivery_days=payload.offer.delivery_days,
                description=body,
            )
        else:
            kind = "text"
            body = self._clean(payload.body)
            offer = None
        warnings = self._contact_flags(body)
        warning_count = self._contact_match_count(body)

        updated = await Conversation.find_one(
            Conversation.id == conversation.id
        ).update(
            {
                "$inc": {"last_seq": 1},
                "$set": {"updated_at": datetime.now(UTC)},
            },
            response_type=UpdateResponse.NEW_DOCUMENT,
        )
        if not isinstance(updated, Conversation):
            raise HTTPException(status_code=404, detail="Conversation not found")
        message = ChatMessage(
            conversation_id=str(conversation.id),
            sender_id=sender_id,
            client_message_id=payload.client_message_id,
            seq=updated.last_seq,
            kind=kind,
            body=body,
            offer=offer,
            offer_status="pending" if kind == "custom_offer" else None,
            safety_categories=warnings,
        )
        try:
            await message.insert()
        except DuplicateKeyError:
            previous = await ChatMessage.find_one(
                ChatMessage.conversation_id == str(conversation.id),
                ChatMessage.sender_id == sender_id,
                ChatMessage.client_message_id == payload.client_message_id,
            )
            if previous is None:
                raise HTTPException(status_code=409, detail="Message is already processing")
            await self._broadcast_message(conversation, previous)
            return previous, warnings

        recipient_id = (
            conversation.worker_id
            if sender_id == conversation.client_id
            else conversation.client_id
        )
        unread_field = (
            "worker_unread_count"
            if recipient_id == conversation.worker_id
            else "client_unread_count"
        )
        await Conversation.find_one(
            Conversation.id == conversation.id
        ).update(
            {"$inc": {unread_field: 1}},
        )
        await Conversation.find_one(
            {
                "_id": conversation.id,
                "last_message_seq": {"$lt": message.seq},
            }
        ).update(
            {
                "$set": {
                    "last_message_seq": message.seq,
                    "last_message_preview": (
                        f"Custom offer: {format_poisha(offer.amount_poisha)}"
                        if offer is not None
                        else body[:160]
                    ),
                    "updated_at": message.created_at,
                }
            }
        )
        if warnings:
            await AuditEvent(
                event="chat_off_platform_contact_detected",
                actor_id=sender_id,
                details={
                    "conversation_id": str(conversation.id),
                    "categories": warnings,
                    "match_count": warning_count,
                },
            ).insert()
            await self._publish(
                sender_id,
                {
                    "v": 1,
                    "type": "message.safety_warning",
                    "conversation_id": str(conversation.id),
                    "categories": warnings,
                    "message": "Keep payments and contact details on LutuGo to stay protected.",
                },
            )
        await notify(
            recipient_id,
            sender_id,
            "new_message",
            "message",
            str(message.id),
        )
        await self._broadcast_message(conversation, message)
        return message, warnings

    async def mark_read(
        self, conversation_id: str, user: User, seq: int
    ) -> int:
        conversation = await self._get_conversation(conversation_id)
        self._require_participant(conversation, user)
        if seq < 0 or seq > conversation.last_seq:
            raise HTTPException(status_code=422, detail="Invalid read cursor")
        user_id = str(user.id)
        if user_id == conversation.client_id:
            cursor_field = "client_read_seq"
            unread_field = "client_unread_count"
        else:
            cursor_field = "worker_read_seq"
            unread_field = "worker_unread_count"
        current_seq = getattr(conversation, cursor_field)
        if seq <= current_seq:
            return current_seq
        incoming = await ChatMessage.find(
            {
                "conversation_id": conversation_id,
                "sender_id": {"$ne": user_id},
                "seq": {"$gt": current_seq, "$lte": seq},
            }
        ).count()
        await Conversation.find_one(
            {"_id": conversation.id, cursor_field: current_seq}
        ).update(
            {
                "$set": {cursor_field: seq},
                "$inc": {unread_field: -min(incoming, getattr(conversation, unread_field))},
            }
        )
        other_id = (
            conversation.worker_id
            if user_id == conversation.client_id
            else conversation.client_id
        )
        await self._publish(
            other_id,
            {
                "v": 1,
                "type": "message.read",
                "conversation_id": conversation_id,
                "user_id": user_id,
                "seq": seq,
            },
        )
        return seq

    async def acknowledge_delivery(
        self, conversation_id: str, user: User, seq: int
    ) -> None:
        conversation = await self._get_conversation(conversation_id)
        self._require_participant(conversation, user)
        if seq < 0 or seq > conversation.last_seq:
            raise HTTPException(status_code=422, detail="Invalid delivery cursor")
        user_id = str(user.id)
        cursor_field = (
            "client_delivered_seq"
            if user_id == conversation.client_id
            else "worker_delivered_seq"
        )
        await Conversation.find_one(
            Conversation.id == conversation.id
        ).update({"$max": {cursor_field: seq}})
        other_id = (
            conversation.worker_id
            if user_id == conversation.client_id
            else conversation.client_id
        )
        await self._publish(
            other_id,
            {
                "v": 1,
                "type": "message.delivered",
                "conversation_id": conversation_id,
                "user_id": user_id,
                "seq": seq,
            },
        )

    async def delete_for_me(
        self, message_id: str, user: User, unsend: bool
    ) -> ChatMessage:
        message = await self._get_message(message_id)
        conversation = await self._get_conversation(message.conversation_id)
        self._require_participant(conversation, user)
        user_id = str(user.id)
        if unsend:
            if (
                message.sender_id != user_id
                or message.is_unsent
                or (datetime.now(UTC) - message.created_at).total_seconds() > 120
            ):
                raise HTTPException(status_code=409, detail="Message can no longer be unsent")
            now = datetime.now(UTC)
            result = await ChatMessage.find_one(
                {"_id": ObjectId(message_id), "sender_id": user_id, "is_unsent": False}
            ).update(
                {"$set": {"body": "", "is_unsent": True, "unsent_at": now}},
                response_type=UpdateResponse.NEW_DOCUMENT,
            )
            if not isinstance(result, ChatMessage):
                raise HTTPException(status_code=409, detail="Message can no longer be unsent")
            message = result
            await AuditEvent(
                event="chat_message_unsent",
                actor_id=user_id,
                details={"conversation_id": message.conversation_id, "message_id": message_id},
            ).insert()
        else:
            await ChatMessage.find_one(
                ChatMessage.id == ObjectId(message_id)
            ).update({"$addToSet": {"deleted_for": user_id}})
            if user_id not in message.deleted_for:
                message.deleted_for.append(user_id)
            await AuditEvent(
                event="chat_message_deleted_for_me",
                actor_id=user_id,
                details={"conversation_id": message.conversation_id, "message_id": message_id},
            ).insert()
        await self._broadcast(
            conversation,
            {
                "v": 1,
                "type": "message.updated",
                "message": self.message_payload(message, user_id),
            },
        )
        return message

    async def accept_offer(self, message_id: str, user: User) -> WorkOrder:
        message = await self._get_message(message_id)
        conversation = await self._get_conversation(message.conversation_id)
        self._require_participant(conversation, user)
        if (
            str(user.id) != conversation.client_id
            or message.kind != "custom_offer"
            or message.offer is None
            or message.sender_id != conversation.worker_id
            or message.is_unsent
        ):
            raise HTTPException(status_code=404, detail="Custom offer not found")
        await self._require_unblocked(conversation.client_id, conversation.worker_id)
        if message.offer_status != "pending":
            existing = await WorkOrder.find_one(
                WorkOrder.source_type == "custom_offer",
                WorkOrder.source_id == message_id,
            )
            if existing is not None:
                return existing
            raise HTTPException(status_code=409, detail="Custom offer is no longer pending")
        order = WorkOrder(
            client_id=conversation.client_id,
            worker_id=conversation.worker_id,
            source_type="custom_offer",
            source_id=message_id,
            amount_poisha=message.offer.amount_poisha,
            delivery_days=message.offer.delivery_days,
        )
        try:
            await order.insert()
        except DuplicateKeyError:
            existing = await WorkOrder.find_one(
                WorkOrder.source_type == "custom_offer",
                WorkOrder.source_id == message_id,
            )
            if existing is None:
                raise HTTPException(status_code=409, detail="Offer acceptance is processing")
            updated = await ChatMessage.find_one(
                {"_id": ObjectId(message_id), "offer_status": "pending"}
            ).update({"$set": {"offer_status": "accepted"}})
            if updated is not None:
                await self._broadcast(
                    conversation,
                    {
                        "v": 1,
                        "type": "offer.accepted",
                        "message_id": message_id,
                        "order_id": str(existing.id),
                    },
                )
            return existing
        updated = await ChatMessage.find_one(
            {"_id": ObjectId(message_id), "offer_status": "pending"}
        ).update(
            {"$set": {"offer_status": "accepted"}},
            response_type=UpdateResponse.NEW_DOCUMENT,
        )
        if not isinstance(updated, ChatMessage):
            await order.delete()
            raise HTTPException(status_code=409, detail="Custom offer is no longer pending")
        await notify(
            conversation.worker_id,
            conversation.client_id,
            "order_created",
            "order",
            str(order.id),
        )
        await self._broadcast(
            conversation,
            {
                "v": 1,
                "type": "offer.accepted",
                "message_id": message_id,
                "order_id": str(order.id),
            },
        )
        return order

    async def block_user(self, user: User, other_user_id: str) -> None:
        blocker_id = str(user.id)
        other_id = str(self._object_id(other_user_id, "User not found"))
        if blocker_id == other_id:
            raise HTTPException(status_code=400, detail="Cannot block yourself")
        other = await User.get(ObjectId(other_id))
        if other is None or not other.is_active:
            raise HTTPException(status_code=404, detail="User not found")
        block = ChatBlock(blocker_id=blocker_id, blocked_id=other_id)
        try:
            await block.insert()
        except DuplicateKeyError:
            pass
        await self._publish(
            other_id,
            {"v": 1, "type": "user.blocked", "user_id": blocker_id},
        )

    async def unblock_user(self, user: User, other_user_id: str) -> None:
        blocker_id = str(user.id)
        other_id = str(self._object_id(other_user_id, "User not found"))
        await ChatBlock.find_one(
            ChatBlock.blocker_id == blocker_id,
            ChatBlock.blocked_id == other_id,
        ).delete()

    async def report_conversation(
        self, conversation_id: str, user: User, details: str
    ) -> None:
        conversation = await self._get_conversation(conversation_id)
        self._require_participant(conversation, user)
        reporter_id = str(user.id)
        target_id = (
            conversation.worker_id
            if reporter_id == conversation.client_id
            else conversation.client_id
        )
        report = ContentReport(
            reporter_id=reporter_id,
            target_type="user",
            target_id=target_id,
            reason="other",
            details=f"Conversation {conversation_id}: {self._clean(details)}",
        )
        try:
            await report.insert()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="You have already reported this user") from exc

    async def get_conversation_for_user(
        self, conversation_id: str, user: User
    ) -> Conversation:
        conversation = await self._get_conversation(conversation_id)
        self._require_participant(conversation, user)
        return conversation

    async def check_typing(self, conversation_id: str, user: User) -> Conversation:
        conversation = await self.get_conversation_for_user(conversation_id, user)
        await self._require_unblocked(conversation.client_id, conversation.worker_id)
        return conversation

    async def broadcast_presence(self, user_id: str, is_online: bool) -> None:
        conversations = await Conversation.find(
            {"$or": [{"client_id": user_id}, {"worker_id": user_id}]}
        ).limit(500).to_list()
        other_ids = {
            conversation.worker_id
            if user_id == conversation.client_id
            else conversation.client_id
            for conversation in conversations
        }
        for other_id in other_ids:
            await self._publish(
                other_id,
                {
                    "v": 1,
                    "type": "user.presence",
                    "user_id": user_id,
                    "is_online": is_online,
                },
            )

    @staticmethod
    def message_payload(message: ChatMessage, viewer_id: str) -> dict[str, Any]:
        deleted_for_me = viewer_id in message.deleted_for
        return {
            "id": str(message.id),
            "conversation_id": message.conversation_id,
            "sender_id": message.sender_id,
            "client_message_id": message.client_message_id,
            "seq": message.seq,
            "kind": message.kind,
            "body": "" if deleted_for_me or message.is_unsent else message.body,
            "offer": (
                message.offer.model_dump(mode="json")
                if message.offer and not deleted_for_me and not message.is_unsent
                else None
            ),
            "offer_status": message.offer_status,
            "safety_categories": message.safety_categories,
            "created_at": message.created_at.isoformat(),
            "is_deleted_for_me": deleted_for_me,
            "is_unsent": message.is_unsent,
        }

    async def _create_for_pair(
        self,
        user: User,
        context_type: MessagingContext,
        context_id: str,
        client_id: str,
        worker_id: str,
        reservation_key: str | None = None,
    ) -> Conversation:
        if client_id == worker_id:
            raise HTTPException(status_code=403, detail="Cannot message yourself")
        await self._require_unblocked(client_id, worker_id)
        existing = await Conversation.find_one(
            Conversation.context_type == context_type,
            Conversation.context_id == context_id,
            Conversation.client_id == client_id,
            Conversation.worker_id == worker_id,
        )
        if existing is not None:
            if reservation_key is not None:
                await self._release_reservation(reservation_key)
            return existing

        reservation_key = reservation_key or await self._reserve_new_conversation(
            str(user.id)
        )
        conversation = Conversation(
            context_type=context_type,
            context_id=context_id,
            client_id=client_id,
            worker_id=worker_id,
            created_by=str(user.id),
        )
        try:
            await conversation.insert()
        except DuplicateKeyError:
            await self._release_reservation(reservation_key)
            existing = await Conversation.find_one(
                Conversation.context_type == context_type,
                Conversation.context_id == context_id,
                Conversation.client_id == client_id,
                Conversation.worker_id == worker_id,
            )
            if existing is None:
                raise HTTPException(status_code=409, detail="Conversation is already processing")
            return existing
        except PyMongoError:
            await self._release_reservation(reservation_key)
            raise
        except HTTPException:
            await self._release_reservation(reservation_key)
            raise
        await self._publish(
            worker_id if str(user.id) == client_id else client_id,
            {
                "v": 1,
                "type": "conversation.new",
                "conversation_id": str(conversation.id),
            },
        )
        return conversation

    async def _reserve_new_conversation(self, user_id: str) -> str:
        now = datetime.now(UTC)
        key = f"chat:new-conversations:{user_id}:{now.date().isoformat()}"
        try:
            count = await self.redis_client.eval(
                _DAILY_RESERVATION_SCRIPT,
                1,
                key,
                172800,
                get_settings().chat_new_conversations_daily_limit,
            )
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Messaging service unavailable") from exc
        if not count:
            raise HTTPException(status_code=429, detail="Daily new conversation limit reached")
        return key

    async def _release_reservation(self, key: str) -> None:
        try:
            await self.redis_client.decr(key)
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Messaging service unavailable") from exc

    async def _check_message_rate(self, user_id: str) -> None:
        now_window = int(time.time() // 10)
        key = f"chat:message-rate:{user_id}:{now_window}"
        try:
            count = await self.redis_client.incr(key)
            if count == 1:
                await self.redis_client.expire(key, 12)
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Messaging service unavailable") from exc
        if count > 20:
            raise HTTPException(status_code=429, detail="Too many messages; please slow down")

    async def _require_unblocked(self, first_id: str, second_id: str) -> None:
        block = await ChatBlock.find_one(
            {
                "$or": [
                    {"blocker_id": first_id, "blocked_id": second_id},
                    {"blocker_id": second_id, "blocked_id": first_id},
                ]
            }
        )
        if block is not None:
            raise HTTPException(status_code=403, detail="Messaging is unavailable")

    async def _broadcast_message(
        self, conversation: Conversation, message: ChatMessage
    ) -> None:
        for participant_id in (conversation.client_id, conversation.worker_id):
            await self._publish(
                participant_id,
                {
                    "v": 1,
                    "type": "message.new",
                    "message": self.message_payload(message, participant_id),
                },
            )

    async def _broadcast(
        self, conversation: Conversation, payload: dict[str, Any]
    ) -> None:
        for participant_id in (conversation.client_id, conversation.worker_id):
            user_payload = dict(payload)
            message_payload = user_payload.get("message")
            if isinstance(message_payload, dict):
                message_id = message_payload.get("id")
                if message_id:
                    message = await ChatMessage.get(ObjectId(str(message_id)))
                    if message is not None:
                        user_payload["message"] = self.message_payload(
                            message, participant_id
                        )
            await self._publish(participant_id, user_payload)

    async def _publish(self, user_id: str, payload: dict[str, Any]) -> None:
        try:
            await self.redis_client.publish(f"chat:user:{user_id}", json.dumps(payload))
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Live messaging is temporarily unavailable") from exc

    @staticmethod
    def _contact_flags(value: str) -> list[str]:
        return [name for name, pattern in _CONTACT_PATTERNS.items() if pattern.search(value)]

    @staticmethod
    def _contact_match_count(value: str) -> int:
        return sum(
            len(pattern.findall(value)) for pattern in _CONTACT_PATTERNS.values()
        )

    @staticmethod
    def _clean(value: str) -> str:
        cleaned = str(bleach.clean(value, tags=[], attributes={}, strip=True)).strip()
        if not cleaned:
            raise HTTPException(status_code=422, detail="Message cannot be empty after sanitization")
        return cleaned

    @staticmethod
    def _require_role(user: User, role: str) -> None:
        if role not in user.roles:
            raise HTTPException(status_code=403, detail=f"{role.capitalize()} role is required")

    @staticmethod
    def _require_participant(conversation: Conversation, user: User) -> None:
        if str(user.id) not in {conversation.client_id, conversation.worker_id}:
            raise HTTPException(status_code=404, detail="Conversation not found")

    @staticmethod
    def _object_id(value: str, detail: str) -> ObjectId:
        if not ObjectId.is_valid(value):
            raise HTTPException(status_code=404, detail=detail)
        return ObjectId(value)

    @staticmethod
    async def _get_conversation(conversation_id: str) -> Conversation:
        if not ObjectId.is_valid(conversation_id):
            raise HTTPException(status_code=404, detail="Conversation not found")
        conversation = await Conversation.get(ObjectId(conversation_id))
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return conversation

    @staticmethod
    async def _get_message(message_id: str) -> ChatMessage:
        if not ObjectId.is_valid(message_id):
            raise HTTPException(status_code=404, detail="Message not found")
        message = await ChatMessage.get(ObjectId(message_id))
        if message is None:
            raise HTTPException(status_code=404, detail="Message not found")
        return message

    @staticmethod
    async def _get_invitation(invitation_id: str) -> JobInvitation:
        if not ObjectId.is_valid(invitation_id):
            raise HTTPException(status_code=404, detail="Invitation not found")
        invitation = await JobInvitation.get(ObjectId(invitation_id))
        if invitation is None:
            raise HTTPException(status_code=404, detail="Invitation not found")
        return invitation

    @staticmethod
    async def _get_job(job_id: str) -> JobPost:
        if not ObjectId.is_valid(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        job = await JobPost.get(ObjectId(job_id))
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return job


def format_poisha(amount: int) -> str:
    return f"৳{amount / 100:,.2f}"
