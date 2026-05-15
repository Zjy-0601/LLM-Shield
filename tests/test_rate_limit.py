import asyncio
import time

import pytest


@pytest.fixture
async def redis():
    import fakeredis.aioredis

    r = fakeredis.aioredis.FakeRedis()
    yield r
    await r.flushall()
    await r.aclose()


class TestRateLimit:
    async def test_first_request_allowed(self, redis):
        from services.rate_limiter import check_rate_limit

        result = await check_rate_limit(redis, "sess_rl1")
        assert result["allowed"] is True
        assert result["remaining"] == 29

    async def test_30_requests_allowed(self, redis):
        from services.rate_limiter import check_rate_limit

        for i in range(30):
            result = await check_rate_limit(redis, "sess_rl2")
            assert result["allowed"] is True, f"request {i} should be allowed"
            assert result["remaining"] == 29 - i

    async def test_31st_request_blocked(self, redis):
        from services.rate_limiter import check_rate_limit

        for _ in range(30):
            await check_rate_limit(redis, "sess_rl3")

        result = await check_rate_limit(redis, "sess_rl3")
        assert result["allowed"] is False
        assert result["remaining"] == 0

    async def test_rate_limited_response_429(self, client):
        """Full-stack: 429 status code when rate limit exceeded."""
        sid = "sess_429"
        r = None
        for _ in range(30):
            r = await client.post(
                "/api/v1/chat",
                json={"session_id": sid, "prompt": "Hello"},
            )
            assert r.status_code == 200

        r = await client.post(
            "/api/v1/chat",
            json={"session_id": sid, "prompt": "Hello"},
        )
        assert r.status_code == 429
        data = r.json()
        assert data["status"] == "rate_limited"
        assert "retry_after_seconds" in data

    async def test_different_sessions_independent(self, redis):
        from services.rate_limiter import check_rate_limit

        # Exhaust sess_A
        for _ in range(30):
            await check_rate_limit(redis, "sess_A")

        blocked = await check_rate_limit(redis, "sess_A")
        assert blocked["allowed"] is False

        # sess_B should still be fine
        allowed = await check_rate_limit(redis, "sess_B")
        assert allowed["allowed"] is True

    async def test_window_expiry(self, redis):
        """After window passes, requests should be allowed again."""
        from services.rate_limiter import check_rate_limit, WINDOW_SEC

        # Manually insert an old entry to simulate expiry
        await check_rate_limit(redis, "sess_exp")
        key = "llm_shield:ratelimit:sess_exp"
        # Fake-expire: shift all entries back by WINDOW_SEC + 1
        now = time.time()
        old = now - WINDOW_SEC - 1
        members = await redis.zrange(key, 0, -1, withscores=True)
        for member, _score in members:
            await redis.zadd(key, {member: old})

        # Now the window should be empty after cleanup
        result = await check_rate_limit(redis, "sess_exp")
        assert result["allowed"] is True
        assert result["remaining"] == 29  # only this new entry

    async def test_health_endpoint_not_rate_limited(self, client):
        """GET /health should never be rate-limited."""
        for _ in range(50):
            r = await client.get("/health")
            assert r.status_code == 200
