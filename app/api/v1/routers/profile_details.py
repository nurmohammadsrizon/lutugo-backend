from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import bearer_scheme, get_current_user, require_roles
from app.api.v1.routers.files import file_service
from app.models.profile_details import EducationEntry, SkillCatalog, TrainingEntry
from app.models.user import User
from app.schemas.profile_details import (
    EducationCreate,
    EducationResponse,
    EducationUpdate,
    ProfileCompleteness,
    ProfileVerificationQueueItem,
    PublicEducationResponse,
    PublicSkillResponse,
    PublicTrainingResponse,
    SkillCatalogCreate,
    SkillCatalogResponse,
    SkillCatalogUpdate,
    SkillCreate,
    SkillOrder,
    SkillResponse,
    SkillSuggestionDecision,
    SkillSuggestionResponse,
    SkillUpdate,
    TrainingCreate,
    TrainingResponse,
    TrainingUpdate,
    VerificationDecision,
)
from app.services.profile_details import ProfileDetailsService

router = APIRouter(tags=["Profile Details"])
profile_details = ProfileDetailsService()


async def _optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),  # noqa: B008
) -> User | None:
    if credentials is None:
        return None
    return await get_current_user(credentials)


def _catalog_response(item: SkillCatalog) -> SkillCatalogResponse:
    return SkillCatalogResponse(
        id=str(item.id),
        slug=item.slug,
        name_en=item.name_en,
        name_bn=item.name_bn,
        category_slug=item.category_slug,
        synonyms=item.synonyms,
        active=item.active,
    )


def _education_response(item: EducationEntry, include_certificate: bool) -> EducationResponse:
    return EducationResponse(
        id=str(item.id),
        level=item.level,
        institution=item.institution,
        field_of_study=item.field_of_study,
        start_year=item.start_year,
        end_year=item.end_year,
        ongoing=item.ongoing,
        result=item.result,
        description=item.description,
        visibility=item.visibility,
        certificate_file_id=item.certificate_file_id if include_certificate else None,
        verification_status=item.verification_status,
    )


def _training_response(item: TrainingEntry, include_certificate: bool) -> TrainingResponse:
    return TrainingResponse(
        id=str(item.id),
        name=item.name,
        provider=item.provider,
        completion_year=item.completion_year,
        credential_id=item.credential_id,
        credential_url=item.credential_url,
        description=item.description,
        visibility=item.visibility,
        certificate_file_id=item.certificate_file_id if include_certificate else None,
        verification_status=item.verification_status,
    )


def _public_education_response(item: EducationEntry) -> PublicEducationResponse:
    return PublicEducationResponse(
        id=str(item.id),
        level=item.level,
        institution=item.institution,
        field_of_study=item.field_of_study,
        start_year=item.start_year,
        end_year=item.end_year,
        ongoing=item.ongoing,
        result=item.result,
        description=item.description,
        visibility=item.visibility,
        verification_status=item.verification_status,
    )


def _public_training_response(item: TrainingEntry) -> PublicTrainingResponse:
    return PublicTrainingResponse(
        id=str(item.id),
        name=item.name,
        provider=item.provider,
        completion_year=item.completion_year,
        credential_id=item.credential_id,
        credential_url=item.credential_url,
        description=item.description,
        visibility=item.visibility,
        verification_status=item.verification_status,
    )


@router.get("/skills/catalog", response_model=list[SkillCatalogResponse])
async def list_skill_catalog(
    q: str | None = Query(default=None, min_length=1, max_length=100),
    category_slug: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=100),
) -> list[SkillCatalogResponse]:
    items = await profile_details.list_catalog(q, category_slug, limit)
    return [_catalog_response(item) for item in items]


