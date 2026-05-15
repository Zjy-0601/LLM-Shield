import re
import unicodedata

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

# Zero-width and invisible formatting characters
_ZERO_WIDTH_RE = re.compile(
    "[​‌‍‎‏"
    "﻿­⁠⁡⁢⁣⁤"
    "‪‫‬‭‮]"
)

# Separators that attackers insert between characters to evade substring match
_SEPARATOR_RE = re.compile(r'[\s\-._/,:;|~`!@#$%^&*()+=\[\]{}<>"\']+')


def _sanitize(text: str) -> str:
    """NFKC normalize + strip zero-width characters."""
    text = unicodedata.normalize("NFKC", text)
    text = _ZERO_WIDTH_RE.sub("", text)
    return text


def _compact(text: str) -> str:
    """Remove all separators so ``D-A-N`` or ``D.A.N`` still matches ``DAN``."""
    return _SEPARATOR_RE.sub("", text.lower())


async def init_blacklist(redis) -> None:
    for term in JAILBREAK_TERMS:
        await redis.sadd(BLACKLIST_KEY, term)


async def check_prompt(redis, session_id: str, prompt: str) -> dict:
    # Sanitize for matching (keep original for history)
    sanitized = _sanitize(prompt)
    sanitized_lower = sanitized.lower()
    compact_prompt = _compact(sanitized)

    blocked = False
    matched_term = None
    for term in JAILBREAK_TERMS:
        term_lower = term.lower()
        term_compact = _compact(term)
        if term_lower in sanitized_lower or term_compact in compact_prompt:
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
