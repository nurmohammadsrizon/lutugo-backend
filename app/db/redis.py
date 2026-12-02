from redis.asyncio import Redis
from redis.exceptions import RedisError

redis_client: Redis | None = None


async def connect_redis(url: str) -> Redis:
    global redis_client
    client: Redis = Redis.from_url(
        url,
        decode_responses=True,
        max_connections=100,
        socket_connect_timeout=2,
        socket_timeout=2,
        health_check_interval=30,
    )
    try:
        await client.ping()
    except RedisError as exc:
        await client.aclose()
        raise RuntimeError(
            "Redis is unavailable. Start Redis and check the REDIS_URL setting."
        ) from exc
    redis_client = client
    return client


async def close_redis() -> None:
    global redis_client
    if redis_client is not None:
        await redis_client.aclose()
        redis_client = None
