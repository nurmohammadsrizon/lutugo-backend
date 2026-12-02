from datetime import UTC, datetime
from typing import Literal

import bleach  # type: ignore[import-untyped]
from beanie.odm.queries.update import UpdateResponse
from bson import ObjectId
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError
from pymongo.results import UpdateResult

from app.models.audit import AuditEvent
from app.models.marketplace import (
    Gig,
    JobPost,
    OrderDispute,
    OrderMessage,
    PaymentLedgerEntry,
    Proposal,
    WorkOrder,
)
from app.models.user import User
from app.schemas.marketplace import (
    DisputeCreate,
    DisputeDecision,
    FundingConfirmation,
    MessageCreate,
    ProposalCreate,
)
from app.services.notifications import notify


class OrderService:
    async def submit_proposal(
        self, job_id: str, user: User, payload: ProposalCreate
    ) -> Proposal:
        job = await self._get_job(job_id)
        if job.status != "open":
            raise HTTPException(status_code=409, detail="Job is not open")
        if job.client_id == str(user.id):
            raise HTTPException(status_code=403, detail="Cannot propose on your own job")
        if "worker" not in user.roles:
            raise HTTPException(status_code=403, detail="Worker role is required")
        if not job.budget_min_poisha <= payload.amount_poisha <= job.budget_max_poisha:
            raise HTTPException(status_code=422, detail="Proposal amount is outside the job budget")
        proposal = Proposal(
            job_id=job_id,
            client_id=job.client_id,
            worker_id=str(user.id),
            amount_poisha=payload.amount_poisha,
            delivery_days=payload.delivery_days,
            message=self._clean(payload.message),
        )
        try:
            await proposal.insert()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="You have already proposed on this job") from exc
        await notify(
            proposal.client_id, proposal.worker_id, "proposal_received", "proposal", str(proposal.id)
        )
        return proposal

    async def proposals_for_job(self, job_id: str, user: User) -> list[Proposal]:
        job = await self._get_job(job_id)
        if job.client_id != str(user.id):
            raise HTTPException(status_code=404, detail="Job not found")
        return (
            await Proposal.find(Proposal.job_id == job_id)
            .sort("-created_at")
            .limit(100)
            .to_list()
        )

    async def my_proposals(self, user: User) -> list[Proposal]:
        return (
            await Proposal.find(Proposal.worker_id == str(user.id))
            .sort("-created_at")
            .limit(100)
            .to_list()
        )

    async def withdraw_proposal(self, proposal_id: str, user: User) -> Proposal:
        proposal = await self._get_proposal(proposal_id)
        if proposal.worker_id != str(user.id):
            raise HTTPException(status_code=404, detail="Proposal not found")
        result = await Proposal.find_one(
            {"_id": ObjectId(proposal_id), "status": "submitted"}
        ).update({"$set": {"status": "withdrawn", "updated_at": datetime.now(UTC)}})
        if not isinstance(result, UpdateResult) or result.matched_count == 0:
            raise HTTPException(status_code=409, detail="Proposal is no longer pending")
        proposal.status = "withdrawn"
        await notify(
            proposal.client_id,
            proposal.worker_id,
            "proposal_withdrawn",
            "proposal",
            proposal_id,
        )
        return proposal

    async def decide_proposal(
        self, proposal_id: str, user: User, accept: bool
    ) -> WorkOrder | None:
        proposal = await self._get_proposal(proposal_id)
        if proposal.client_id != str(user.id):
            raise HTTPException(status_code=404, detail="Proposal not found")
        if proposal.status != "submitted":
            raise HTTPException(status_code=409, detail="Proposal is no longer pending")
        if not accept:
            result = await Proposal.find_one(
                {"_id": ObjectId(proposal_id), "status": "submitted"}
            ).update({"$set": {"status": "rejected", "updated_at": datetime.now(UTC)}})
            if not isinstance(result, UpdateResult) or result.matched_count == 0:
                raise HTTPException(status_code=409, detail="Proposal is no longer pending")
            proposal.status = "rejected"
            await notify(
                proposal.worker_id,
                proposal.client_id,
                "proposal_rejected",
                "proposal",
                proposal_id,
            )
            return None

        job = await self._get_job(proposal.job_id)
        if job.status != "open":
            raise HTTPException(status_code=409, detail="Job is no longer open")
        order = WorkOrder(
            client_id=proposal.client_id,
            worker_id=proposal.worker_id,
            source_type="proposal",
            source_id=proposal_id,
            proposal_id=proposal_id,
            amount_poisha=proposal.amount_poisha,
            delivery_days=proposal.delivery_days,
        )
        try:
            await order.insert()
        except DuplicateKeyError:
            existing = await WorkOrder.find_one(WorkOrder.proposal_id == proposal_id)
            if existing is not None:
                return existing
            raise HTTPException(status_code=409, detail="Proposal acceptance is already processing")

        job_result = await JobPost.find_one(
            {"_id": ObjectId(proposal.job_id), "status": "open"}
        ).update({"$set": {"status": "filled", "updated_at": datetime.now(UTC)}})
        if not isinstance(job_result, UpdateResult) or job_result.matched_count == 0:
            await order.delete()
            raise HTTPException(status_code=409, detail="Job has already been filled or closed")

        proposal_result = await Proposal.find_one(
            {"_id": ObjectId(proposal_id), "status": "submitted"}
        ).update({"$set": {"status": "accepted", "updated_at": datetime.now(UTC)}})
        if not isinstance(proposal_result, UpdateResult) or proposal_result.matched_count == 0:
            await JobPost.find_one({"_id": ObjectId(proposal.job_id), "status": "filled"}).update(
                {"$set": {"status": "open", "updated_at": datetime.now(UTC)}}
            )
            await order.delete()
            raise HTTPException(status_code=409, detail="Proposal is no longer pending")
        await Proposal.find(
            {"job_id": proposal.job_id, "status": "submitted", "_id": {"$ne": ObjectId(proposal_id)}}
        ).update({"$set": {"status": "rejected", "updated_at": datetime.now(UTC)}})
        await notify(
            proposal.worker_id,
            proposal.client_id,
            "proposal_accepted",
            "order",
            str(order.id),
        )
        return order

    async def create_gig_order(
        self, gig_id: str, user: User, note: str | None
    ) -> WorkOrder:
        gig = await self._get_gig(gig_id)
        if gig.status != "published" or gig.moderation_hidden:
            raise HTTPException(status_code=404, detail="Gig not found")
        if gig.worker_id == str(user.id):
            raise HTTPException(status_code=403, detail="Cannot order your own gig")
        if "client" not in user.roles:
            raise HTTPException(status_code=403, detail="Client role is required")
        order = WorkOrder(
            client_id=str(user.id),
            worker_id=gig.worker_id,
            source_type="gig",
            source_id=gig_id,
            amount_poisha=gig.price_poisha,
            delivery_days=gig.delivery_days,
        )
        await order.insert()
        await notify(
            order.worker_id,
            order.client_id,
            "order_created",
            "order",
            str(order.id),
        )
        if note:
            await self.send_message(str(order.id), user, MessageCreate(body=note))
        return order

    async def my_orders(self, user: User) -> list[WorkOrder]:
        return (
            await WorkOrder.find(
                {"$or": [{"client_id": str(user.id)}, {"worker_id": str(user.id)}]}
            )
            .sort("-created_at")
            .limit(100)
            .to_list()
        )

    async def get_order(self, order_id: str, user: User) -> WorkOrder:
        order = await self._get_order(order_id)
        self._require_participant(order, user)
        return order

    async def submit_delivery(self, order_id: str, user: User, note: str) -> WorkOrder:
        order = await self._get_order(order_id)
        if order.worker_id != str(user.id):
            raise HTTPException(status_code=404, detail="Order not found")
        updated = await self._transition(
            order_id,
            {"status": "in_progress", "worker_id": str(user.id), "payment_status": "funded"},
            {"status": "delivered", "delivery_note": self._clean(note), "updated_at": datetime.now(UTC)},
        )
        if updated is None:
            raise HTTPException(status_code=409, detail="Order must be funded and in progress")
        await notify(
            updated.client_id,
            updated.worker_id,
            "delivery_submitted",
            "order",
            str(updated.id),
        )
        return updated

    async def complete_order(self, order_id: str, user: User) -> WorkOrder:
        order = await self._get_order(order_id)
        if order.client_id != str(user.id):
            raise HTTPException(status_code=404, detail="Order not found")
        updated = await self._transition(
            order_id,
            {"status": "delivered", "client_id": str(user.id), "payment_status": "funded"},
            {"status": "completed", "payment_status": "released", "updated_at": datetime.now(UTC)},
        )
        if updated is None:
            raise HTTPException(status_code=409, detail="Only a funded delivery can be completed")
        await self._record_payment(updated, user, "released", "client-approved-completion")
        await notify(
            updated.worker_id,
            updated.client_id,
            "order_completed",
            "order",
            str(updated.id),
        )
        return updated

    async def cancel_order(self, order_id: str, user: User) -> WorkOrder:
        order = await self._get_order(order_id)
        self._require_participant(order, user)
        updated = await self._transition(
            order_id,
            {
                "status": "pending_payment",
                "payment_status": "pending",
                "$or": [{"client_id": str(user.id)}, {"worker_id": str(user.id)}],
            },
            {"status": "cancelled", "updated_at": datetime.now(UTC)},
        )
        if updated is None:
            raise HTTPException(status_code=409, detail="Only unpaid orders can be cancelled")
        other_party = order.worker_id if str(user.id) == order.client_id else order.client_id
        await notify(other_party, str(user.id), "order_cancelled", "order", str(updated.id))
        return updated

    async def confirm_funding(
        self, order_id: str, admin: User, payload: FundingConfirmation
    ) -> WorkOrder:
        await self._get_order(order_id)
        updated = await self._transition(
            order_id,
            {"status": "pending_payment", "payment_status": "pending"},
            {"status": "in_progress", "payment_status": "funded", "updated_at": datetime.now(UTC)},
        )
        if updated is None:
            raise HTTPException(status_code=409, detail="Order is not awaiting funding")
        await self._record_payment(updated, admin, "funded", payload.reference)
        await AuditEvent(
            event="order_funding_manually_confirmed",
            actor_id=str(admin.id),
            details={"order_id": order_id, "reference": payload.reference},
        ).insert()
        await notify(updated.client_id, str(admin.id), "order_funded", "order", order_id)
        await notify(updated.worker_id, str(admin.id), "order_funded", "order", order_id)
        return updated

    async def open_dispute(
        self, order_id: str, user: User, payload: DisputeCreate
    ) -> OrderDispute:
        order = await self._get_order(order_id)
        self._require_participant(order, user)
        if order.status not in {"in_progress", "delivered"} or order.payment_status != "funded":
            raise HTTPException(status_code=409, detail="Order is not eligible for a dispute")
        dispute = OrderDispute(
            order_id=order_id,
            opened_by=str(user.id),
            reason=self._clean(payload.reason),
        )
        try:
            await dispute.insert()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="A dispute already exists") from exc
        updated = await self._transition(
            order_id,
            {"status": order.status, "payment_status": "funded"},
            {"status": "disputed", "updated_at": datetime.now(UTC)},
        )
        if updated is None:
            await dispute.delete()
            raise HTTPException(status_code=409, detail="Order changed while opening dispute")
        other_party = order.worker_id if str(user.id) == order.client_id else order.client_id
        await notify(
            other_party,
            str(user.id),
            "dispute_opened",
            "dispute",
            str(dispute.id),
        )
        return dispute

    async def list_disputes(self) -> list[OrderDispute]:
        return await OrderDispute.find(OrderDispute.status == "open").sort("created_at").limit(100).to_list()

    async def get_dispute(self, order_id: str, user: User) -> OrderDispute:
        order = await self._get_order(order_id)
        self._require_participant(order, user)
        dispute = await OrderDispute.find_one(OrderDispute.order_id == order_id)
        if dispute is None:
            raise HTTPException(status_code=404, detail="Dispute not found")
        return dispute

    async def resolve_dispute(
        self, dispute_id: str, admin: User, payload: DisputeDecision
    ) -> OrderDispute:
        dispute = await self._get_dispute(dispute_id)
        order = await self._get_order(dispute.order_id)
        if dispute.status != "open" or order.status != "disputed":
            raise HTTPException(status_code=409, detail="Dispute is no longer open")
        target_status = "completed" if payload.resolution == "release" else "cancelled"
        target_payment: Literal["released", "refunded"] = (
            "released" if payload.resolution == "release" else "refunded"
        )
        updated = await self._transition(
            str(order.id),
            {"status": "disputed", "payment_status": "funded"},
            {"status": target_status, "payment_status": target_payment, "updated_at": datetime.now(UTC)},
        )
        if updated is None:
            raise HTTPException(status_code=409, detail="Order is no longer disputed")
        dispute.status = "resolved"
        dispute.resolution = payload.resolution
        dispute.resolution_note = self._clean(payload.note)
        dispute.resolved_by = str(admin.id)
        dispute.resolved_at = datetime.now(UTC)
        await dispute.save()
        await self._record_payment(updated, admin, target_payment, f"dispute:{dispute_id}")
        await AuditEvent(
            event="order_dispute_resolved",
            actor_id=str(admin.id),
            details={"order_id": dispute.order_id, "resolution": payload.resolution},
        ).insert()
        await notify(
            order.client_id,
            str(admin.id),
            "dispute_resolved",
            "dispute",
            str(dispute.id),
        )
        await notify(
            order.worker_id,
            str(admin.id),
            "dispute_resolved",
            "dispute",
            str(dispute.id),
        )
        return dispute

    async def send_message(
        self, order_id: str, user: User, payload: MessageCreate
    ) -> OrderMessage:
        order = await self._get_order(order_id)
        self._require_participant(order, user)
        if order.status in {"cancelled", "completed"}:
            raise HTTPException(status_code=409, detail="Messaging is closed for this order")
        message = OrderMessage(
            order_id=order_id,
            sender_id=str(user.id),
            body=self._clean(payload.body),
        )
        await message.insert()
        other_party = order.worker_id if str(user.id) == order.client_id else order.client_id
        await notify(
            other_party,
            str(user.id),
            "new_message",
            "message",
            str(message.id),
        )
        return message

    async def list_messages(
        self, order_id: str, user: User, before: str | None, limit: int
    ) -> list[OrderMessage]:
        order = await self._get_order(order_id)
        self._require_participant(order, user)
        query: dict[str, object] = {"order_id": order_id}
        if before:
            if not ObjectId.is_valid(before):
                raise HTTPException(status_code=422, detail="Invalid message cursor")
            query["_id"] = {"$lt": ObjectId(before)}
        messages = await OrderMessage.find(query).sort("-_id").limit(limit).to_list()
        return list(reversed(messages))

    async def list_payments(self, order_id: str, user: User) -> list[PaymentLedgerEntry]:
        order = await self._get_order(order_id)
        self._require_participant(order, user)
        return await PaymentLedgerEntry.find(
            PaymentLedgerEntry.order_id == order_id
        ).sort("created_at").to_list()

    @staticmethod
    async def _record_payment(
        order: WorkOrder,
        actor: User,
        action: Literal["funded", "released", "refunded"],
        reference: str,
    ) -> None:
        entry = PaymentLedgerEntry(
            order_id=str(order.id),
            actor_id=str(actor.id),
            action=action,
            amount_poisha=order.amount_poisha,
            reference=reference,
        )
        try:
            await entry.insert()
        except DuplicateKeyError:
            existing = await PaymentLedgerEntry.find_one(
                PaymentLedgerEntry.order_id == entry.order_id,
                PaymentLedgerEntry.action == action,
            )
            if existing is None or existing.reference != reference:
                raise HTTPException(status_code=409, detail="Conflicting payment ledger entry")

    @staticmethod
    def _require_participant(order: WorkOrder, user: User) -> None:
        if str(user.id) not in {order.client_id, order.worker_id}:
            raise HTTPException(status_code=404, detail="Order not found")

    @staticmethod
    async def _transition(
        order_id: str, expected: dict[str, object], changes: dict[str, object]
    ) -> WorkOrder | None:
        if not ObjectId.is_valid(order_id):
            return None
        query = {"_id": ObjectId(order_id), **expected}
        updated = await WorkOrder.find_one(query).update(
            {"$set": changes}, response_type=UpdateResponse.NEW_DOCUMENT
        )
        return updated if isinstance(updated, WorkOrder) else None

    @staticmethod
    async def _get_order(order_id: str) -> WorkOrder:
        if not ObjectId.is_valid(order_id):
            raise HTTPException(status_code=404, detail="Order not found")
        order = await WorkOrder.get(ObjectId(order_id))
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        return order

    @staticmethod
    async def _get_job(job_id: str) -> JobPost:
        if not ObjectId.is_valid(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        job = await JobPost.get(ObjectId(job_id))
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return job

    @staticmethod
    async def _get_gig(gig_id: str) -> Gig:
        if not ObjectId.is_valid(gig_id):
            raise HTTPException(status_code=404, detail="Gig not found")
        gig = await Gig.get(ObjectId(gig_id))
        if gig is None:
            raise HTTPException(status_code=404, detail="Gig not found")
        return gig

    @staticmethod
    async def _get_proposal(proposal_id: str) -> Proposal:
        if not ObjectId.is_valid(proposal_id):
            raise HTTPException(status_code=404, detail="Proposal not found")
        proposal = await Proposal.get(ObjectId(proposal_id))
        if proposal is None:
            raise HTTPException(status_code=404, detail="Proposal not found")
        return proposal

    @staticmethod
    async def _get_dispute(dispute_id: str) -> OrderDispute:
        if not ObjectId.is_valid(dispute_id):
            raise HTTPException(status_code=404, detail="Dispute not found")
        dispute = await OrderDispute.get(ObjectId(dispute_id))
        if dispute is None:
            raise HTTPException(status_code=404, detail="Dispute not found")
        return dispute

    @staticmethod
    def _clean(value: str) -> str:
        cleaned = str(bleach.clean(value, tags=[], attributes={}, strip=True)).strip()
        if not cleaned:
            raise HTTPException(status_code=422, detail="Text cannot be empty after sanitization")
        return cleaned
