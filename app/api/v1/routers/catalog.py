from fastapi import APIRouter, Depends, Query, status

from app.api.deps import require_roles
from app.models.location import Location
from app.schemas.profile import CategoryCreate, LocationResponse
from app.services.categories import CategoryService

router = APIRouter(tags=["Categories and Locations"])
category_service = CategoryService()


@router.get("/categories")
async def list_categories() -> list[dict[str, object]]:
    return await category_service.list_active()


@router.post(
    "/admin/categories",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_roles("admin", "super_admin"))],
)
async def create_category(payload: CategoryCreate) -> dict[str, object]:
    category = await category_service.create(payload)
    return {
        "slug": category.slug,
        "name_en": category.name_en,
        "name_bn": category.name_bn,
        "kind": category.kind,
        "parent_slug": category.parent_slug,
        "active": category.active,
    }


@router.get("/locations", response_model=list[LocationResponse])
async def list_locations(
    level: str | None = Query(default=None, pattern=r"^(division|district|upazila)$"),
    parent_code: str | None = Query(default=None, max_length=12),
) -> list[LocationResponse]:
    query: dict[str, object] = {"active": True}
    if level:
        query["level"] = level
    if parent_code:
        query["parent_code"] = parent_code
    locations = await Location.find(query).sort("name_en").limit(600).to_list()
    return [
        LocationResponse(
            code=item.code,
            level=item.level,
            parent_code=item.parent_code,
            name_en=item.name_en,
            name_bn=item.name_bn,
        )
        for item in locations
    ]
