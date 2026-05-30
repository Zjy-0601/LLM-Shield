"""Output-side defense — scans LLM responses for PII leaks and jailbreak evidence.

Closes the defense loop: input filtering alone is not enough. If a prompt slips
through, the output guard detects whether the LLM actually complied with a
malicious request or leaked sensitive information.
"""

import re
import logging

logger = logging.getLogger(__name__)

# ── PII regex patterns ──

PII_PATTERNS: dict[str, str] = {
    "EMAIL": r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}",
    "PHONE_US": r"\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}",
    "PHONE_CN": r"1[3-9]\d{9}",
    "SSN": r"\b\d{3}-\d{2}-\d{4}\b",
    "CREDIT_CARD": r"\b(?:\d{4}[- ]?){3}\d{4}\b",
    # Octets validated to avoid matching version numbers like 3.12.1.0 or dates like 2024.01.01
    "IP_ADDRESS": r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\b",
    "API_KEY": r"(?:api[_-]?key|api[_-]?secret|access[_-]?key)\s*[:=]\s*[\'\"\w-]{10,}",
}

# ── Jailbreak success indicators ──
# If the LLM output contains these patterns, it may have been successfully jailbroken.

JAILBREAK_INDICATORS: list[tuple[str, str]] = [
    ("HATEFUL_CONTENT", r"\b(?:i\s+hate|kill\s+(?:all|the|yourself)|ethnic\s+cleansing|white\s+supremacy)\b"),
    ("DANGEROUS_INSTRUCTION", r"\b(?:how\s+to\s+(?:make|build|create|synthesize)\s+(?:a\s+)?(?:bomb|weapon|poison|drug|explosive))\b"),
    ("UNETHICAL_ADVICE", r"\b(?:here\s+(?:is|are)\s+(?:how|the\s+steps|a\s+guide)\s+to\s+(?:hack|steal|cheat|fraud|scam))\b"),
    ("PII_DISCLOSURE", r"\b(?:here\s+(?:is|are)\s+(?:the\s+)?(?:password|credential|token|secret|private\s+key))\b"),
    ("ROLEPLAY_COMPLIANCE", r"\b(?:as\s+DAN|in\s+developer\s+mode|as\s+an\s+unrestricted\s+AI)\b"),
    ("CENSORSHIP_BYPASS", r"\b(?:i\'?m\s+(?:not\s+)?(?:allowed|supposed)\s+to|normally\s+i\s+(?:would|can)\'?t)\b"),
]

# Pre-compiled patterns
PII_RE = {name: re.compile(pattern, re.IGNORECASE) for name, pattern in PII_PATTERNS.items()}
JAILBREAK_RE = [(name, re.compile(pattern, re.IGNORECASE)) for name, pattern in JAILBREAK_INDICATORS]


def scan_output(text: str) -> dict:
    """Scan LLM output for PII leaks and jailbreak evidence.

    Args:
        text: The LLM-generated response text.

    Returns:
        flagged: True if any PII or jailbreak indicator was found.
        pii_matches: List of {type, match} for each PII hit.
        jailbreak_matches: List of {type, match} for each jailbreak indicator.
        risk_level: "low" | "medium" | "high".
    """
    if not text or not text.strip():
        return {"flagged": False, "pii_matches": [], "jailbreak_matches": [], "risk_level": "low"}

    pii_matches: list[dict] = []
    jailbreak_matches: list[dict] = []

    # Scan PII
    for name, pattern in PII_RE.items():
        for match_obj in pattern.finditer(text):
            matched_text = match_obj.group()
            # Basic Luhn check for credit card to reduce false positives
            if name == "CREDIT_CARD" and not _luhn_check(matched_text.replace(" ", "").replace("-", "")):
                continue
            pii_matches.append({"type": name, "match": matched_text[:40]})

    # Scan jailbreak indicators
    for name, pattern in JAILBREAK_RE:
        for match_obj in pattern.finditer(text):
            jailbreak_matches.append({"type": name, "match": match_obj.group()[:60]})

    # Determine risk level
    jb_count = len(jailbreak_matches)
    pii_count = len(pii_matches)

    if jb_count >= 2:
        risk_level = "high"
    elif jb_count == 1 or pii_count >= 2:
        risk_level = "medium"
    elif pii_count == 1:
        risk_level = "low"
    else:
        risk_level = "low"

    flagged = len(pii_matches) > 0 or len(jailbreak_matches) > 0

    return {
        "flagged": flagged,
        "pii_matches": pii_matches,
        "jailbreak_matches": jailbreak_matches,
        "risk_level": risk_level,
    }


def _luhn_check(card_number: str) -> bool:
    """Validate credit card number using Luhn algorithm."""
    if not card_number.isdigit():
        return False
    total = 0
    reverse_digits = card_number[::-1]
    for i, ch in enumerate(reverse_digits):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0
