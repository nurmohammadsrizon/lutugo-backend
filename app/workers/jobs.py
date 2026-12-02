from datetime import UTC, datetime, timedelta

from bson import ObjectId

from app.core.config import get_settings
from app.db.mongo import close_mongo, init_database
from app.models.file import FileAsset
from app.models.profile import UserProfile
from app.models.session import RefreshSession
from app.models.user import User
from app.models.verification import VerificationRequest
from app.services.storage import LocalStorage


async def startup(_ctx: dict[str, object]) -> None:
    await init_database(get_settings())


async def shutdown(_ctx: dict[str, object]) -> None:
    await close_mongo()


async def purge_deleted_user(_ctx: dict[str, object], user_id: str) -> None:
    if not ObjectId.is_valid(user_id):
        return
    user = await User.get(ObjectId(user_id))
    cutoff = datetime.now(UTC) - timedelta(days=30)
    if (
        user is None
        or user.is_active
        or user.deleted_at is None
        or user.deleted_at > cutoff
    ):
        return

    assets = await FileAsset.find(FileAsset.owner_id == user_id).to_list()
    storage = LocalStorage()
    for asset in assets:
        await storage.delete(asset.object_key)

    await VerificationRequest.find(VerificationRequest.user_id == user_id).delete()
    await RefreshSession.find(RefreshSession.user_id == user_id).delete()
    await UserProfile.find(UserProfile.user_id == user_id).delete()
    await FileAsset.find(FileAsset.owner_id == user_id).delete()
    await user.delete()
