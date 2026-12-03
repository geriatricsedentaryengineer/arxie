import redis.asyncio as aioredis

from app.config import settings

_redis: aioredis.Redis | None = None


async def init_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _redis


def redis() -> aioredis.Redis:
    if _redis is None:
        raise RuntimeError("Redis not initialised")
    return _redis


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


def card_key(paper_id: int) -> str:
    return f"paper:card:{paper_id}"


def served_key(session_id: str) -> str:
    return f"feed:served:{session_id}"


BACKFILL_FLAG = "ingest:backfill_requested"
