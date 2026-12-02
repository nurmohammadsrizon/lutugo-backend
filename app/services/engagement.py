from datetime import UTC, datetime

import bleach  # type: ignore[import-untyped]
from bson import ObjectId
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError
from pymongo.results import UpdateResult

from app.models.audit import AuditEvent
from app.models.marketplace import (
    ContentReport,
    Gig,
    GigFavorite,
    JobPost,
    Review,
    WorkOrder,
)
from app.models.profile import UserProfile
from app.models.user import User
from app.schemas.engagement import (
    ContentReportCreate,
    ContentReportDecision,
    RatingSummary,
    RestoreReportRequest,
    ReviewCreate,
)
from app.services.notifications import notify


class EngagementService:
    async def create_review(
        self, order_id: str, user: User, payload: ReviewCreate
    ) -> Review:
        order = await self._get_order(order_id)
        if order.status != "completed" or order.payment_status != "released":
            raise HTTPException(status_code=409, detail="Only completed and released orders can be reviewed")
        reviewer_id = str(user.id)
        if reviewer_id == order.client_id:
            reviewee_id = order.worker_id
        elif reviewer_id == order.worker_id:
            reviewee_id = order.client_id
        else:
            raise HTTPException(status_code=404, detail="Order not found")
        review = Review(
            order_id=order_id,
            reviewer_id=reviewer_id,
            reviewee_id=reviewee_id,
            rating=payload.rating,
            comment=self._clean(payload.comment),
        )
        try:
            await review.insert()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="You have already reviewed this order") from exc
        await notify(review.reviewee_id, review.reviewer_id, "review_received", "review", str(review.id))
        return review

    async def list_reviews(self, user_id: str, offset: int, limit: int) -> list[Review]:
        if not ObjectId.is_valid(user_id) or await User.get(ObjectId(user_id)) is None:
            raise HTTPException(status_code=404, detail="User not found")
        return (
            await Review.find(Review.reviewee_id == user_id)
            .sort("-created_at")
            .skip(offset)
            .limit(limit)
            .to_list()
        )

    async def rating_summary(self, user_id: str) -> RatingSummary:
        if not ObjectId.is_valid(user_id) or await User.get(ObjectId(user_id)) is None:
            raise HTTPException(status_code=404, detail="User not found")
        cursor = await Review.get_pymongo_collection().aggregate(
            [
                {"$match": {"reviewee_id": user_id}},
                {"$group": {"_id": None, "review_count": {"$sum": 1}, "average_rating": {"$avg": "$rating"}}},
            ]
        )
        result = await cursor.to_list(length=1)
        if not result:
            return RatingSummary(user_id=user_id, review_count=0, average_rating=None)
        return RatingSummary(
            user_id=user_id,
            review_count=int(result[0]["review_count"]),
            average_rating=round(float(result[0]["average_rating"]), 2),
        )

    async def add_favorite(self, user: User, gig_id: str) -> tuple[GigFavorite, Gig]:
        gig = await self._get_gig(gig_id)
        if gig is None or gig.status != "published" or gig.moderation_hidden:
            raise HTTPException(status_code=404, detail="Gig not found")
        if gig.worker_id == str(user.id):
            raise HTTPException(status_code=400, detail="Cannot save your own gig")
        favorite = GigFavorite(user_id=str(user.id), gig_id=gig_id)
        try:
            await favorite.insert()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="Gig is already saved") from exc
        return favorite, gig

    async def list_favorites(self, user: User) -> list[tuple[GigFavorite, Gig]]:
        favorites = await GigFavorite.find(GigFavorite.user_id == str(user.id)).sort(
            "-created_at"
        ).limit(100).to_list()
        gig_ids = [
            ObjectId(favorite.gig_id)
            for favorite in favorites
            if ObjectId.is_valid(favorite.gig_id)
        ]
        gigs = await Gig.find(
            {"_id": {"$in": gig_ids}, "status": "published", "moderation_hidden": False}
        ).to_list()
        gigs_by_id = {str(gig.id): gig for gig in gigs}
        items: list[tuple[GigFavorite, Gig]] = []
        for favorite in favorites:
            gig = gigs_by_id.get(favorite.gig_id)
            if gig is not None:
                items.append((favorite, gig))
        return items

    async def remove_favorite(self, user: User, gig_id: str) -> None:
        favorite = await GigFavorite.find_one(
            GigFavorite.user_id == str(user.id),
            GigFavorite.gig_id == gig_id,
        )
        if favorite is None:
            raise HTTPException(status_code=404, detail="Saved gig not found")
        await favorite.delete()

    async def create_report(
        self, user: User, payload: ContentReportCreate
    ) -> ContentReport:
        reporter_id = str(user.id)
        target_exists = False
        target_owner: str | None = None
        if payload.target_type == "gig":
            target = await self._get_gig(payload.target_id, allow_missing=True)
            if target:
                target_exists = True
                target_owner = target.worker_id
        elif payload.target_type == "job":
            target = await self._get_job(payload.target_id)
            if target:
                target_exists = True
                target_owner = target.client_id
        else:
            target = await User.get(ObjectId(payload.target_id))
            if target:
                target_exists = True
                target_owner = str(target.id)
        if not target_exists:
            raise HTTPException(status_code=404, detail="Report target not found")
        if target_owner == reporter_id:
            raise HTTPException(status_code=400, detail="Cannot report your own content")
        report = ContentReport(
            reporter_id=reporter_id,
            target_type=payload.target_type,
            target_id=payload.target_id,
            reason=payload.reason,
            details=self._clean(payload.details),
        )
        try:
            await report.insert()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="You have already reported this content") from exc
        return report

    async def list_pending_reports(self) -> list[ContentReport]:
        return (
            await ContentReport.find(ContentReport.status == "pending")
            .sort("created_at")
            .limit(100)
            .to_list()
        )

    async def decide_report(
        self,
        report_id: str,
        reviewer: User,
        payload: ContentReportDecision,
    ) -> ContentReport:
        report = await self._get_report(report_id)
        if report.status != "pending":
            raise HTTPException(status_code=409, detail="Report has already been reviewed")
        clean_note = self._clean(payload.note)
        if payload.action == "hide":
            report.previous_state = await self._hide_target(report)
        report.status = "actioned" if payload.action == "hide" else "dismissed"
        report.reviewed_by = str(reviewer.id)
        report.review_note = clean_note
        report.reviewed_at = datetime.now(UTC)
        await report.save()
        await AuditEvent(
            event="content_report_reviewed",
            actor_id=str(reviewer.id),
            details={
                "report_id": report_id,
                "target_type": report.target_type,
                "target_id": report.target_id,
                "action": payload.action,
            },
        ).insert()
        await notify(
            report.reporter_id,
            str(reviewer.id),
            "report_reviewed",
            "report",
            report_id,
        )
        return report

    async def restore_report(
        self, report_id: str, reviewer: User, payload: RestoreReportRequest
    ) -> ContentReport:
        report = await self._get_report(report_id)
        clean_note = self._clean(payload.note)
        if report.status != "actioned" or report.previous_state is None:
            raise HTTPException(status_code=409, detail="Report has no reversible moderation action")
        other_actioned_report = await ContentReport.find_one(
            {
                "target_type": report.target_type,
                "target_id": report.target_id,
                "status": "actioned",
                "_id": {"$ne": ObjectId(report_id)},
            }
        )
        if other_actioned_report is not None:
            raise HTTPException(
                status_code=409,
                detail="Resolve all other active reports before restoring this content",
            )
        previous = report.previous_state
        if report.target_type == "gig":
            prior_status = previous.get("status")
            if prior_status not in {"draft", "published", "paused", "archived"}:
                raise HTTPException(status_code=409, detail="Invalid previous gig state")
            result = await Gig.find_one({"_id": ObjectId(report.target_id)}).update(
                {"$set": {"status": prior_status, "moderation_hidden": False, "updated_at": datetime.now(UTC)}}
            )
            if not isinstance(result, UpdateResult) or result.matched_count == 0:
                raise HTTPException(status_code=404, detail="Reported gig no longer exists")
        elif report.target_type == "job":
            prior_status = previous.get("status")
            if prior_status not in {"open", "closed", "filled"}:
                raise HTTPException(status_code=409, detail="Invalid previous job state")
            result = await JobPost.find_one({"_id": ObjectId(report.target_id)}).update(
                {"$set": {"status": prior_status, "moderation_hidden": False, "updated_at": datetime.now(UTC)}}
            )
            if not isinstance(result, UpdateResult) or result.matched_count == 0:
                raise HTTPException(status_code=404, detail="Reported job no longer exists")
        else:
            target_user = await User.get(ObjectId(report.target_id))
            if target_user is None:
                raise HTTPException(status_code=404, detail="Reported user no longer exists")
            prior_active = previous.get("is_active")
            if not isinstance(prior_active, bool):
                raise HTTPException(status_code=409, detail="Invalid previous user state")
            target_user.is_active = prior_active
            await target_user.save()
            profile = await UserProfile.find_one(UserProfile.user_id == report.target_id)
            prior_public = previous.get("public_worker")
            if profile and isinstance(prior_public, bool):
                profile.public_worker = prior_public
                await profile.save()

        report.status = "restored"
        report.restored_by = str(reviewer.id)
        report.restore_note = clean_note
        report.restored_at = datetime.now(UTC)
        await report.save()
        await AuditEvent(
            event="content_report_restored",
            actor_id=str(reviewer.id),
            details={
                "report_id": report_id,
                "target_type": report.target_type,
                "target_id": report.target_id,
            },
        ).insert()
        await notify(
            report.reporter_id,
            str(reviewer.id),
            "report_reviewed",
            "report",
            report_id,
        )
        return report

    async def _hide_target(self, report: ContentReport) -> dict[str, str | bool]:
        previous: dict[str, str | bool]
        if report.target_type == "gig":
            gig = await Gig.get(ObjectId(report.target_id))
            if gig is None:
                raise HTTPException(status_code=404, detail="Reported gig no longer exists")
            previous = {"status": gig.status}
            result = await Gig.find_one({"_id": ObjectId(report.target_id)}).update(
                {"$set": {"status": "paused", "moderation_hidden": True, "updated_at": datetime.now(UTC)}}
            )
            if not isinstance(result, UpdateResult) or result.matched_count == 0:
                raise HTTPException(status_code=404, detail="Reported gig no longer exists")
            return previous
        elif report.target_type == "job":
            job = await JobPost.get(ObjectId(report.target_id))
            if job is None:
                raise HTTPException(status_code=404, detail="Reported job no longer exists")
            previous = {"status": job.status}
            result = await JobPost.find_one({"_id": ObjectId(report.target_id)}).update(
                {"$set": {"status": "closed", "moderation_hidden": True, "updated_at": datetime.now(UTC)}}
            )
            if not isinstance(result, UpdateResult) or result.matched_count == 0:
                raise HTTPException(status_code=404, detail="Reported job no longer exists")
            return previous
        else:
            user = await User.get(ObjectId(report.target_id))
            if user is None:
                raise HTTPException(status_code=404, detail="Reported user no longer exists")
            profile = await UserProfile.find_one(UserProfile.user_id == report.target_id)
            previous_state: dict[str, str | bool] = {"is_active": user.is_active}
            if profile:
                previous_state["public_worker"] = profile.public_worker
                profile.public_worker = False
                await profile.save()
            user.is_active = False
            await user.save()
            return previous_state

    @staticmethod
    async def _get_order(order_id: str) -> WorkOrder:
        if not ObjectId.is_valid(order_id):
            raise HTTPException(status_code=404, detail="Order not found")
        order = await WorkOrder.get(ObjectId(order_id))
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        return order

    @staticmethod
    async def _get_gig(gig_id: str, allow_missing: bool = False) -> Gig | None:
        if not ObjectId.is_valid(gig_id):
            if allow_missing:
                return None
            raise HTTPException(status_code=404, detail="Gig not found")
        gig = await Gig.get(ObjectId(gig_id))
        if gig is None and not allow_missing:
            raise HTTPException(status_code=404, detail="Gig not found")
        return gig

    @staticmethod
    async def _get_job(job_id: str) -> JobPost | None:
        if not ObjectId.is_valid(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        return await JobPost.get(ObjectId(job_id))

    @staticmethod
    async def _get_report(report_id: str) -> ContentReport:
        if not ObjectId.is_valid(report_id):
            raise HTTPException(status_code=404, detail="Report not found")
        report = await ContentReport.get(ObjectId(report_id))
        if report is None:
            raise HTTPException(status_code=404, detail="Report not found")
        return report

    @staticmethod
    def _clean(value: str) -> str:
        cleaned = str(bleach.clean(value, tags=[], attributes={}, strip=True)).strip()
        if not cleaned:
            raise HTTPException(status_code=422, detail="Text cannot be empty after sanitization")
        return cleaned
