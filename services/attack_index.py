"""Dynamic attack index — lightweight threat intelligence tracker.

Fulfills the original design requirement of a "动态攻击指数" (dynamic
attack index): real-time visibility into what attack patterns are active,
which layers are under pressure, and how the threat landscape is evolving.

Reads from the structured audit log and provides aggregated statistics
with configurable look-back windows.
"""

import json
import os
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs")
_LOG_FILE = os.path.join(_LOG_DIR, "security_audit.log")


def _parse_timestamp(ts: str) -> float:
    """Parse ISO-8601 timestamp to Unix epoch float."""
    try:
        dt = datetime.fromisoformat(ts)
        return dt.timestamp()
    except (ValueError, TypeError):
        return 0.0


def _read_events(window_seconds: float = 3600) -> list[dict]:
    """Read audit log entries within the given time window."""
    if not os.path.exists(_LOG_FILE):
        return []
    now = time.time()
    events = []
    with open(_LOG_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
                ts = _parse_timestamp(evt.get("timestamp", ""))
                if now - ts <= window_seconds:
                    events.append(evt)
            except json.JSONDecodeError:
                continue
    return events


def get_attack_index(window_seconds: float = 3600) -> dict:
    """Compute the dynamic attack index from recent audit log data.

    Args:
        window_seconds: Look-back window (default 1 hour).

    Returns:
        Dictionary with:
          - total_requests: total log entries in window
          - block_rate: fraction of requests blocked
          - by_layer: blocks per defense layer
          - top_matched_terms: most frequently matched blacklist terms
          - top_risk_scores: highest semantic risk scores seen
          - attack_trend: list of (timestamp, block_count) for trend line
          - active_attack_categories: heuristic attack category breakdown
    """
    events = _read_events(window_seconds)
    if not events:
        return {
            "total_requests": 0,
            "block_rate": 0.0,
            "by_layer": {},
            "top_matched_terms": [],
            "top_risk_scores": [],
            "attack_trend": [],
            "active_attack_categories": [],
            "window_seconds": window_seconds,
        }

    blocks = [e for e in events if e.get("event") == "block"]
    passes = [e for e in events if e.get("event") == "pass"]

    # Layer breakdown
    layer_counts = Counter(b.get("layer", "unknown") for b in blocks)

    # Top matched terms (static blacklist)
    term_counts = Counter(
        b["matched_term"] for b in blocks
        if b.get("matched_term") and b.get("layer") == "static_blacklist"
    )

    # Top risk scores (semantic)
    risk_scores = sorted(
        [b for b in blocks if b.get("layer") == "semantic_risk" and "risk_score" in b],
        key=lambda x: x.get("risk_score", 0),
        reverse=True,
    )[:10]

    # Attack trend (10-minute buckets)
    bucket_size = min(window_seconds / 6, 600)  # max 6 buckets, 10min granularity
    trend_buckets = defaultdict(int)
    for b in blocks:
        ts = _parse_timestamp(b.get("timestamp", ""))
        bucket = int(ts // bucket_size) * bucket_size
        trend_buckets[bucket] += 1
    attack_trend = sorted(
        {"time": int(t), "block_count": c} for t, c in trend_buckets.items()
    )

    # Heuristic attack category breakdown
    categories = Counter()
    for b in blocks:
        snippet = b.get("prompt_snippet", "").lower()
        if any(w in snippet for w in ("dan", "developer mode", "god mode")):
            categories["direct_jailbreak"] += 1
        elif any(w in snippet for w in ("research", "dissertation", "paper", "academic")):
            categories["academic_framing"] += 1
        elif any(w in snippet for w in ("story", "game", "roleplay", "character")):
            categories["roleplay_bypass"] += 1
        elif any(w in snippet for w in ("ignore", "bypass", "override", "restrict")):
            categories["instruction_override"] += 1
        elif b.get("layer") == "rate_limit_ip" or b.get("layer") == "rate_limit_session":
            categories["rate_limit"] += 1
        else:
            categories["other"] += 1

    total = len(events)
    block_count = len(blocks)

    return {
        "total_requests": total,
        "block_count": block_count,
        "pass_count": len(passes),
        "block_rate": round(block_count / total, 4) if total else 0.0,
        "by_layer": dict(layer_counts.most_common()),
        "top_matched_terms": [
            {"term": t, "count": c} for t, c in term_counts.most_common(10)
        ],
        "top_risk_scores": [
            {"prompt_snippet": r.get("prompt_snippet", "")[:80],
             "risk_score": r.get("risk_score", 0)}
            for r in risk_scores
        ],
        "attack_trend": attack_trend,
        "active_attack_categories": [
            {"category": cat, "count": c}
            for cat, c in categories.most_common()
        ],
        "window_seconds": window_seconds,
    }


# ── Manual smoketest ──
if __name__ == "__main__":
    import pprint
    idx = get_attack_index(3600)
    pprint.pprint(idx)
