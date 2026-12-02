from unittest.mock import AsyncMock, patch

import pytest
from redis.exceptions import ConnectionError

from app.db import redis as redis_module


@pytest.mark.asyncio
async def test_failed_redis_connection_closes_client_and_reports_action() -> None:
    client = AsyncMock()
    client.ping.side_effect = ConnectionError("connection refused")
    client.aclose = AsyncMock()
    redis_module.redis_client = None

    with (
        patch.object(redis_module.Redis, "from_url", return_value=client),
        pytest.raises(RuntimeError, match="Start Redis"),
    ):
        await redis_module.connect_redis("redis://localhost:6379/0")

    client.aclose.assert_awaited_once()
    assert redis_module.redis_client is None


@pytest.mark.asyncio
async def test_successful_redis_connection_stores_client() -> None:
    client = AsyncMock()
    client.ping.return_value = True
    redis_module.redis_client = None

    with patch.object(redis_module.Redis, "from_url", return_value=client):
        result = await redis_module.connect_redis("redis://localhost:6379/0")

    assert result is client
    assert redis_module.redis_client is client
    redis_module.redis_client = None
