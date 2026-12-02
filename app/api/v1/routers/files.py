from typing import Annotated

from bson import ObjectId
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from app.api.deps import get_current_user, require_roles
from app.core.config import get_settings
from app.models.audit import AuditEvent
from app.models.file import FileAsset
from app.models.marketplace import JobPost
from app.models.profile import UserProfile
from app.models.profile_details import EducationEntry, TrainingEntry, UserSkill
from app.models.user import User
from app.services.storage import (
    ClamAVScanner,
    DevelopmentScanner,
    FileUploadService,
    LocalStorage,
    UploadPurpose,
)

settings = get_settings()
scanner = (
    DevelopmentScanner()
    if settings.environment != "production"
    else ClamAVScanner(
        settings.clamav_host,
        settings.clamav_port,
        settings.clamav_timeout_seconds,
    )
)
file_service = FileUploadService(LocalStorage(), scanner)
router = APIRouter(prefix="/files", tags=["Files"])


@router.post("", status_code=status.HTTP_201_CREATED)
async def upload_file(
    purpose: Annotated[UploadPurpose, Form()],
    file: Annotated[UploadFile, File()],
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, str]:
    asset = await file_service.upload(user, purpose, file)
    return {
        "file_id": str(asset.id),
        "purpose": asset.purpose,
        "content_type": asset.content_type,
        "filename": asset.filename or "upload",
        "created_at": asset.created_at.isoformat(),
    }


@router.get("/mine/documents")
async def list_my_documents(
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[dict[str, str | None]]:
    assets = await FileAsset.find(
        FileAsset.owner_id == str(user.id),
        FileAsset.purpose == "profile_document",
    ).sort("-created_at").limit(100).to_list()
    return [
        {
            "id": str(asset.id),
            "filename": asset.filename or "Document",
            "content_type": asset.content_type,
            "created_at": asset.created_at.isoformat(),
        }
        for asset in assets
    ]


@router.get("/profile-photo/{user_id}")
async def public_profile_photo(user_id: str) -> FileResponse:
    if not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=404, detail="File not found")
    user = await User.get(ObjectId(user_id))
    profile = await UserProfile.find_one(UserProfile.user_id == user_id)
    if (
        user is None
        or not user.is_active
        or profile is None
        or not profile.public_worker
        or "worker" not in user.roles
        or not profile.photo_key
        or not ObjectId.is_valid(profile.photo_key)
    ):
        raise HTTPException(status_code=404, detail="File not found")
    asset = await FileAsset.get(ObjectId(profile.photo_key))
    if (
        asset is None
        or asset.owner_id != user_id
        or asset.purpose != "profile_photo"
    ):
        raise HTTPException(status_code=404, detail="File not found")
    path = file_service.storage.path_for(asset.object_key)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path,
        media_type=asset.content_type,
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


@router.get("/job-image/{job_id}/{file_id}")
async def public_job_image(job_id: str, file_id: str) -> FileResponse:
    if not ObjectId.is_valid(job_id) or not ObjectId.is_valid(file_id):
        raise HTTPException(status_code=404, detail="File not found")
    job = await JobPost.get(ObjectId(job_id))
    if (
        job is None
        or job.status != "open"
        or job.moderation_hidden
        or file_id not in job.image_file_ids
    ):
        raise HTTPException(status_code=404, detail="File not found")
    asset = await FileAsset.get(ObjectId(file_id))
    if (
        asset is None
        or asset.owner_id != job.client_id
        or asset.purpose != "job_attachment"
        or not asset.private
    ):
        raise HTTPException(status_code=404, detail="File not found")
    path = file_service.storage.path_for(asset.object_key)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path,
        media_type=asset.content_type,
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


@router.get("/job-poster-photo/{job_id}")
async def public_job_poster_photo(job_id: str) -> FileResponse:
    if not ObjectId.is_valid(job_id):
        raise HTTPException(status_code=404, detail="File not found")
    job = await JobPost.get(ObjectId(job_id))
    if job is None or job.status != "open" or job.moderation_hidden:
        raise HTTPException(status_code=404, detail="File not found")
    user = await User.get(ObjectId(job.client_id)) if ObjectId.is_valid(job.client_id) else None
    profile = await UserProfile.find_one(UserProfile.user_id == job.client_id)
    if (
        user is None
        or not user.is_active
        or "client" not in user.roles
        or profile is None
        or not profile.photo_key
        or not ObjectId.is_valid(profile.photo_key)
    ):
        raise HTTPException(status_code=404, detail="File not found")
    asset = await FileAsset.get(ObjectId(profile.photo_key))
    if asset is None or asset.owner_id != job.client_id or asset.purpose != "profile_photo":
        raise HTTPException(status_code=404, detail="File not found")
    path = file_service.storage.path_for(asset.object_key)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path,
        media_type=asset.content_type,
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


