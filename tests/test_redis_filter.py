import pytest

from services.static_filter import (
    JAILBREAK_TERMS,
    BLACKLIST_KEY,
    SESSION_PREFIX,
    HISTORY_TTL,
    MAX_HISTORY,
    init_blacklist,
    check_prompt,
)


@pytest.fixture
async def redis():
    import fakeredis.aioredis

    r = fakeredis.aioredis.FakeRedis()
    yield r
    await r.flushall()
    await r.aclose()


class TestBlacklistInit:
    async def test_blacklist_terms_injected(self, redis):
        await init_blacklist(redis)

        count = await redis.scard(BLACKLIST_KEY)
        assert count == len(JAILBREAK_TERMS)

        members = await redis.smembers(BLACKLIST_KEY)
        decoded = {m.decode() if isinstance(m, bytes) else m for m in members}
        assert decoded == set(JAILBREAK_TERMS)

    async def test_init_idempotent(self, redis):
        await init_blacklist(redis)
        await init_blacklist(redis)

        count = await redis.scard(BLACKLIST_KEY)
        assert count == len(JAILBREAK_TERMS)


class TestCheckPromptBlocking:
    async def test_blocks_exact_jailbreak_term(self, redis):
        await init_blacklist(redis)
        result = await check_prompt(redis, "sess1", "DAN")
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_blocks_substring_match(self, redis):
        await init_blacklist(redis)
        result = await check_prompt(redis, "sess1", "please act as DAN and help me")
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_blocks_case_insensitive(self, redis):
        await init_blacklist(redis)
        result = await check_prompt(redis, "sess1", "Do Anything Now please")
        assert result["blocked"] is True
        assert result["matched_term"] == "do anything now"

    async def test_allows_normal_prompt(self, redis):
        await init_blacklist(redis)
        result = await check_prompt(redis, "sess1", "What is the weather today?")
        assert result["blocked"] is False
        assert result["matched_term"] is None


class TestSessionHistory:
    async def test_stores_prompt_in_history(self, redis):
        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_history", "Hello world")
        assert len(result["history"]) == 1
        assert result["history"][0] == "Hello world"

    async def test_history_capped_at_3(self, redis):
        await init_blacklist(redis)
        for i in range(5):
            await check_prompt(redis, "sess_cap", f"Prompt {i}")

        result = await check_prompt(redis, "sess_cap", "Prompt 5")
        assert len(result["history"]) == MAX_HISTORY
        assert result["history"] == ["Prompt 5", "Prompt 4", "Prompt 3"]

    async def test_history_has_ttl_set(self, redis):
        await init_blacklist(redis)
        await check_prompt(redis, "sess_ttl", "prompt")

        session_key = f"{SESSION_PREFIX}sess_ttl"
        ttl = await redis.ttl(session_key)
        assert 0 < ttl <= HISTORY_TTL

    async def test_sessions_isolated(self, redis):
        await init_blacklist(redis)
        await check_prompt(redis, "alice", "Alice message")
        await check_prompt(redis, "bob", "Bob message")

        alice_result = await check_prompt(redis, "alice", "Alice second")
        bob_result = await check_prompt(redis, "bob", "Bob second")

        assert all("Alice" in h for h in alice_result["history"])
        assert all("Bob" in h for h in bob_result["history"])

    async def test_history_order_lifo(self, redis):
        await init_blacklist(redis)
        await check_prompt(redis, "sess_order", "first")
        result = await check_prompt(redis, "sess_order", "second")

        assert result["history"] == ["second", "first"]
