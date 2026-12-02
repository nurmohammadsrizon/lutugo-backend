from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_current_user, require_roles
from app.models.marketplace import (
    OrderDispute,
    OrderMessage,
    Proposal,
    WorkOrder,
)
from app.models.user import User
from app.schemas.marketplace import (
    DeliverySubmission,
    DisputeCreate,
    DisputeDecision,
    DisputeResponse,
    FundingConfirmation,
    GigOrderCreate,
    MessageCreate,
    MessageResponse,
    OrderResponse,
    PaymentLedgerResponse,
    ProposalCreate,
    ProposalDecision,
    ProposalResponse,
)
from app.services.orders import OrderService

router = APIRouter(tags=["Orders and Proposals"])
order_service = OrderService()


def _proposal_response(proposal: Proposal) -> ProposalResponse:
    return ProposalResponse(
        id=str(proposal.id),
        job_id=proposal.job_id,
        client_id=proposal.client_id,
        worker_id=proposal.worker_id,
        amount_poisha=proposal.amount_poisha,
        delivery_days=proposal.delivery_days,
        message=proposal.message,
        status=proposal.status,
        created_at=proposal.created_at,
        updated_at=proposal.updated_at,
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


def _message_response(message: OrderMessage) -> MessageResponse:
    return MessageResponse(
        id=str(message.id),
        order_id=message.order_id,
        sender_id=message.sender_id,
        body=message.body,
        created_at=message.created_at,
    )


def _dispute_response(dispute: OrderDispute) -> DisputeResponse:
    return DisputeResponse(
        id=str(dispute.id),
        order_id=dispute.order_id,
        opened_by=dispute.opened_by,
        reason=dispute.reason,
        status=dispute.status,
        resolution=dispute.resolution,
        resolution_note=dispute.resolution_note,
        created_at=dispute.created_at,
        resolved_at=dispute.resolved_at,
    )


@router.post(
    "/jobs/{job_id}/proposals",
    response_model=ProposalResponse,
    status_code=status.HTTP_201_CREATED,
)
async def submit_proposal(
    job_id: str,
    payload: ProposalCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> ProposalResponse:
    proposal = await order_service.submit_proposal(job_id, user, payload)
    return _proposal_response(proposal)


@router.get("/jobs/{job_id}/proposals", response_model=list[ProposalResponse])
async def list_job_proposals(
    job_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[ProposalResponse]:
    proposals = await order_service.proposals_for_job(job_id, user)
    return [_proposal_response(proposal) for proposal in proposals]


@router.get("/proposals/mine", response_model=list[ProposalResponse])
async def list_my_proposals(
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[ProposalResponse]:
    proposals = await order_service.my_proposals(user)
    return [_proposal_response(proposal) for proposal in proposals]


@router.post("/proposals/{proposal_id}/withdraw", response_model=ProposalResponse)
async def withdraw_proposal(
    proposal_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> ProposalResponse:
    proposal = await order_service.withdraw_proposal(proposal_id, user)
    return _proposal_response(proposal)


@router.post("/proposals/{proposal_id}/decision")
async def decide_proposal(
    proposal_id: str,
    payload: ProposalDecision,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, str] | OrderResponse:
    order = await order_service.decide_proposal(
        proposal_id, user, payload.decision == "accept"
    )
    if order is None:
        return {"status": "rejected"}
    return _order_response(order)


@router.post(
    "/gigs/{gig_id}/orders",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_gig_order(
    gig_id: str,
    payload: GigOrderCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> OrderResponse:
    order = await order_service.create_gig_order(gig_id, user, payload.note)
    return _order_response(order)


@router.get("/orders/mine", response_model=list[OrderResponse])
async def list_my_orders(
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[OrderResponse]:
    orders = await order_service.my_orders(user)
    return [_order_response(order) for order in orders]


@router.get("/orders/{order_id}", response_model=OrderResponse)
async def get_order(
    order_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> OrderResponse:
    return _order_response(await order_service.get_order(order_id, user))


@router.post("/orders/{order_id}/delivery", response_model=OrderResponse)
async def submit_delivery(
    order_id: str,
    payload: DeliverySubmission,
    user: User = Depends(get_current_user),  # noqa: B008
) -> OrderResponse:
    order = await order_service.submit_delivery(order_id, user, payload.note)
    return _order_response(order)


@router.post("/orders/{order_id}/complete", response_model=OrderResponse)
async def complete_order(
    order_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> OrderResponse:
    return _order_response(await order_service.complete_order(order_id, user))


@router.post("/orders/{order_id}/cancel", response_model=OrderResponse)
async def cancel_order(
    order_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> OrderResponse:
    return _order_response(await order_service.cancel_order(order_id, user))


@router.post(
    "/orders/{order_id}/messages",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def send_order_message(
    order_id: str,
    payload: MessageCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> MessageResponse:
    return _message_response(await order_service.send_message(order_id, user, payload))


@router.get("/orders/{order_id}/messages", response_model=list[MessageResponse])
async def list_order_messages(
    order_id: str,
    before: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=50, ge=1, le=100),
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[MessageResponse]:
    messages = await order_service.list_messages(order_id, user, before, limit)
    return [_message_response(message) for message in messages]


@router.post(
    "/orders/{order_id}/disputes",
    response_model=DisputeResponse,
    status_code=status.HTTP_201_CREATED,
)
async def open_dispute(
    order_id: str,
    payload: DisputeCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> DisputeResponse:
    return _dispute_response(await order_service.open_dispute(order_id, user, payload))


@router.get("/orders/{order_id}/disputes", response_model=DisputeResponse)
async def get_order_dispute(
    order_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> DisputeResponse:
    return _dispute_response(await order_service.get_dispute(order_id, user))


@router.get("/orders/{order_id}/payments", response_model=list[PaymentLedgerResponse])
async def list_order_payments(
    order_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[PaymentLedgerResponse]:
    entries = await order_service.list_payments(order_id, user)
    return [
        PaymentLedgerResponse(
            id=str(entry.id),
            order_id=entry.order_id,
            actor_id=entry.actor_id,
            action=entry.action,
            amount_poisha=entry.amount_poisha,
            reference=entry.reference,
            created_at=entry.created_at,
        )
        for entry in entries
    ]


@router.post("/admin/orders/{order_id}/fund", response_model=OrderResponse)
async def confirm_order_funding(
    order_id: str,
    payload: FundingConfirmation,
    admin: User = Depends(require_roles("admin", "super_admin")),  # noqa: B008
) -> OrderResponse:
    return _order_response(await order_service.confirm_funding(order_id, admin, payload))


@router.get("/admin/disputes", response_model=list[DisputeResponse])
async def list_open_disputes(
    _admin: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> list[DisputeResponse]:
    disputes = await order_service.list_disputes()
    return [_dispute_response(dispute) for dispute in disputes]


@router.post("/admin/disputes/{dispute_id}/resolve", response_model=DisputeResponse)
async def resolve_dispute(
    dispute_id: str,
    payload: DisputeDecision,
    admin: User = Depends(require_roles("admin", "super_admin")),  # noqa: B008
) -> DisputeResponse:
    return _dispute_response(
        await order_service.resolve_dispute(dispute_id, admin, payload)
    )