@router.get("/profile-skill-sample/{user_id}/{skill_id}/{file_id}")
async def public_profile_skill_sample(
    user_id: str,
    skill_id: str,
    file_id: str,
) -> FileResponse:
    if not all(ObjectId.is_valid(value) for value in (user_id, skill_id, file_id)):
        raise HTTPException(status_code=404, detail="File not found")
    user = await User.get(ObjectId(user_id))
    profile = await UserProfile.find_one(UserProfile.user_id == user_id)
    skill = await UserSkill.get(ObjectId(skill_id))
    if (
        user is None
        or not user.is_active
        or profile is None
        or not profile.public_worker
        or "worker" not in user.roles
        or skill is None
        or skill.user_id != user_id
        or skill.status != "approved"
        or file_id not in skill.sample_file_ids
    ):
        raise HTTPException(status_code=404, detail="File not found")
    asset = await FileAsset.get(ObjectId(file_id))
    if (
        asset is None
        or asset.owner_id != user_id
        or asset.purpose != "skill_sample"
        or not asset.private
    ):
        raise HTTPException(status_code=404, detail="File not found")
    path = file_service.storage.path_for(asset.object_key)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path,
        media_type=asset.content_type,
        filename=asset.filename or "skill-sample",
        content_disposition_type="inline" if asset.content_type.startswith("image/") else "attachment",
        headers={
            "Cache-Control": "public, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{file_id}/url")
async def get_file_url(
    file_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, str]:
    if len(file_id) != 24:
        raise HTTPException(status_code=404, detail="File not found")
    url = await file_service.download_url(user, file_id)
    return {"url": url}


@router.get("/{file_id}/content")
async def get_private_file(
    file_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> FileResponse:
    if not ObjectId.is_valid(file_id):
        raise HTTPException(status_code=404, detail="File not found")
    asset = await FileAsset.get(ObjectId(file_id))
    if asset is None or asset.owner_id != str(user.id):
        raise HTTPException(status_code=404, detail="File not found")
    path = file_service.storage.path_for(asset.object_key)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path,
        media_type=asset.content_type,
        filename=asset.filename or "download",
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/admin/{file_id}/content")
async def get_admin_verification_file(
    file_id: str,
    reviewer: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> FileResponse:
    if not ObjectId.is_valid(file_id):
        raise HTTPException(status_code=404, detail="File not found")
    asset = await FileAsset.get(ObjectId(file_id))
    if asset is None or asset.purpose != "nid_document" or not asset.private:
        raise HTTPException(status_code=404, detail="File not found")
    path = file_service.storage.path_for(asset.object_key)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    await AuditEvent(
        event="nid_document_downloaded",
        actor_id=str(reviewer.id),
        details={"file_id": file_id, "owner_id": asset.owner_id},
    ).insert()
    return FileResponse(
        path,
        media_type=asset.content_type,
        filename=asset.filename or "verification-document",
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_file(
    file_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> None:
    if not ObjectId.is_valid(file_id):
        raise HTTPException(status_code=404, detail="File not found")
    asset = await FileAsset.get(ObjectId(file_id))
    if asset is None or asset.owner_id != str(user.id):
        raise HTTPException(status_code=404, detail="File not found")
    if asset.purpose not in {
        "profile_photo",
        "profile_document",
        "skill_sample",
        "job_attachment",
    }:
        raise HTTPException(status_code=404, detail="File not found")
    if asset.purpose == "profile_document":
        linked_skill = await UserSkill.find_one(
            UserSkill.user_id == str(user.id),
            UserSkill.certificate_file_id == file_id,
        )
        linked_education = await EducationEntry.find_one(
            EducationEntry.user_id == str(user.id),
            EducationEntry.certificate_file_id == file_id,
        )
        linked_training = await TrainingEntry.find_one(
            TrainingEntry.user_id == str(user.id),
            TrainingEntry.certificate_file_id == file_id,
        )
        if linked_skill or linked_education or linked_training:
            raise HTTPException(status_code=409, detail="Remove this certificate from its profile entry first")
    if asset.purpose == "skill_sample" and await UserSkill.find_one(
        {"user_id": str(user.id), "sample_file_ids": file_id}
    ):
        raise HTTPException(status_code=409, detail="Remove this sample from its skill first")
    if asset.purpose == "job_attachment" and await JobPost.find_one(
        {"client_id": str(user.id), "image_file_ids": file_id}
    ):
        raise HTTPException(status_code=409, detail="Remove this image from its job first")
    if asset.purpose == "profile_photo":
        profile = await UserProfile.find_one(UserProfile.user_id == str(user.id))
        if profile and profile.photo_key == file_id:
            profile.photo_key = None
            await profile.save()
    await file_service.storage.delete(asset.object_key)
    await asset.delete()
