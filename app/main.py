from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware

from app.api.v1.routers.accounts import router as accounts_router
from app.api.v1.routers.auth import router as auth_router
from app.api.v1.routers.catalog import router as catalog_router
from app.api.v1.routers.engagement import router as engagement_router
from app.api.v1.routers.files import router as files_router
from app.api.v1.routers.health import router as health_router
from app.api.v1.routers.marketplace import router as marketplace_router
from app.api.v1.routers.messaging import router as messaging_router
from app.api.v1.routers.moderation import router as moderation_router
from app.api.v1.routers.notifications import router as notifications_router
from app.api.v1.routers.orders import router as orders_router
from app.api.v1.routers.profile_details import router as profile_details_router
from app.api.v1.routers.profiles import router as profiles_router
from app.api.v1.routers.unavailable import router as unavailable_router
from app.core.config import get_settings
from app.core.errors import (
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from app.core.logging import configure_logging
from app.db import mongo
from app.db.mongo import close_mongo, init_database
from app.db.redis import close_redis, connect_redis
from app.db.seeds import seed_reference_data
from app.middleware.body_limit import BodyLimitMiddleware
from app.middleware.request_context import RequestContextMiddleware
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.services.categories import CategoryService


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.environment)
    try:
        await init_database(settings)
        if mongo.mongo_client is None:
            raise RuntimeError("MongoDB client was not initialized")
        await seed_reference_data(mongo.mongo_client[settings.mongodb_db_name])
        await connect_redis(settings.redis_url)
        await CategoryService().invalidate()
        yield
    finally:
        await close_redis()
        await close_mongo()


def create_app() -> FastAPI:
    settings = get_settings()
    docs_enabled = settings.environment != "production"
    app = FastAPI(
        title="LutuGo API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Accept-Language", "X-Request-ID", "Idempotency-Key"],
        max_age=600,
    )
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(
        BodyLimitMiddleware,
        limit_bytes=settings.body_size_limit_bytes,
        upload_limit_bytes=settings.file_upload_limit_bytes,
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RequestContextMiddleware, header_name=settings.request_id_header)

    app.add_exception_handler(HTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)

    app.include_router(health_router, prefix="/health")
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(profiles_router, prefix="/api/v1")
    app.include_router(profile_details_router, prefix="/api/v1")
    app.include_router(accounts_router, prefix="/api/v1")
    app.include_router(catalog_router, prefix="/api/v1")
    app.include_router(files_router, prefix="/api/v1")
    app.include_router(moderation_router, prefix="/api/v1")
    app.include_router(marketplace_router, prefix="/api/v1")
    app.include_router(orders_router, prefix="/api/v1")
    app.include_router(messaging_router, prefix="/api/v1")
    app.include_router(engagement_router, prefix="/api/v1")
    app.include_router(notifications_router, prefix="/api/v1")
    app.include_router(unavailable_router, prefix="/api/v1")
    return app


app = create_app()
