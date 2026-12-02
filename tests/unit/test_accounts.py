from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.schemas.account import AccountDeletionRequest
from app.services import accounts
from app.services.accounts import AccountService


@pytest.mark.asyncio
async def test_account_deletion_requires_current_password(monkeypatch: pytest.MonkeyPatch) -> None:
    user = SimpleNamespace(
        id="user-id",
        password_hash="stored-hash",
        deleted_at=None,
        is_active=True,
        token_version=0,
    )
    scheduled = False

    async def verify_password(*_args: object) -> bool:
        return False

    async def unexpected_queue(*_args: object, **_kwargs: object) -> None:
        nonlocal scheduled
        scheduled = True

    monkeypatch.setattr(accounts, "run_in_threadpool", verify_password)
    monkeypatch.setattr(accounts, "create_pool", unexpected_queue)

    with pytest.raises(HTTPException) as exc_info:
        await AccountService().request_deletion(
            user,  # type: ignore[arg-type]
            AccountDeletionRequest(current_password="incorrect"),
            "127.0.0.1",
        )

    assert exc_info.value.status_code == 401
    assert scheduled is False
    assert user.is_active is True
