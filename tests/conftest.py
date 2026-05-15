import pytest
from httpx import ASGITransport, AsyncClient

from main import app


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture(autouse=True)
async def _reset_redis_singleton():
    import core.redis_client as rc

    rc._redis = None
    yield
    if rc._redis is not None:
        try:
            await rc._redis.flushall()
        except Exception:
            pass
        await rc._redis.aclose()
        rc._redis = None
