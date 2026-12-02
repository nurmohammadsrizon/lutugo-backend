from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import get_current_user, get_optional_current_user
from app.models.marketplace import Gig, JobPost
from app.models.profile import UserProfile
from app.models.user import User
from app.schemas.marketplace import (
    GigCreate,
    GigResponse,
    GigUpdate,
    JobCreate,
    JobPosterSummary,
    JobResponse,
    JobUpdate,
    PersonalizedRecommendations,
)
from app.services.marketplace import MarketplaceService

router = APIRouter(tags=["Marketplace"])
marketplace_service = MarketplaceService()


def _gig_response(gig: Gig) -> GigResponse:
    return GigResponse(
        id=str(gig.id),
        worker_id=gig.worker_id,
        title=gig.title,
        description=gig.description,
        category_slug=gig.category_slug,
        kind=gig.kind,
        price_poisha=gig.price_poisha,
        delivery_days=gig.delivery_days,
        status=gig.status,
        created_at=gig.created_at,
        updated_at=gig.updated_at,
    )


def _job_poster_summary(user: User | None, profile: UserProfile | None) -> JobPosterSummary:
    if user is None or not user.is_active or "client" not in user.roles:
        return JobPosterSummary(
            name_en="LutuGo client",
            name_bn="",
            photo_available=False,
            verification_level="unverified",
            has_public_worker_profile=False,
        )
    verification_level = (
        "email_verified"
        if user.email_verified
        and user.verification_level in {"unverified", "phone_verified"}
        else user.verification_level
    )
    return JobPosterSummary(
        name_en=profile.name_en if profile and profile.name_en else "LutuGo client",
        name_bn=profile.name_bn if profile else "",
        photo_available=bool(profile and profile.photo_key),
        verification_level=verification_level,
        has_public_worker_profile=bool(
            profile and profile.public_worker and "worker" in user.roles
        ),
    )


def _job_response(job: JobPost, poster: JobPosterSummary) -> JobResponse:
    return JobResponse(
        id=str(job.id),
        client_id=job.client_id,
        poster=poster,
        title=job.title,
        description=job.description,
        category_slug=job.category_slug,
        kind=job.kind,
        budget_min_poisha=job.budget_min_poisha,
        budget_max_poisha=job.budget_max_poisha,
        tags=job.tags,
        image_file_ids=job.image_file_ids,
        division_code=job.division_code,
        district_code=job.district_code,
        upazila_code=job.upazila_code,
        status=job.status,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


async def _job_responses(jobs: list[JobPost]) -> list[JobResponse]:
    if not jobs:
        return []
    client_ids = {job.client_id for job in jobs}
    object_ids = [
        ObjectId(client_id)
        for client_id in client_ids
        if ObjectId.is_valid(client_id)
    ]
    users = await User.find({"_id": {"$in": object_ids}}).to_list() if object_ids else []
    profiles = await UserProfile.find({"user_id": {"$in": list(client_ids)}}).to_list()
    users_by_id = {str(user.id): user for user in users}
    profiles_by_user_id = {profile.user_id: profile for profile in profiles}
    return [
        _job_response(
            job,
            _job_poster_summary(
                users_by_id.get(job.client_id),
                profiles_by_user_id.get(job.client_id),
            ),
        )
        for job in jobs
    ]


@router.post("/gigs", response_model=GigResponse, status_code=status.HTTP_201_CREATED)
async def create_gig(
    payload: GigCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> GigResponse:
    if "worker" not in user.roles:
        raise HTTPException(status_code=403, detail="Worker role is required")
    return _gig_response(await marketplace_service.create_gig(user, payload))


@router.get("/gigs", response_model=list[GigResponse])
async def list_gigs(
    category_slug: str | None = Query(default=None, min_length=2, max_length=80),
    kind: str | None = Query(default=None, pattern=r"^(digital|physical)$"),
    offset: int = Query(default=0, ge=0, le=10_000),
    limit: int = Query(default=20, ge=1, le=50),
) -> list[GigResponse]:
    gigs = await marketplace_service.list_gigs(category_slug, kind, offset, limit)
    return [_gig_response(gig) for gig in gigs]


@router.get("/gigs/mine", response_model=list[GigResponse])
async def list_my_gigs(
    user: User = Depends(get_current_user),  # noqa: B008
    offset: int = Query(default=0, ge=0, le=10_000),
    limit: int = Query(default=20, ge=1, le=50),
) -> list[GigResponse]:
    gigs = await Gig.find(Gig.worker_id == str(user.id)).sort("-created_at").skip(offset).limit(limit).to_list()
    return [_gig_response(gig) for gig in gigs]


@router.get("/gigs/{gig_id}", response_model=GigResponse)
async def get_gig(gig_id: str, user: User | None = Depends(get_current_user)) -> GigResponse:  # noqa: B008
    gig = await marketplace_service.get_gig(gig_id, user)
    return _gig_response(gig)


@router.patch("/gigs/{gig_id}", response_model=GigResponse)
async def update_gig(
    gig_id: str,
    payload: GigUpdate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> GigResponse:
    gig = await marketplace_service.update_gig(gig_id, user, payload)
    return _gig_response(gig)


@router.post("/jobs", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
async def create_job(
    payload: JobCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> JobResponse:
    if "client" not in user.roles:
        raise HTTPException(status_code=403, detail="Client role is required")
    job = await marketplace_service.create_job(user, payload)
    profile = await UserProfile.find_one(UserProfile.user_id == str(user.id))
    return _job_response(job, _job_poster_summary(user, profile))


@router.get("/jobs", response_model=list[JobResponse])
async def list_jobs(
    category_slug: str | None = Query(default=None, min_length=2, max_length=80),
    kind: str | None = Query(default=None, pattern=r"^(digital|physical)$"),
    district_code: str | None = Query(default=None, max_length=12),
    offset: int = Query(default=0, ge=0, le=10_000),
    limit: int = Query(default=20, ge=1, le=50),
) -> list[JobResponse]:
    jobs = await marketplace_service.list_jobs(category_slug, kind, district_code, offset, limit)
    return await _job_responses(jobs)


@router.get("/recommendations", response_model=PersonalizedRecommendations)
async def list_recommendations(
    user: User = Depends(get_current_user),  # noqa: B008
) -> PersonalizedRecommendations:
    gigs, jobs = await marketplace_service.list_recommendations(user.interests)
    return PersonalizedRecommendations(
        gigs=[_gig_response(gig) for gig in gigs],
        jobs=await _job_responses(jobs),
    )


@router.get("/jobs/mine", response_model=list[JobResponse])
async def list_my_jobs(
    user: User = Depends(get_current_user),  # noqa: B008
    offset: int = Query(default=0, ge=0, le=10_000),
    limit: int = Query(default=20, ge=1, le=50),
) -> list[JobResponse]:
    jobs = await JobPost.find(JobPost.client_id == str(user.id)).sort("-created_at").skip(offset).limit(limit).to_list()
    return await _job_responses(jobs)


@router.get("/jobs/{job_id}", response_model=JobResponse)
async def get_job(
    job_id: str,
    user: User | None = Depends(get_optional_current_user),  # noqa: B008
) -> JobResponse:
    job = await marketplace_service.get_job(job_id, user)
    return (await _job_responses([job]))[0]


@router.patch("/jobs/{job_id}", response_model=JobResponse)
async def update_job(
    job_id: str,
    payload: JobUpdate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> JobResponse:
    job = await marketplace_service.update_job(job_id, user, payload)
    return (await _job_responses([job]))[0]
