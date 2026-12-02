import orjson
import structlog
from fastapi import HTTPException
from pydantic import TypeAdapter
from pymongo.errors import DuplicateKeyError
from redis.exceptions import RedisError

from app.db import redis
from app.models.category import Category
from app.schemas.profile import CategoryCreate

logger = structlog.get_logger(__name__)
CATEGORY_CACHE_KEY = "categories:active:v1"
CATEGORY_CACHE_ADAPTER = TypeAdapter(list[dict[str, object]])


class CategoryService:
    async def list_active(self) -> list[dict[str, object]]:
        client = redis.redis_client
        if client:
            try:
                cached = await client.get(CATEGORY_CACHE_KEY)
            except RedisError:
                logger.warning("category_cache_read_failed")
            else:
                if cached:
                    return CATEGORY_CACHE_ADAPTER.validate_json(cached)
        categories = await Category.find(Category.active == True).sort("name_en").to_list()
        result: list[dict[str, object]] = [
            {
                "slug": item.slug,
                "name_en": item.name_en,
                "name_bn": item.name_bn,
                "kind": item.kind,
                "parent_slug": item.parent_slug,
            }
            for item in categories
        ]
        if client:
            try:
                await client.setex(CATEGORY_CACHE_KEY, 300, orjson.dumps(result))
            except RedisError:
                logger.warning("category_cache_write_failed")
        return result

    async def create(self, payload: CategoryCreate) -> Category:
        if payload.parent_slug:
            parent = await Category.find_one(
                Category.slug == payload.parent_slug,
                Category.active == True,
            )
            if parent is None or parent.kind != payload.kind:
                raise HTTPException(status_code=422, detail="Invalid parent category")
        category = Category(**payload.model_dump())
        try:
            await category.insert()
        except DuplicateKeyError as exc:
            raise HTTPException(status_code=409, detail="Category slug already exists") from exc
        await self.invalidate()
        return category

    async def invalidate(self) -> None:
        if redis.redis_client:
            try:
                await redis.redis_client.delete(CATEGORY_CACHE_KEY)
            except RedisError as exc:
                logger.error("category_cache_invalidation_failed")
                raise HTTPException(status_code=503, detail="Category cache unavailable") from exc
