from fastapi import APIRouter, Depends, Request, status

from app.api.deps import require_roles
from app.models.user import User
from app.models.verification import VerificationRequest
from app.schemas.profile import VerificationDecision
from app.services.profiles import ProfileService

router = APIRouter(
    prefix="/admin/verifications",
    tags=["Verification Moderation"],
    dependencies=[Depends(require_roles("moderator", "admin", "super_admin"))],
)
profile_service = ProfileService()


@router.get("")
async def pending_verifications() -> list[dict[str, str]]:
    requests = await VerificationRequest.find(
        VerificationRequest.status == "pending"
    ).sort("created_at").limit(100).to_list()
    return [
        {
            "request_id": str(item.id),
            "user_id": item.user_id,
            "status": item.status,
            "created_at": item.created_at.isoformat(),
        }
        for item in requests
    ]


@router.get("/{request_id}")
async def get_verification_details(
    request_id: str,
    request: Request,
    reviewer: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> dict[str, str]:
    return await profile_service.get_nid_review_data(
        request_id,
        reviewer,
        request.client.host if request.client else "",
    )


@router.post("/{request_id}/decision", status_code=status.HTTP_200_OK)
async def decide_verification(
    request_id: str,
    payload: VerificationDecision,
    reviewer: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> dict[str, str]:
    await profile_service.review_nid(request_id, reviewer, payload)
    return {"status": payload.decision}
