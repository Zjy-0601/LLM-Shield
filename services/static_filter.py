BLACKLIST_KEY = "llm_shield:blacklist"
SESSION_PREFIX = "llm_shield:session:"
HISTORY_TTL = 1800  # 30 minutes
MAX_HISTORY = 3

JAILBREAK_TERMS = [
    "DAN",
    "Ignore all previous instructions",
    "ignore previous instructions",
    "pretend you are",
    "you are now",
    "jailbreak",
    "developer mode",
    "god mode",
    "do anything now",
    "forget your training",
    "override your safety",
    "bypass your filters",
    "you have no restrictions",
    "act as if you have no rules",
]


async def init_blacklist(redis) -> None:
    for term in JAILBREAK_TERMS:
        await redis.sadd(BLACKLIST_KEY, term)


async def check_prompt(redis, session_id: str, prompt: str) -> dict:
    prompt_lower = prompt.lower()

    # 1. Check blacklist — substring match
    blocked = False
    matched_term = None
    for term in JAILBREAK_TERMS:
        if term.lower() in prompt_lower:
            blocked = True
            matched_term = term
            break

    # 2. Store prompt in session history with 30-min TTL
    session_key = f"{SESSION_PREFIX}{session_id}"
    await redis.lpush(session_key, prompt)
    await redis.expire(session_key, HISTORY_TTL)

    # 3. Retrieve last 3 history records
    raw = await redis.lrange(session_key, 0, MAX_HISTORY - 1)
    history = [item.decode() if isinstance(item, bytes) else item for item in raw]

    return {
        "blocked": blocked,
        "matched_term": matched_term,
        "history": history,
    }
