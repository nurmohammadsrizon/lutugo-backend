from datetime import UTC, datetime, timedelta

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import HTTPException
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.password import verify_password
from app.models.audit import AuditEvent
from app.models.profile import UserProfile
from app.models.user import User
from app.schemas.account import AccountDeletionRequest


class AccountService:
    async def export_account(self, user: User) -> dict[str, object]:
        profile = await UserProfile.find_one(UserProfile.user_id == str(user.id))
        return {
            "user": {
                "id": str(user.id),
                "phone": user.phone,
                "email": user.email,
                "roles": user.roles,
                "phone_verified": user.phone_verified,
                "email_verified": user.email_verified,
                "verification_level": user.verification_level,
                "created_at": user.created_at.isoformat(),
            },
            "profile": profile.model_dump(mode="json", exclude={"id"}) if profile else None,
            "exported_at": datetime.now(UTC).isoformat(),
        }

    async def request_deletion(
        self, user: User, payload: AccountDeletionRequest, ip_address: str
    ) -> None:
        if not await run_in_threadpool(verify_password, payload.current_password, user.password_hash):
            raise HTTPException(status_code=401, detail="Invalid current password")
        if user.deleted_at is not None:
            raise HTTPException(status_code=409, detail="Account deletion is already scheduled")

        pool = None
        try:
            pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
            await pool.enqueue_job(
                "purge_deleted_user",
                str(user.id),
                _defer_by=timedelta(days=30),
                _job_id=f"purge-deleted-user-{user.id}",
            )
        except RedisError as exc:
            raise HTTPException(
                status_code=503, detail="Account deletion service is unavailable"
            ) from exc
        finally:
            if pool is not None:
                await pool.aclose()

        user.is_active = False
        user.deleted_at = datetime.now(UTC)
        user.token_version += 1
        await user.save()
        await AuditEvent(
            event="account_deletion_requested",
            actor_id=str(user.id),
            ip_address=ip_address,
            details={"scheduled_for": (user.deleted_at + timedelta(days=30)).isoformat()},
        ).insert()
