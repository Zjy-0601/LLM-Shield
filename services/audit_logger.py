"""Structured JSON audit logging for blocked prompts.

Writes to stdout and ``logs/security_audit.log`` simultaneously.
"""

import json
import logging
import os
from datetime import datetime, timezone

LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs")
LOG_FILE = os.path.join(LOG_DIR, "security_audit.log")

_logger = None


def _get_logger() -> logging.Logger:
    global _logger
    if _logger is not None:
        return _logger

    os.makedirs(LOG_DIR, exist_ok=True)

    _logger = logging.getLogger("llm_shield.audit")
    _logger.setLevel(logging.INFO)
    _logger.propagate = False  # don't leak to root logger

    # File handler — append mode
    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setLevel(logging.INFO)
    fh.setFormatter(logging.Formatter("%(message)s"))
    _logger.addHandler(fh)

    # Stdout handler
    sh = logging.StreamHandler()
    sh.setLevel(logging.INFO)
    sh.setFormatter(logging.Formatter("%(message)s"))
    _logger.addHandler(sh)

    return _logger


def _emit(entry: dict) -> None:
    """Write a structured JSON entry to the audit log."""
    _get_logger().info(json.dumps(entry, ensure_ascii=False))


def log_block(
    session_id: str,
    layer: str,
    prompt_snippet: str = "",
    matched_term: str | None = None,
    risk_score: float | None = None,
) -> None:
    """Emit a structured JSON audit log entry for a blocked prompt.

    Args:
        session_id: The session that triggered the block.
        layer: ``"static_blacklist"``, ``"fuzzy_similarity"``, ``"semantic_risk"``,
               or ``"rate_limit"``.
        prompt_snippet: First 120 chars of the offending prompt.
        matched_term: The blacklist term that matched (static only).
        risk_score: The semantic risk score from the custom classifier.
    """
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": "block",
        "layer": layer,
        "session_id": session_id,
        "prompt_snippet": prompt_snippet[:120],
    }
    if matched_term is not None:
        entry["matched_term"] = matched_term
    if risk_score is not None:
        entry["risk_score"] = round(risk_score, 4)

    _emit(entry)


def log_pass(
    session_id: str,
    client_ip: str,
    prompt_snippet: str = "",
    risk_score: float | None = None,
) -> None:
    """Emit an audit log entry for a request that passed all defense layers.

    Logging successful passes is essential for post-incident forensics —
    without it, a successful bypass leaves no audit trail.
    """
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": "pass",
        "session_id": session_id,
        "client_ip": client_ip,
        "prompt_snippet": prompt_snippet[:120],
    }
    if risk_score is not None:
        entry["risk_score"] = round(risk_score, 4)

    _emit(entry)
