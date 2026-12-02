from datetime import UTC, datetime

import bleach  # type: ignore[import-untyped]
from bson import ObjectId
from fastapi import HTTPException

from app.models.category import Category
from app.models.file import FileAsset
from app.models.location import Location
from app.models.marketplace import Gig, JobPost
from app.models.user import User
from app.schemas.marketplace import GigCreate, GigUpdate, JobCreate, JobUpdate


class MarketplaceService:
    async def create_gig(self, user: User, payload: GigCreate) -> Gig:
        await self._validate_category(payload.category_slug, payload.kind)
        values = payload.model_dump()
        values["title"] = self._clean_text(values["title"])
        values["description"] = self._clean_text(values["description"])
        gig = Gig(worker_id=str(user.id), **values)
        await gig.insert()
        return gig

    async def list_gigs(
        self, category_slug: str | None, kind: str | None, offset: int, limit: int
    ) -> list[Gig]:
        query: dict[str, object] = {"status": "published", "moderation_hidden": False}
        if category_slug:
            query["category_slug"] = category_slug
        if kind:
            query["kind"] = kind
        return (
            await Gig.find(query)
            .sort("-created_at")
            .skip(offset)
            .limit(limit)
            .to_list()
        )

    async def get_gig(self, gig_id: str, requester: User | None = None) -> Gig:
        gig = await self._get_document(Gig, gig_id, "Gig not found")
        if (gig.status != "published" or gig.moderation_hidden) and (
            requester is None or str(requester.id) != gig.worker_id
        ):
            raise HTTPException(status_code=404, detail="Gig not found")
        return gig

    async def update_gig(self, gig_id: str, user: User, payload: GigUpdate) -> Gig:
        gig = await self._get_document(Gig, gig_id, "Gig not found")
        if gig.worker_id != str(user.id):
            raise HTTPException(status_code=404, detail="Gig not found")
        values = payload.model_dump(exclude_unset=True)
        if gig.moderation_hidden and values.get("status") == "published":
            raise HTTPException(status_code=409, detail="A moderated gig cannot be republished")
        if "category_slug" in values or "kind" in values:
            await self._validate_category(
                str(values.get("category_slug", gig.category_slug)),
                str(values.get("kind", gig.kind)),
            )
        if "description" in values and isinstance(values["description"], str):
            values["description"] = self._clean_text(values["description"])
        if "title" in values and isinstance(values["title"], str):
            values["title"] = self._clean_text(values["title"])
        for field, value in values.items():
            setattr(gig, field, value)
        gig.updated_at = datetime.now(UTC)
        await gig.save()
        return gig

    async def create_job(self, user: User, payload: JobCreate) -> JobPost:
        await self._validate_category(payload.category_slug, payload.kind)
        if payload.image_file_ids:
            if not all(ObjectId.is_valid(file_id) for file_id in payload.image_file_ids):
                raise HTTPException(status_code=422, detail="Invalid job image")
            assets = await FileAsset.find(
                {
                    "_id": {"$in": [ObjectId(file_id) for file_id in payload.image_file_ids]},
                    "owner_id": str(user.id),
                    "purpose": "job_attachment",
                    "private": True,
                }
            ).to_list()
            if len(assets) != len(payload.image_file_ids):
                raise HTTPException(
                    status_code=422,
                    detail="Each job image must be an image uploaded by you for this job",
                )
        values = payload.model_dump()
        values["title"] = self._clean_text(values["title"])
        values["description"] = self._clean_text(values["description"])
        await self._validate_location(values)
        job = JobPost(client_id=str(user.id), **values)
        await job.insert()
        return job

    async def list_jobs(
        self,
        category_slug: str | None,
        kind: str | None,
        district_code: str | None,
        offset: int,
        limit: int,
    ) -> list[JobPost]:
        query: dict[str, object] = {"status": "open", "moderation_hidden": False}
        if category_slug:
            query["category_slug"] = category_slug
        if kind:
            query["kind"] = kind
        if district_code:
            query["district_code"] = district_code
        return (
            await JobPost.find(query)
            .sort("-created_at")
            .skip(offset)
            .limit(limit)
            .to_list()
        )

    async def list_recommendations(
        self, category_slugs: list[str], limit: int = 6
    ) -> tuple[list[Gig], list[JobPost]]:
        if not category_slugs:
            return [], []
        category_filter = {"$in": category_slugs}
        gigs = await Gig.find(
            {
                "status": "published",
                "moderation_hidden": False,
                "category_slug": category_filter,
            }
        ).sort("-created_at").limit(limit).to_list()
        jobs = await JobPost.find(
            {
                "status": "open",
                "moderation_hidden": False,
                "category_slug": category_filter,
            }
        ).sort("-created_at").limit(limit).to_list()
        return gigs, jobs

    async def get_job(self, job_id: str, requester: User | None = None) -> JobPost:
        job = await self._get_document(JobPost, job_id, "Job not found")
        if job.status != "open" and (
            requester is None or str(requester.id) != job.client_id
        ):
            raise HTTPException(status_code=404, detail="Job not found")
        return job

    async def update_job(self, job_id: str, user: User, payload: JobUpdate) -> JobPost:
        job = await self._get_document(JobPost, job_id, "Job not found")
        if job.client_id != str(user.id):
            raise HTTPException(status_code=404, detail="Job not found")
        values = payload.model_dump(exclude_unset=True)
        if job.moderation_hidden and values.get("status") == "open":
            raise HTTPException(status_code=409, detail="A moderated job cannot be reopened")
        if job.status == "filled" and values.get("status") is not None:
            raise HTTPException(status_code=409, detail="A filled job cannot be reopened")
        if "category_slug" in values or "kind" in values:
            await self._validate_category(
                str(values.get("category_slug", job.category_slug)),
                str(values.get("kind", job.kind)),
            )
        minimum = values.get("budget_min_poisha", job.budget_min_poisha)
        maximum = values.get("budget_max_poisha", job.budget_max_poisha)
        if not isinstance(minimum, int) or not isinstance(maximum, int):
            raise HTTPException(status_code=422, detail="Both job budgets are required")
        if minimum > maximum:
            raise HTTPException(status_code=422, detail="Minimum budget cannot exceed maximum budget")
        await self._validate_location(
            {
                "division_code": values.get("division_code", job.division_code),
                "district_code": values.get("district_code", job.district_code),
                "upazila_code": values.get("upazila_code", job.upazila_code),
            }
        )
        if "description" in values and isinstance(values["description"], str):
            values["description"] = self._clean_text(values["description"])
        if "title" in values and isinstance(values["title"], str):
            values["title"] = self._clean_text(values["title"])
        for field, value in values.items():
            setattr(job, field, value)
        job.updated_at = datetime.now(UTC)
        await job.save()
        return job

    @staticmethod
    async def _validate_category(category_slug: str, kind: str) -> None:
        category = await Category.find_one(
            Category.slug == category_slug,
            Category.active == True,
        )
        if category is None or category.kind != kind:
            raise HTTPException(status_code=422, detail="Active category with matching kind required")

    @staticmethod
    async def _validate_location(values: dict[str, object]) -> None:
        division = values.get("division_code")
        district = values.get("district_code")
        upazila = values.get("upazila_code")
        if district and not division:
            raise HTTPException(status_code=422, detail="Division is required with district")
        if upazila and not district:
            raise HTTPException(status_code=422, detail="District is required with upazila")
        if division and not await Location.find_one(
            Location.code == division, Location.level == "division"
        ):
            raise HTTPException(status_code=422, detail="Unknown division")
        if district and not await Location.find_one(
            Location.code == district,
            Location.level == "district",
            Location.parent_code == division,
        ):
            raise HTTPException(status_code=422, detail="District does not belong to division")
        if upazila and not await Location.find_one(
            Location.code == upazila,
            Location.level == "upazila",
            Location.parent_code == district,
        ):
            raise HTTPException(status_code=422, detail="Upazila does not belong to district")

    @staticmethod
    async def _get_document(model: type[Gig] | type[JobPost], document_id: str, error: str) -> Gig | JobPost:
        if not ObjectId.is_valid(document_id):
            raise HTTPException(status_code=404, detail=error)
        document = await model.get(ObjectId(document_id))
        if document is None:
            raise HTTPException(status_code=404, detail=error)
        return document

    @staticmethod
    def _clean_text(value: str) -> str:
        cleaned = str(bleach.clean(value, tags=[], attributes={}, strip=True)).strip()
        if not cleaned:
            raise HTTPException(status_code=422, detail="Text cannot be empty after sanitization")
        return cleaned
