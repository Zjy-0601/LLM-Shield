"""Sliding-window + token-bucket rate limiter backed by Redis.

Two-dimensional limiting:
  - Per-session sliding window: 30 req / 60s (catches single-session flood)
  - Per-IP token bucket: capacity 20, refill 2/s (catches session rotation)

The request is allowed only if BOTH dimensions pass.
"""

import time
import uuid

SESSION_KEY = "llm_shield:ratelimit:session:"
BUCKET_KEY = "llm_shield:ratelimit:bucket:"

# ── Session-level sliding window (unchanged) ──
SESSION_MAX = 30
WINDOW_SEC = 60

# ── IP-level token bucket ──
BUCKET_CAPACITY = 20      # max burst
REFILL_RATE = 2.0         # tokens per second


async def check_rate_limit(redis, session_id: str, client_ip: str) -> dict:
    """Check both session sliding-window and IP token-bucket limits.

    Returns:
        allowed: True if both dimensions pass
        reason: "session" or "ip" if blocked
        remaining: remaining requests
        reset_in: seconds until limit resets
    """
    # ── 1. Session-level sliding window ──
    skey = f"{SESSION_KEY}{session_id}"
    now = time.time()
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

    # ── 2. IP-level token bucket ──
    bkey = f"{BUCKET_KEY}{client_ip}"
    bucket = await redis.hgetall(bkey)
    # fakeredis returns byte keys/values; decode for consistent access
    bucket = {
        (k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
        for k, v in bucket.items()
    }
    tokens = float(bucket.get("tokens", BUCKET_CAPACITY))
    last_refill = float(bucket.get("last_refill", now))

    # Refill tokens
    elapsed = now - last_refill
    tokens = min(BUCKET_CAPACITY, tokens + elapsed * REFILL_RATE)

    if tokens < 1.0:
        reset_in = (1.0 - tokens) / REFILL_RATE
        return {
            "allowed": False,
            "reason": "ip",
            "remaining": 0,
            "reset_in": round(reset_in, 1),
        }

    tokens -= 1.0
    async with redis.pipeline() as pipe:
        await pipe.hset(bkey, mapping={"tokens": str(tokens), "last_refill": str(now)})
        await pipe.expire(bkey, 120)
        await pipe.execute()

    # ── Both passed → record session request ──
    await redis.zadd(skey, {f"{now}_{uuid.uuid4().hex}": now})
    await redis.expire(skey, WINDOW_SEC + 5)

    session_remaining = SESSION_MAX - session_count - 1
    ip_remaining = int(tokens)
    return {
        "allowed": True,
        "reason": None,
        "remaining": min(session_remaining, ip_remaining),
        "reset_in": WINDOW_SEC,
    }
