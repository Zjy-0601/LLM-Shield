import redis.asyncio as aioredis

from core.config import settings

_redis = None


async def get_redis():
    global _redis
    if _redis is None:
        if settings.USE_FAKE_REDIS:
            import fakeredis.aioredis

            _redis = fakeredis.aioredis.FakeRedis()
        else:
            _redis = aioredis.Redis(
                host=settings.REDIS_HOST,
                port=settings.REDIS_PORT,
                db=settings.REDIS_DB,
            )
    return _redis
