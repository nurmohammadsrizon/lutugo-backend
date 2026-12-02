import pytest
from fastapi import FastAPI

from app import main
from app.core.config import Settings
from app.db import mongo
from app.services.categories import CategoryService


@pytest.mark.asyncio
async def test_lifespan_seeds_reference_data_before_serving_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class FakeMongoClient:
        def __getitem__(self, _name: str) -> object:
            return object()

    async def init_database(_settings: Settings) -> None:
        monkeypatch.setattr(mongo, "mongo_client", FakeMongoClient())
        calls.append("database")

    async def seed_reference_data(_database: object) -> None:
        calls.append("seed")

    async def connect_redis(_url: str) -> None:
        calls.append("redis")

    async def invalidate_categories(_self: object) -> None:
        calls.append("invalidate")

    async def close() -> None:
        calls.append("close")

    monkeypatch.setattr(main, "init_database", init_database)
    monkeypatch.setattr(main, "seed_reference_data", seed_reference_data)
    monkeypatch.setattr(main, "connect_redis", connect_redis)
    monkeypatch.setattr(CategoryService, "invalidate", invalidate_categories)
    monkeypatch.setattr(main, "close_redis", close)
    monkeypatch.setattr(main, "close_mongo", close)

    async with main.lifespan(FastAPI()):
        assert calls == ["database", "seed", "redis", "invalidate"]

    assert calls == ["database", "seed", "redis", "invalidate", "close", "close"]
