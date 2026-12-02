from typing import Any

from beanie import init_beanie
from pymongo import AsyncMongoClient

from app.core.config import Settings
from app.models.audit import AuditEvent
from app.models.category import Category
from app.models.file import FileAsset
from app.models.location import Location
from app.models.marketplace import (
    ContentReport,
    Gig,
    GigFavorite,
    JobPost,
    Notification,
    OrderDispute,
    OrderMessage,
    PaymentLedgerEntry,
    Proposal,
    Review,
    WorkOrder,
)
from app.models.messaging import ChatBlock, ChatMessage, Conversation, JobInvitation
from app.models.profile import UserProfile
from app.models.profile_details import (
    EducationEntry,
    SkillCatalog,
    SkillSuggestion,
    TrainingEntry,
    UserSkill,
)
from app.models.session import RefreshSession
from app.models.user import User
from app.models.verification import VerificationRequest

mongo_client: AsyncMongoClient[dict[str, Any]] | None = None


async def connect_mongo(settings: Settings) -> AsyncMongoClient[dict[str, Any]]:
    global mongo_client
    mongo_client = AsyncMongoClient[dict[str, Any]](
        settings.mongodb_uri,
        serverSelectionTimeoutMS=5000,
        maxPoolSize=100,
        retryWrites=True,
        tls=settings.mongodb_tls,
    )
    await mongo_client.admin.command("ping")
    return mongo_client


async def close_mongo() -> None:
    global mongo_client
    if mongo_client is not None:
        await mongo_client.close()
        mongo_client = None


async def init_database(settings: Settings) -> None:
    client = await connect_mongo(settings)
    await init_beanie(
        database=client[settings.mongodb_db_name],
        document_models=[
            User,
            RefreshSession,
            AuditEvent,
            UserProfile,
            SkillCatalog,
            SkillSuggestion,
            UserSkill,
            EducationEntry,
            TrainingEntry,
            Location,
            Category,
            FileAsset,
            VerificationRequest,
            Gig,
            JobPost,
            Proposal,
            WorkOrder,
            OrderMessage,
            PaymentLedgerEntry,
            OrderDispute,
            Review,
            GigFavorite,
            ContentReport,
            Notification,
            Conversation,
            ChatMessage,
            ChatBlock,
            JobInvitation,
        ],
    )
