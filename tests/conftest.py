import logging
import pytest
from httpx import ASGITransport, AsyncClient

from main import app

_logger = logging.getLogger(__name__)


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
            _logger.warning("Failed to flush Redis during test teardown", exc_info=True)
        try:
            await rc._redis.aclose()
        except Exception:
            _logger.warning("Failed to close Redis during test teardown", exc_info=True)
        rc._redis = None
