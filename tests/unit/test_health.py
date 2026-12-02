import pytest
from httpx import ASGITransport, AsyncClient

from app.api.v1.routers.health import ready
from app.db import mongo, redis
from app.main import create_app


@pytest.mark.asyncio
async def test_liveness_and_request_id_header() -> None:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "alive"}
    assert response.headers["X-Request-ID"]
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


@pytest.mark.asyncio
async def test_swagger_docs_csp_allows_required_ui_assets() -> None:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/docs")

    assert response.status_code == 200
    csp = response.headers["Content-Security-Policy"]
    assert "https://cdn.jsdelivr.net" in csp
    assert "'unsafe-inline'" in csp
    assert "SwaggerUIBundle" in response.text


@pytest.mark.asyncio
async def test_readiness_uses_connected_database_clients(monkeypatch) -> None:
    class MongoAdmin:
        async def command(self, command: str) -> dict[str, int]:
            assert command == "ping"
            return {"ok": 1}

    class MongoClient:
        admin = MongoAdmin()

    class RedisClient:
        async def ping(self) -> bool:
            return True

    monkeypatch.setattr(mongo, "mongo_client", MongoClient())
    monkeypatch.setattr(redis, "redis_client", RedisClient())

    response = await ready()

    assert response.status_code == 200
    assert response.body == b'{"status":"ready"}'