@router.post(
    "/admin/skills",
    response_model=SkillCatalogResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_catalog_skill(
    payload: SkillCatalogCreate,
    actor: User = Depends(require_roles("admin", "super_admin")),  # noqa: B008
) -> SkillCatalogResponse:
    return _catalog_response(await profile_details.create_catalog_skill(actor, payload))


@router.put("/admin/skills/{skill_id}", response_model=SkillCatalogResponse)
async def update_catalog_skill(
    skill_id: str,
    payload: SkillCatalogUpdate,
    actor: User = Depends(require_roles("admin", "super_admin")),  # noqa: B008
) -> SkillCatalogResponse:
    return _catalog_response(
        await profile_details.update_catalog_skill(actor, skill_id, payload)
    )


@router.delete("/admin/skills/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_catalog_skill(
    skill_id: str,
    actor: User = Depends(require_roles("admin", "super_admin")),  # noqa: B008
) -> Response:
    await profile_details.deactivate_catalog_skill(actor, skill_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/admin/skills/suggestions",
    response_model=list[SkillSuggestionResponse],
)
async def pending_skill_suggestions(
    _: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> list[SkillSuggestionResponse]:
    return await profile_details.pending_suggestions()


@router.get(
    "/moderation/profile-verifications",
    response_model=list[ProfileVerificationQueueItem],
)
async def pending_profile_verifications(
    _: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> list[ProfileVerificationQueueItem]:
    return await profile_details.pending_profile_verifications()


@router.post("/admin/skills/suggestions/{suggestion_id}/decision")
async def decide_skill_suggestion(
    suggestion_id: str,
    payload: SkillSuggestionDecision,
    reviewer: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> dict[str, str]:
    await profile_details.decide_skill_suggestion(reviewer, suggestion_id, payload)
    return {"status": payload.decision}


@router.post("/users/me/skills", response_model=SkillResponse, status_code=status.HTTP_201_CREATED)
async def add_my_skill(
    payload: SkillCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> SkillResponse:
    skill = await profile_details.add_skill(user, payload)
    items = await profile_details.list_my_skills(user)
    return next(item for item in items if item.id == str(skill.id))


@router.get("/users/me/skills", response_model=list[SkillResponse])
async def list_my_skills(
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[SkillResponse]:
    return await profile_details.list_my_skills(user)


@router.put("/users/me/skills/order", status_code=status.HTTP_204_NO_CONTENT)
async def reorder_my_skills(
    payload: SkillOrder,
    user: User = Depends(get_current_user),  # noqa: B008
) -> Response:
    await profile_details.reorder_skills(user, payload.skill_ids)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/users/me/skills/{skill_id}", response_model=SkillResponse)
async def update_my_skill(
    skill_id: str,
    payload: SkillUpdate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> SkillResponse:
    await profile_details.update_skill(user, skill_id, payload)
    items = await profile_details.list_my_skills(user)
    return next(item for item in items if item.id == skill_id)


@router.delete("/users/me/skills/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_my_skill(
    skill_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> Response:
    await profile_details.remove_skill(user, skill_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/users/{user_id}/skills", response_model=list[PublicSkillResponse])
async def list_public_skills(
    user_id: str,
    user: User | None = Depends(_optional_user),  # noqa: B008
) -> list[PublicSkillResponse]:
    return await profile_details.list_public_skills(user_id, user)


@router.post("/moderation/skills/{skill_id}/verification")
async def verify_skill(
    skill_id: str,
    payload: VerificationDecision,
    reviewer: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> dict[str, str]:
    await profile_details.review_skill(reviewer, skill_id, payload)
    return {"status": payload.decision}


@router.get("/users/me/education", response_model=dict[str, list[EducationResponse] | list[TrainingResponse]])
async def list_my_education(
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, list[EducationResponse] | list[TrainingResponse]]:
    education, training = await profile_details.list_my_education(user)
    return {
        "education": [_education_response(item, True) for item in education],
        "training": [_training_response(item, True) for item in training],
    }


@router.post("/users/me/education", response_model=EducationResponse, status_code=status.HTTP_201_CREATED)
async def create_education(
    payload: EducationCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> EducationResponse:
    return _education_response(await profile_details.create_education(user, payload), True)


@router.put("/users/me/education/{entry_id}", response_model=EducationResponse)
async def update_education(
    entry_id: str,
    payload: EducationUpdate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> EducationResponse:
    return _education_response(
        await profile_details.update_education(user, entry_id, payload), True
    )


@router.delete("/users/me/education/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_education(
    entry_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> Response:
    await profile_details.remove_education(user, entry_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/users/me/training", response_model=TrainingResponse, status_code=status.HTTP_201_CREATED)
async def create_training(
    payload: TrainingCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> TrainingResponse:
    return _training_response(await profile_details.create_training(user, payload), True)


@router.put("/users/me/training/{entry_id}", response_model=TrainingResponse)
async def update_training(
    entry_id: str,
    payload: TrainingUpdate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> TrainingResponse:
    return _training_response(
        await profile_details.update_training(user, entry_id, payload), True
    )


@router.delete("/users/me/training/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_training(
    entry_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> Response:
    await profile_details.remove_training(user, entry_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/users/{user_id}/education",
    response_model=dict[
        str, list[PublicEducationResponse] | list[PublicTrainingResponse]
    ],
)
async def list_public_education(
    user_id: str,
    user: User | None = Depends(_optional_user),  # noqa: B008
) -> dict[str, list[PublicEducationResponse] | list[PublicTrainingResponse]]:
    education, training = await profile_details.list_public_education(user_id, user)
    return {
        "education": [_public_education_response(item) for item in education],
        "training": [_public_training_response(item) for item in training],
    }


@router.post("/moderation/education/{entry_id}/verification")
async def verify_education(
    entry_id: str,
    payload: VerificationDecision,
    reviewer: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> dict[str, str]:
    entry = await profile_details.review_education(reviewer, entry_id, payload)
    return {"status": entry.verification_status}


@router.post("/moderation/training/{entry_id}/verification")
async def verify_training(
    entry_id: str,
    payload: VerificationDecision,
    reviewer: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> dict[str, str]:
    entry = await profile_details.review_training(reviewer, entry_id, payload)
    return {"status": entry.verification_status}


@router.get("/moderation/profile-certificates/{entry_type}/{entry_id}")
async def download_profile_certificate(
    entry_type: str,
    entry_id: str,
    reviewer: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> FileResponse:
    asset = await profile_details.get_certificate_for_review(reviewer, entry_type, entry_id)
    path = file_service.storage.path_for(asset.object_key)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Profile certificate not found")
    return FileResponse(
        path,
        media_type=asset.content_type,
        filename=asset.filename or "profile-certificate",
        content_disposition_type="attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.get("/users/me/profile/completeness", response_model=ProfileCompleteness)
async def profile_completeness(
    user: User = Depends(get_current_user),  # noqa: B008
) -> ProfileCompleteness:
    return ProfileCompleteness(**await profile_details.profile_completeness(user))
