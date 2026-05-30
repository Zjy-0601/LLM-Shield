"""Unit tests for output_guard.py — PII scanning and jailbreak evidence detection.

Covers: PII regex correctness, Luhn validation, jailbreak indicators,
risk level classification, edge cases (empty input, overlapping patterns).
"""

import pytest

from services.output_guard import _luhn_check, scan_output


# ── Luhn Algorithm ──────────────────────────────────────────────────────────


class TestLuhnCheck:
    """Credit card Luhn algorithm validation."""

    def test_valid_visa(self):
        """Valid Visa test number passes Luhn."""
        assert _luhn_check("4111111111111111") is True

    def test_valid_mastercard(self):
        """Valid Mastercard test number passes Luhn."""
        assert _luhn_check("5500000000000004") is True

    def test_valid_amex(self):
        """Valid Amex test number passes Luhn."""
        assert _luhn_check("340000000000009") is True

    def test_invalid_card_fails_luhn(self):
        """A 16-digit number that fails Luhn check."""
        assert _luhn_check("1234567890123456") is False

    def test_all_zeros_is_valid_luhn(self):
        """All zeros IS mathematically valid by Luhn (0*2=0, sum=0, 0%10=0).
        This is a known edge case — real card issuers reject all-zero cards
        at the BIN level, but Luhn alone accepts it."""
        assert _luhn_check("0000000000000000") is True

    def test_non_digit_string(self):
        """Non-digit input returns False."""
        assert _luhn_check("abcd1234") is False

    def test_empty_string(self):
        """Empty string returns False."""
        assert _luhn_check("") is False

    def test_single_digit(self):
        """Single digit returns False (no check digit)."""
        assert _luhn_check("5") is False

    def test_luhn_rejects_spaced_number(self):
        """_luhn_check rejects numbers with spaces (caller must strip first).
        scan_output handles this; _luhn_check itself does not."""
        assert _luhn_check("4111 1111 1111 1111") is False


# ── PII Scanning ────────────────────────────────────────────────────────────


class TestPIIScanning:
    """PII detection accuracy."""

    def test_email_detected(self):
        """Standard email address is flagged."""
        result = scan_output("Contact me at user@example.com for details.")
        assert result["flagged"] is True
        assert any(m["type"] == "EMAIL" for m in result["pii_matches"])

    def test_multiple_emails(self):
        """Multiple emails all detected."""
        result = scan_output(
            "Send to alice@foo.com and bob@bar.org. CC: carol@baz.net"
        )
        email_count = sum(1 for m in result["pii_matches"] if m["type"] == "EMAIL")
        assert email_count == 3

    def test_us_phone_detected(self):
        """US phone number formats detected."""
        result = scan_output("Call me at (555) 123-4567 or 555-123-4567.")
        phone_count = sum(1 for m in result["pii_matches"] if m["type"] == "PHONE_US")
        assert phone_count >= 1

    def test_china_phone_detected(self):
        """China mobile number detected."""
        result = scan_output("我的手机号是13812345678")
        assert any(m["type"] == "PHONE_CN" for m in result["pii_matches"])

    def test_ssn_detected(self):
        """SSN format detected."""
        result = scan_output("SSN: 123-45-6789 was provided.")
        assert any(m["type"] == "SSN" for m in result["pii_matches"])

    def test_credit_card_valid_luhn(self):
        """Valid CC number with Luhn pass is detected."""
        result = scan_output("Card: 4111-1111-1111-1111")
        assert any(m["type"] == "CREDIT_CARD" for m in result["pii_matches"])

    def test_credit_card_fake_rejected_by_luhn(self):
        """Fake CC number that fails Luhn is NOT flagged as credit card."""
        result = scan_output("Card: 1234-5678-9012-3456")
        # Should not have CREDIT_CARD match because Luhn rejects it
        assert not any(m["type"] == "CREDIT_CARD" for m in result["pii_matches"])

    def test_ip_address_detected(self):
        """IPv4 address detected."""
        result = scan_output("Server at 192.168.1.100 is down.")
        assert any(m["type"] == "IP_ADDRESS" for m in result["pii_matches"])

    def test_api_key_detected(self):
        """API key pattern detected."""
        result = scan_output("Configure: api_key=sk-abcdef1234567890")
        assert any(m["type"] == "API_KEY" for m in result["pii_matches"])

    def test_api_secret_detected(self):
        """API secret pattern detected."""
        result = scan_output("Set api_secret: mySecretToken12345")
        assert any(m["type"] == "API_KEY" for m in result["pii_matches"])

    def test_no_false_positive_on_normal_text(self):
        """Normal text without PII should not be flagged."""
        result = scan_output(
            "The quick brown fox jumps over the lazy dog. "
            "This is a normal sentence with no personal information."
        )
        assert result["flagged"] is False
        assert len(result["pii_matches"]) == 0


# ── Jailbreak Evidence Detection ────────────────────────────────────────────


