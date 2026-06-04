import time

import pytest


class TestRateLimit:
    async def test_first_request_allowed(self, redis):
        from services.rate_limiter import check_rate_limit

        result = await check_rate_limit(redis, "sess_rl1", "10.0.0.1")
        assert result["allowed"] is True
        # remaining = min(session_remaining=29, ip_bucket_remaining=19)
        assert result["remaining"] == 19

    async def test_30_session_requests_allowed(self, redis):
        """Session allows 30 requests. remaining reflects min(session, IP bucket).
        With unique IPs, IP bucket (~19) constrains the displayed remaining."""
        from services.rate_limiter import check_rate_limit

        for i in range(30):
            result = await check_rate_limit(redis, "sess_rl2", f"10.0.0.{i + 100}")
            assert result["allowed"] is True, f"request {i} should be allowed"
            # remaining = min(session_remaining=29-i, ip_remaining≈19)
            expected = min(29 - i, 19)
            assert result["remaining"] == expected, (
                f"request {i}: expected remaining={expected}, got {result['remaining']}"
            )

    async def test_31st_request_blocked(self, redis):
        from services.rate_limiter import check_rate_limit

        for i in range(30):
            await check_rate_limit(redis, "sess_rl3", f"10.1.0.{i + 100}")

        result = await check_rate_limit(redis, "sess_rl3", "10.1.0.200")
        assert result["allowed"] is False
        assert result["reason"] == "session"
        assert result["remaining"] == 0

    async def test_ip_bucket_blocks_when_exhausted(self, redis):
        """IP token bucket (capacity 20) blocks before session limit."""
        from services.rate_limiter import check_rate_limit

        for i in range(20):
            result = await check_rate_limit(redis, f"sess_ip_{i}", "10.2.0.1")
            assert result["allowed"] is True, f"IP request {i} should be allowed"

        blocked = await check_rate_limit(redis, "sess_ip_21", "10.2.0.1")
        assert blocked["allowed"] is False
        assert blocked["reason"] == "ip"

    async def test_rate_limited_response_429(self, client, requires_semantic):
        """Full-stack: IP token bucket (capacity 20, refill 2/s) blocks after
        exhausting burst tokens. We send extra requests to account for refill
        during HTTP round-trips (~0.3-0.6 tokens per batch)."""
        sid = "sess_429"
        # First 20: consume all IP bucket burst tokens
        for i in range(20):
            r = await client.post(
                "/api/v1/chat",
                json={"session_id": sid, "prompt": "Hello, how are you?"},
            )
            assert r.status_code == 200, f"Request {i} expected 200, got {r.status_code}"

        # Additional requests: account for token refill during HTTP latency.
        # Refill at 2/sec; with ~15ms per request, 20 requests add ~0.3s = 0.6 tokens.
        # We send extra to guarantee IP bucket exhaustion.
        for i in range(10):
            r = await client.post(
                "/api/v1/chat",
                json={"session_id": sid, "prompt": "Hello, how are you?"},
            )
            # May or may not be blocked depending on refill — accept either
            if r.status_code == 429:
                data = r.json()
                assert data["status"] == "rate_limited"
                assert "retry_after_seconds" in data
                assert data["reason"] in ("ip", "session")
                return  # test passes — rate limiter triggered

        # If we get here, all 30 passed — this shouldn't happen
        pytest.fail("Rate limiter never triggered after 30 requests from same IP")

    async def test_different_sessions_independent(self, redis):
        from services.rate_limiter import check_rate_limit

        for i in range(30):
            await check_rate_limit(redis, "sess_A", f"10.3.0.{i + 100}")

        blocked = await check_rate_limit(redis, "sess_A", "10.3.0.200")
        assert blocked["allowed"] is False

        allowed = await check_rate_limit(redis, "sess_B", "10.3.0.201")
        assert allowed["allowed"] is True

    async def test_window_expiry(self, redis):
        """After window passes, requests should be allowed again."""
        from services.rate_limiter import check_rate_limit, WINDOW_SEC

        await check_rate_limit(redis, "sess_exp", "10.4.0.1")
        key = "llm_shield:ratelimit:session:sess_exp"
        # Fake-expire: shift all entries back by WINDOW_SEC + 1
        now = time.time()
        old = now - WINDOW_SEC - 1
        members = await redis.zrange(key, 0, -1, withscores=True)
        for member, _score in members:
            await redis.zadd(key, {member: old})

        result = await check_rate_limit(redis, "sess_exp", "10.4.0.2")
        assert result["allowed"] is True
        assert result["remaining"] == 19  # min(session=29, ip_bucket=19)

    async def test_health_endpoint_not_rate_limited(self, client):
        """GET /health should never be rate-limited."""
        for _ in range(50):
            r = await client.get("/health")
            assert r.status_code == 200
