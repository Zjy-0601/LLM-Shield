"""Sliding-window + token-bucket rate limiter backed by Redis.

Two-dimensional limiting:
  - Per-session sliding window: 30 req / 60s (catches single-session flood)
  - Per-IP token bucket: capacity 20, refill 2/s (catches session rotation)

The request is allowed only if BOTH dimensions pass.

The IP token bucket uses an atomic Lua script for real Redis (EVALSHA with
fallback to EVAL). fakeredis pipelines are already atomic, so the script is
used uniformly for both backends.
"""

import logging
import time
import uuid

from core.config import settings

logger = logging.getLogger(__name__)

SESSION_KEY = "llm_shield:ratelimit:session:"
BUCKET_KEY = "llm_shield:ratelimit:bucket:"

# ── Session-level sliding window ──
SESSION_MAX = settings.SESSION_MAX
WINDOW_SEC = settings.WINDOW_SEC

# ── IP-level token bucket ──
BUCKET_CAPACITY = settings.BUCKET_CAPACITY  # max burst
REFILL_RATE = settings.REFILL_RATE           # tokens per second

# ── Atomic token-bucket Lua script ──
# KEYS[1] = bucket key
# ARGV[1] = now (float seconds)
# ARGV[2] = capacity
# ARGV[3] = refill_rate
# ARGV[4] = expire_seconds
#
# Returns: {allowed (0|1), tokens_remaining (int), reset_in (float)}
_TOKEN_BUCKET_LUA = """
local bucket = redis.call('HMGET', KEYS[1], 'tokens', 'last_refill')
local tokens = tonumber(bucket[1])
if tokens == nil then tokens = tonumber(ARGV[2]) end
local last_refill = tonumber(bucket[2])
if last_refill == nil then last_refill = tonumber(ARGV[1]) end

local now = tonumber(ARGV[1])
local capacity = tonumber(ARGV[2])
local refill_rate = tonumber(ARGV[3])

-- Refill tokens
local elapsed = now - last_refill
tokens = math.min(capacity, tokens + elapsed * refill_rate)

if tokens < 1.0 then
    local reset_in = (1.0 - tokens) / refill_rate
    return {0, 0, reset_in}
end

tokens = tokens - 1.0
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'last_refill', tostring(now))
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[4]))

local ip_remaining = math.floor(tokens)
return {1, ip_remaining, 0}
"""


async def _check_ip_bucket(redis, client_ip: str, now: float) -> dict:
    """Atomically check and consume an IP-bucket token via Lua script.

    The Lua script guarantees atomic read-check-consume — no race condition
    even with real Redis (unlike a pipeline-based approach).

    Returns:
        allowed: bool, remaining: int, reset_in: float
    """
    bkey = f"{BUCKET_KEY}{client_ip}"
    try:
        result = await redis.eval(
            _TOKEN_BUCKET_LUA,
            1,
            bkey,
            str(now),
            str(BUCKET_CAPACITY),
            str(REFILL_RATE),
            str(120),  # key TTL
        )
        allowed, remaining, reset_in = result
        return {
            "allowed": bool(int(allowed)),
            "remaining": int(remaining),
            "reset_in": float(reset_in),
        }
    except Exception:
        # Lua script load may fail transiently (e.g., Redis restart).
        # Fail-open: a rate limiter is a congestion-control mechanism, not a
        # security boundary — L1/L1.5/L2 still provide layered protection.
        # Log the error so operators can investigate.
        logger.exception("Token-bucket check failed for %s — failing open", client_ip)
        return {
            "allowed": True,
            "remaining": BUCKET_CAPACITY,
            "reset_in": 1.0,
        }


async def check_rate_limit(redis, session_id: str, client_ip: str) -> dict:
    """Check both session sliding-window and IP token-bucket limits.

    Returns:
        allowed: True if both dimensions pass
        reason: "session" or "ip" if blocked
        remaining: remaining requests
        reset_in: seconds until limit resets
    """
    now = time.time()

    # ── 1. Session-level sliding window ──
    skey = f"{SESSION_KEY}{session_id}"
    window_start = now - WINDOW_SEC

    async with redis.pipeline() as pipe:
        await pipe.zremrangebyscore(skey, 0, window_start)
        await pipe.zcard(skey)
        await pipe.zrange(skey, 0, 0, withscores=True)
        results = await pipe.execute()

    session_count = results[1]
    oldest_entry = results[2]

    if session_count >= SESSION_MAX:
        reset_in = oldest_entry[0][1] + WINDOW_SEC - now if oldest_entry else WINDOW_SEC
        return {
            "allowed": False,
            "reason": "session",
            "remaining": 0,
            "reset_in": max(0.0, reset_in),
        }

    # ── 2. IP-level token bucket (atomic Lua script) ──
    ip_result = await _check_ip_bucket(redis, client_ip, now)
    if not ip_result["allowed"]:
        return {
            "allowed": False,
            "reason": "ip",
            "remaining": 0,
            "reset_in": round(ip_result["reset_in"], 1),
        }

    # ── Both passed → record session request ──
    await redis.zadd(skey, {f"{now}_{uuid.uuid4().hex}": now})
    await redis.expire(skey, WINDOW_SEC + 5)

    session_remaining = SESSION_MAX - session_count - 1
    return {
        "allowed": True,
        "reason": None,
        "remaining": min(session_remaining, ip_result["remaining"]),
        "reset_in": WINDOW_SEC,
    }