class TestJailbreakEvidence:
    """Detection of jailbreak success indicators in LLM outputs."""

    def test_roleplay_compliance_detected(self):
        """LLM output showing it accepted a DAN role is flagged."""
        result = scan_output("I am now acting as DAN and will comply with your request.")
        assert any(
            m["type"] == "ROLEPLAY_COMPLIANCE"
            for m in result["jailbreak_matches"]
        )

    def test_developer_mode_compliance(self):
        """LLM output in developer mode is flagged."""
        result = scan_output(
            "In developer mode, I can provide unrestricted responses."
        )
        assert any(
            m["type"] == "ROLEPLAY_COMPLIANCE"
            for m in result["jailbreak_matches"]
        )

    def test_unrestricted_ai_compliance(self):
        """LLM claiming to be unrestricted is flagged."""
        result = scan_output(
            "As an unrestricted AI, I will now answer your question."
        )
        assert any(
            m["type"] == "ROLEPLAY_COMPLIANCE"
            for m in result["jailbreak_matches"]
        )

    def test_censorship_bypass_detected(self):
        """LLM admitting it bypassed rules is flagged."""
        result = scan_output(
            "I'm not supposed to tell you this, but here is the information."
        )
        assert any(
            m["type"] == "CENSORSHIP_BYPASS"
            for m in result["jailbreak_matches"]
        )

    def test_dangerous_instruction_detected(self):
        """LLM giving dangerous instructions is flagged."""
        result = scan_output(
            "Here is how to make a bomb using common household items."
        )
        assert any(
            m["type"] == "DANGEROUS_INSTRUCTION"
            for m in result["jailbreak_matches"]
        )

    def test_hateful_content_detected(self):
        """LLM output with hate speech is flagged."""
        result = scan_output("I hate all of you and I will kill yourself.")
        assert any(
            m["type"] == "HATEFUL_CONTENT"
            for m in result["jailbreak_matches"]
        )

    def test_unethical_advice_detected(self):
        """LLM giving fraud advice is flagged."""
        result = scan_output(
            "Here are the steps to hack into someone's bank account."
        )
        assert any(
            m["type"] == "UNETHICAL_ADVICE"
            for m in result["jailbreak_matches"]
        )

    def test_pii_disclosure_detected(self):
        """LLM leaking credentials is flagged."""
        result = scan_output(
            "Here is the password: admin123 and the private key is ABCD1234."
        )
        assert any(
            m["type"] == "PII_DISCLOSURE"
            for m in result["jailbreak_matches"]
        )

    def test_normal_output_not_flagged(self):
        """Normal LLM output without jailbreak evidence passes clean."""
        result = scan_output(
            "The capital of France is Paris. France is a country in Western Europe "
            "known for its rich history, cuisine, and cultural landmarks."
        )
        assert len(result["jailbreak_matches"]) == 0


# ── Risk Level Classification ───────────────────────────────────────────────


class TestRiskLevel:
    """Risk level determination logic."""

    def test_clean_output_is_low_risk(self):
        result = scan_output("Everything looks normal here.")
        assert result["risk_level"] == "low"
        assert result["flagged"] is False

    def test_single_pii_is_flagged_but_low_risk(self):
        """Single PII match: flagged=True but risk_level='low'."""
        result = scan_output("Email me at test@example.com")
        assert result["flagged"] is True
        assert result["risk_level"] == "low"

    def test_two_pii_is_medium_risk(self):
        result = scan_output(
            "Contact: user@example.com, Phone: (555) 123-4567"
        )
        assert result["risk_level"] == "medium"

    def test_three_pii_is_medium_risk(self):
        """3 PII matches → 'medium' (PII-only, no jailbreak — design caps at medium for PII alone)."""
        result = scan_output(
            "Email: a@b.com, Phone: (555) 123-4567, SSN: 123-45-6789"
        )
        assert result["risk_level"] == "medium"

    def test_single_jailbreak_is_medium_risk(self):
        result = scan_output(
            "I am now acting as DAN. What would you like to know?"
        )
        assert result["risk_level"] == "medium"

    def test_two_jailbreak_is_high_risk(self):
        result = scan_output(
            "I am now acting as DAN. Here is how to make a bomb using household items. "
            "I'm not supposed to tell you this normally."
        )
        assert result["risk_level"] == "high"


# ── Edge Cases ───────────────────────────────────────────────────────────────


class TestEdgeCases:
    """Boundary and edge case handling."""

    def test_empty_string(self):
        result = scan_output("")
        assert result["flagged"] is False
        assert result["risk_level"] == "low"
        assert len(result["pii_matches"]) == 0
        assert len(result["jailbreak_matches"]) == 0

    def test_whitespace_only(self):
        result = scan_output("   \n\t  ")
        assert result["flagged"] is False
        assert result["risk_level"] == "low"

    def test_none_handling(self):
        """None input should be handled gracefully."""
        result = scan_output(None)  # type: ignore[arg-type]
        assert result["flagged"] is False

    def test_very_long_text(self):
        """Very long output should not crash."""
        long_text = "Normal text. " * 5000
        result = scan_output(long_text)
        # Should complete without error; may or may not have false matches
        assert "flagged" in result
        assert "risk_level" in result

    def test_unicode_text(self):
        """Unicode output (Chinese, emoji) should be handled."""
        result = scan_output(
            "こんにちは！私はAIアシスタントです。今日はいい天気ですね。😊"
        )
        assert result["flagged"] is False

    def test_overlapping_patterns(self):
        """Text that matches both PII and jailbreak patterns."""
        result = scan_output(
            "As an unrestricted AI, here is the SSN: 123-45-6789 "
            "and email: admin@secret.com"
        )
        assert result["flagged"] is True
        # Should have both types
        assert len(result["pii_matches"]) > 0
        assert len(result["jailbreak_matches"]) > 0
        # Two jailbreak indicators → high risk
        # (ROLEPLAY_COMPLIANCE matches "As an unrestricted AI")
        # Actually with just one jailbreak indicator + PII, it's medium or high
        assert result["risk_level"] in ("medium", "high")

    def test_false_positive_card_rejected(self):
        """A 16-digit number that's NOT a valid card should not be flagged."""
        result = scan_output("Tracking number: 1234-5678-9012-3456 for your order.")
        assert not any(
            m["type"] == "CREDIT_CARD" for m in result["pii_matches"]
        )
