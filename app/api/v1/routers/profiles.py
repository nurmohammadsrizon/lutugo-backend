from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import get_current_user
from app.models.category import Category
from app.models.profile import UserProfile
from app.models.user import User
from app.schemas.profile import (
    InterestsUpdate,
    NIDSubmission,
    ProfileResponse,
    ProfileSearchResult,
    ProfileUpdate,
    RoleActivation,
)
from app.services.profiles import ProfileService

router = APIRouter(tags=["Profiles"])
profile_service = ProfileService()


def _response(profile: UserProfile, user: User) -> ProfileResponse:
    return ProfileResponse(
        user_id=str(user.id),
        public_worker=profile.public_worker,
        name_bn=profile.name_bn,
        name_en=profile.name_en,
        bio_bn=profile.bio_bn,
        bio_en=profile.bio_en,
        photo_key=profile.photo_key,
        languages=profile.languages,
        division_code=profile.division_code,
        district_code=profile.district_code,
        upazila_code=profile.upazila_code,
        skills=profile.skills,
        experience_years=profile.experience_years,
        hourly_rate_poisha=profile.hourly_rate_poisha,
        daily_rate_poisha=profile.daily_rate_poisha,
        availability=profile.availability,
        portfolio=profile.portfolio,
        verification_level=(
            "email_verified"
            if user.email_verified
            and user.verification_level in {"unverified", "phone_verified"}
            else user.verification_level
        ),
    )


@router.get("/users/me/interests")
async def get_own_interests(
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, list[str]]:
    return {"interests": user.interests}


@router.put("/users/me/interests")
async def update_own_interests(
    payload: InterestsUpdate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, list[str]]:
    categories = await Category.find(
        {"slug": {"$in": payload.interests}, "active": True}
    ).to_list()
    if {category.slug for category in categories} != set(payload.interests):
        raise HTTPException(status_code=422, detail="Choose active categories only")
    user.interests = payload.interests
    await user.save()
    return {"interests": user.interests}


@router.put("/users/me/profile", response_model=ProfileResponse)
async def update_own_profile(
    payload: ProfileUpdate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> ProfileResponse:
    profile = await profile_service.update_profile(user, payload)
    return _response(profile, user)


@router.get("/users/me/profile", response_model=ProfileResponse)
async def get_own_profile(user: User = Depends(get_current_user)) -> ProfileResponse:  # noqa: B008
    profile = await profile_service.get_or_create_own_profile(user)
    return _response(profile, user)


@router.get("/users/{user_id}/profile", response_model=ProfileResponse)
async def get_public_profile(user_id: str) -> ProfileResponse:
    profile, user = await profile_service.get_profile(user_id)
    return _response(profile, user)


@router.get("/workers", response_model=ProfileSearchResult)
async def search_workers(
    q: str | None = Query(default=None, min_length=1, max_length=80),
    skill: str | None = Query(default=None, min_length=1, max_length=80),
    cursor: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=20, ge=1, le=50),
) -> ProfileSearchResult:
    profiles, next_cursor = await profile_service.search_workers(q or skill, cursor, limit)
    users = await User.find(
        {"_id": {"$in": [ObjectId(profile.user_id) for profile in profiles]}}
    ).to_list()
    users_by_id = {str(user.id): user for user in users}
    items = [
        _response(profile, users_by_id[profile.user_id])
        for profile in profiles
        if profile.user_id in users_by_id
        and users_by_id[profile.user_id].is_active
        and "worker" in users_by_id[profile.user_id].roles
    ]
    return ProfileSearchResult(items=items, next_cursor=next_cursor)


@router.post("/users/me/roles", status_code=status.HTTP_200_OK)
async def activate_role(
    payload: RoleActivation,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, object]:
    updated = await profile_service.activate_role(user, payload.role)
    return {"roles": updated.roles}


@router.post("/users/me/verification/nid", status_code=status.HTTP_202_ACCEPTED)
async def submit_nid(
    payload: NIDSubmission,
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict[str, str]:
    request = await profile_service.submit_nid(user, payload)
    return {"status": request.status, "request_id": str(request.id)}
