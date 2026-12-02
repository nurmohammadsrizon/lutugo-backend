from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError
from redis.exceptions import RedisError

from app.db import mongo, redis

router = APIRouter(tags=["Health"])


@router.get("/live")
async def live() -> JSONResponse:
    return JSONResponse({"status": "alive"})


@router.get("/ready")
async def ready() -> JSONResponse:
    if mongo.mongo_client is None or redis.redis_client is None:
        return JSONResponse({"status": "not_ready"}, status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    try:
        await mongo.mongo_client.admin.command("ping")
        await redis.redis_client.ping()
    except (PyMongoError, RedisError, TimeoutError):
        return JSONResponse({"status": "not_ready"}, status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
    return JSONResponse({"status": "ready"})
