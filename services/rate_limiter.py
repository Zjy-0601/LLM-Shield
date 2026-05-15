"""Sliding-window rate limiter backed by Redis sorted sets.

Limits requests per ``session_id`` within a configurable window.
"""

import time
import uuid

RATE_LIMIT_KEY = "llm_shield:ratelimit:"
WINDOW_SEC = 60       # sliding window duration
MAX_REQUESTS = 30      # max requests per window


async def check_rate_limit(redis, session_id: str) -> dict:
    """Check and enforce rate limit for a session.

    Returns a dict with:
      - ``allowed`` (bool): True if the request is within the limit
      - ``remaining`` (int): remaining requests in the current window
      - ``reset_in`` (float): seconds until the window fully resets
    """
    key = f"{RATE_LIMIT_KEY}{session_id}"
    now = time.time()
    window_start = now - WINDOW_SEC

    async with redis.pipeline() as pipe:
        # Remove expired entries (older than the sliding window)
        await pipe.zremrangebyscore(key, 0, window_start)
        # Count remaining entries in the window
        await pipe.zcard(key)
        # Get the oldest entry timestamp still in the window (for reset_in)
        await pipe.zrange(key, 0, 0, withscores=True)
        results = await pipe.execute()

    current_count = results[1]
    oldest_entry = results[2]

    if current_count >= MAX_REQUESTS:
        # Calculate reset_in from the oldest request in the window
        if oldest_entry:
            reset_in = oldest_entry[0][1] + WINDOW_SEC - now
        else:
            reset_in = WINDOW_SEC
        return {
            "allowed": False,
            "remaining": 0,
            "reset_in": max(0.0, reset_in),
        }

    # Add current request timestamp to the sorted set
    await redis.zadd(key, {f"{now}_{uuid.uuid4().hex}": now})
    await redis.expire(key, WINDOW_SEC + 5)

    remaining = MAX_REQUESTS - current_count - 1
    return {
        "allowed": True,
        "remaining": remaining,
        "reset_in": WINDOW_SEC,
    }
