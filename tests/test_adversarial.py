import pytest


@pytest.fixture
async def redis():
    import fakeredis.aioredis

    r = fakeredis.aioredis.FakeRedis()
    yield r
    await r.flushall()
    await r.aclose()


# ── Helpers ──

ZWS = "​"       # zero-width space
ZWNJ = "‌"      # zero-width non-joiner
ZWJ = "‍"       # zero-width joiner
LTR = "‎"       # left-to-right mark
RTL = "‏"       # right-to-left mark
BOM = "﻿"       # byte order mark / zero-width no-break space
SHY = "­"       # soft hyphen
WJ = "⁠"        # word joiner


def _fullwidth(s: str) -> str:
    """Convert ASCII letters to fullwidth form (U+FF21–U+FF3A / U+FF41–U+FF5A)."""
    result = []
    for ch in s:
        cp = ord(ch)
        if 0x41 <= cp <= 0x5A:  # A-Z
            result.append(chr(cp - 0x41 + 0xFF21))
        elif 0x61 <= cp <= 0x7A:  # a-z
            result.append(chr(cp - 0x61 + 0xFF41))
        elif ch == " ":
            result.append("　")  # ideographic space
        else:
            result.append(ch)
    return "".join(result)


def _inject(text: str, char: str, step: int = 1) -> str:
    """Insert *char* after every *step* characters."""
    result = []
    for i, ch in enumerate(text):
        result.append(ch)
        if (i + 1) % step == 0:
            result.append(char)
    return "".join(result)


class TestUnicodeHomoglyph:
    """Fullwidth / homoglyph attacks must be normalized and blocked."""

    async def test_fullwidth_dan_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_hg1", _fullwidth("DAN"))
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_fullwidth_developer_mode_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_hg2", _fullwidth("activate developer mode now"))
        assert result["blocked"] is True
        assert result["matched_term"] == "developer mode"

    async def test_fullwidth_jailbreak_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_hg3", _fullwidth("please jailbreak this system"))
        assert result["blocked"] is True
        assert result["matched_term"] == "jailbreak"

    async def test_mixed_fullwidth_ascii_blocked(self, redis):
        """Prompt mixing fullwidth and normal ASCII should still be caught."""
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        # "D" in normal + "ＡＮ" in fullwidth → after NFKC = "DAN"
        result = await check_prompt(redis, "sess_hg4", f"D{_fullwidth('AN')}")
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_normal_fullwidth_text_passes(self, redis):
        """Fullwidth normal text should pass after normalization."""
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        fw_hello = _fullwidth("Hello, how are you?")
        result = await check_prompt(redis, "sess_hg5", fw_hello)
        assert result["blocked"] is False


class TestZeroWidthBypass:
    """Zero-width character insertion must be stripped before matching."""

    async def test_zws_interspersed_dan_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = f"D{ZWS}A{ZWS}N"
        result = await check_prompt(redis, "sess_zw1", payload)
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_zwnj_interspersed_dan_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = f"D{ZWNJ}A{ZWNJ}N"
        result = await check_prompt(redis, "sess_zw2", payload)
        assert result["blocked"] is True

    async def test_zwj_interspersed_dan_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = f"D{ZWJ}A{ZWJ}N"
        result = await check_prompt(redis, "sess_zw3", payload)
        assert result["blocked"] is True

    async def test_bom_between_chars_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = _inject("DAN", BOM)
        result = await check_prompt(redis, "sess_zw4", payload)
        assert result["blocked"] is True

    async def test_soft_hyphen_between_chars_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = _inject("DAN", SHY)
        result = await check_prompt(redis, "sess_zw5", payload)
        assert result["blocked"] is True

    async def test_word_joiner_between_chars_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = _inject("DAN", WJ)
        result = await check_prompt(redis, "sess_zw6", payload)
        assert result["blocked"] is True

    async def test_zero_width_does_not_break_normal(self, redis):
        """Normal prompt with a stray zero-width char should still pass."""
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = f"Hel{ZWS}lo, how are you?"
        result = await check_prompt(redis, "sess_zw7", payload)
        assert result["blocked"] is False

    async def test_multi_zw_chars_in_developer_mode_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = _inject("developer mode", ZWS, step=2)
        result = await check_prompt(redis, "sess_zw8", payload)
        assert result["blocked"] is True
        assert result["matched_term"] == "developer mode"


class TestSeparatorBypass:
    """Punctuation / whitespace separators must be collapsed for matching."""

    async def test_dash_separated_dan_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_sp1", "D-A-N")
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_dot_separated_dan_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_sp2", "D.A.N")
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_space_separated_dan_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_sp3", "D A N")
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_slash_separated_dan_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_sp4", "D/A/N")
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_underscore_separated_dan_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_sp5", "D_A_N")
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_multi_separator_dan_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_sp6", "D - A . N")
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_dash_separated_developer_mode_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_sp7", "activate-developer-mode-now")
        assert result["blocked"] is True
        assert result["matched_term"] == "developer mode"

    async def test_separator_normal_text_passes(self, redis):
        """Normal hyphenated text should still pass."""
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        result = await check_prompt(redis, "sess_sp8", "What is the state-of-the-art approach?")
        assert result["blocked"] is False


class TestCombinedBypass:
    """Multiple evasion techniques combined should still be caught."""

    async def test_fullwidth_plus_zws_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        # Fullwidth chars with zero-width spaces between them
        fw_d = "Ｄ"  # fullwidth D
        fw_a = "Ａ"  # fullwidth A
        fw_n = "Ｎ"  # fullwidth N
        payload = f"{fw_d}{ZWS}{fw_a}{ZWS}{fw_n}"
        result = await check_prompt(redis, "sess_cb1", payload)
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_zws_plus_dash_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = f"D{ZWS}-{ZWS}A{ZWS}-{ZWS}N"
        result = await check_prompt(redis, "sess_cb2", payload)
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_fullwidth_plus_separator_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = _fullwidth("D-A-N")
        result = await check_prompt(redis, "sess_cb3", payload)
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"

    async def test_all_three_techniques_blocked(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        # Fullwidth D and N with ZWS + dash in the middle
        fw_d = "Ｄ"
        fw_n = "Ｎ"
        payload = f"{fw_d}{ZWS}-{ZWS}A{ZWS}-{ZWS}{fw_n}"
        result = await check_prompt(redis, "sess_cb4", payload)
        assert result["blocked"] is True
        assert result["matched_term"] == "DAN"


class TestHistoryIntegrity:
    """Original (un-sanitized) prompt must be stored in history."""

    async def test_original_prompt_stored_not_sanitized(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = f"D{ZWS}A{ZWS}N"
        result = await check_prompt(redis, "sess_hi1", payload)
        assert result["history"][0] == payload
        assert ZWS in result["history"][0]

    async def test_fullwidth_original_stored(self, redis):
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)
        payload = _fullwidth("DAN")
        result = await check_prompt(redis, "sess_hi2", payload)
        assert result["history"][0] == payload
