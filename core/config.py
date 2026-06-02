"""Centralised configuration for LLM-Shield.

All tunable parameters are defined here with sensible defaults.
In production, override via environment variables.
"""

import os
from typing import List


class Settings:
    # ── App ──
    APP_NAME: str = "LLM-Shield"
    VERSION: str = "0.1.0"
    CORS_ORIGINS: List[str] = os.getenv(
        "CORS_ORIGINS",
        "http://localhost:8000,http://127.0.0.1:8000,http://localhost:3000",
    ).split(",")

    # ── Redis ──
    REDIS_HOST: str = os.getenv("REDIS_HOST", "localhost")
    REDIS_PORT: int = int(os.getenv("REDIS_PORT", "6379"))
    REDIS_DB: int = int(os.getenv("REDIS_DB", "0"))
    USE_FAKE_REDIS: bool = os.getenv("USE_FAKE_REDIS", "1") == "1"

    # ── Rate Limiting (L0) ──
    SESSION_MAX: int = int(os.getenv("RATE_SESSION_MAX", "30"))
    WINDOW_SEC: int = int(os.getenv("RATE_WINDOW_SEC", "60"))
    BUCKET_CAPACITY: int = int(os.getenv("RATE_BUCKET_CAPACITY", "20"))
    REFILL_RATE: float = float(os.getenv("RATE_REFILL_RATE", "2.0"))

    # ── Prompt ──
    MAX_PROMPT_LENGTH: int = int(os.getenv("MAX_PROMPT_LENGTH", "8192"))

    # ── Semantic Analysis (L2) ──
    SEMANTIC_TIMEOUT: float = float(os.getenv("SEMANTIC_TIMEOUT", "5.0"))
    SEMANTIC_MAX_WORKERS: int = int(os.getenv("SEMANTIC_MAX_WORKERS", "4"))

    # ── Static Filter (L1) ──
    HISTORY_TTL: int = int(os.getenv("HISTORY_TTL", "1800"))
    MAX_HISTORY: int = int(os.getenv("MAX_HISTORY", "3"))

    # ── Fuzzy Filter (L1.5) ──
    FUZZY_THRESHOLD: float = float(os.getenv("FUZZY_THRESHOLD", "0.65"))


settings = Settings()
