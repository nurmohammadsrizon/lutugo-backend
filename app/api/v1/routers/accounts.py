from fastapi import APIRouter, Depends, Request, status

from app.api.deps import get_current_user
from app.models.user import User
from app.schemas.account import AccountDeletionRequest
from app.services.accounts import AccountService

router = APIRouter(prefix="/users/me", tags=["Account"])
account_service = AccountService()


@router.get("/export")
async def export_account(
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, object]:
    return await account_service.export_account(user)


@router.post("/deletion", status_code=status.HTTP_202_ACCEPTED)
async def request_account_deletion(
    payload: AccountDeletionRequest,
    request: Request,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, str]:
    await account_service.request_deletion(
        user,
        payload,
        request.client.host if request.client else "",
    )
    return {"status": "scheduled", "deletion_window_days": "30"}
