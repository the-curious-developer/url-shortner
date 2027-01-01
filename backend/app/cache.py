import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


class LinkCache:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def get(self, code: str) -> str | None:
        try:
            return await self.redis.get(f"url:{code}")
        except RedisError:
            logger.warning("Redis lookup failed")
            return None

    async def set(self, code: str, url: str, ttl_ms: int) -> None:
        try:
            await self.redis.set(f"url:{code}", url, px=ttl_ms)
        except RedisError:
            logger.warning("Redis cache fill failed")

    async def invalidate(self, code: str) -> None:
        try:
            await self.redis.delete(f"url:{code}")
        except RedisError:
            # An error, not a warning: the old destination stays cached until it expires.
            logger.exception("Redis invalidation failed for short code %s", code)
