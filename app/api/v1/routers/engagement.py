from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_current_user, require_roles
from app.models.marketplace import ContentReport, Review
from app.models.user import User
from app.schemas.engagement import (
    ContentReportCreate,
    ContentReportDecision,
    ContentReportResponse,
    FavoriteCreate,
    FavoriteResponse,
    RatingSummary,
    RestoreReportRequest,
    ReviewCreate,
    ReviewResponse,
)
from app.services.engagement import EngagementService

router = APIRouter(tags=["Reviews, Favorites, and Reports"])
engagement_service = EngagementService()


def _review_response(review: Review) -> ReviewResponse:
    return ReviewResponse(
        id=str(review.id),
        order_id=review.order_id,
        reviewer_id=review.reviewer_id,
        reviewee_id=review.reviewee_id,
        rating=review.rating,
        comment=review.comment,
        created_at=review.created_at,
    )


def _report_response(report: ContentReport) -> ContentReportResponse:
    return ContentReportResponse(
        id=str(report.id),
        target_type=report.target_type,
        target_id=report.target_id,
        reason=report.reason,
        details=report.details,
        status=report.status,
        created_at=report.created_at,
    )


@router.post(
    "/orders/{order_id}/reviews",
    response_model=ReviewResponse,
    status_code=status.HTTP_201_CREATED,
)
async def review_order(
    order_id: str,
    payload: ReviewCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> ReviewResponse:
    review = await engagement_service.create_review(order_id, user, payload)
    return _review_response(review)


@router.get("/users/{user_id}/reviews", response_model=list[ReviewResponse])
async def list_user_reviews(
    user_id: str,
    offset: int = Query(default=0, ge=0, le=10_000),
    limit: int = Query(default=20, ge=1, le=50),
) -> list[ReviewResponse]:
    reviews = await engagement_service.list_reviews(user_id, offset, limit)
    return [_review_response(review) for review in reviews]


@router.get("/users/{user_id}/rating", response_model=RatingSummary)
async def get_user_rating(user_id: str) -> RatingSummary:
    return await engagement_service.rating_summary(user_id)


@router.post(
    "/users/me/favorites/gigs",
    response_model=FavoriteResponse,
    status_code=status.HTTP_201_CREATED,
)
async def save_gig(
    payload: FavoriteCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> FavoriteResponse:
    favorite, gig = await engagement_service.add_favorite(user, payload.gig_id)
    return FavoriteResponse(
        gig_id=str(gig.id),
        saved_at=favorite.created_at,
        title=gig.title,
        category_slug=gig.category_slug,
        price_poisha=gig.price_poisha,
    )


@router.get("/users/me/favorites/gigs", response_model=list[FavoriteResponse])
async def list_saved_gigs(
    user: User = Depends(get_current_user),  # noqa: B008
) -> list[FavoriteResponse]:
    favorites = await engagement_service.list_favorites(user)
    return [
        FavoriteResponse(
            gig_id=str(gig.id),
            saved_at=favorite.created_at,
            title=gig.title,
            category_slug=gig.category_slug,
            price_poisha=gig.price_poisha,
        )
        for favorite, gig in favorites
    ]


@router.delete("/users/me/favorites/gigs/{gig_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_saved_gig(
    gig_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
) -> None:
    await engagement_service.remove_favorite(user, gig_id)


@router.post(
    "/reports",
    response_model=ContentReportResponse,
    status_code=status.HTTP_201_CREATED,
)
async def report_content(
    payload: ContentReportCreate,
    user: User = Depends(get_current_user),  # noqa: B008
) -> ContentReportResponse:
    return _report_response(await engagement_service.create_report(user, payload))


@router.get("/admin/reports", response_model=list[ContentReportResponse])
async def list_pending_content_reports(
    _reviewer: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> list[ContentReportResponse]:
    reports = await engagement_service.list_pending_reports()
    return [_report_response(report) for report in reports]


@router.post(
    "/admin/reports/{report_id}/decision",
    response_model=ContentReportResponse,
)
async def decide_content_report(
    report_id: str,
    payload: ContentReportDecision,
    reviewer: User = Depends(require_roles("moderator", "admin", "super_admin")),  # noqa: B008
) -> ContentReportResponse:
    report = await engagement_service.decide_report(report_id, reviewer, payload)
    return _report_response(report)


@router.post(
    "/admin/reports/{report_id}/restore",
    response_model=ContentReportResponse,
)
async def restore_reported_content(
    report_id: str,
    payload: RestoreReportRequest,
    reviewer: User = Depends(require_roles("admin", "super_admin")),  # noqa: B008
) -> ContentReportResponse:
    report = await engagement_service.restore_report(report_id, reviewer, payload)
    return _report_response(report)
