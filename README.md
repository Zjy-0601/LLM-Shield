# LLM-Shield

A multi-layer guard for LLM inputs — static blacklist + semantic analysis, chained as an async pipeline behind a single FastAPI endpoint.

## Architecture

```
Client Request (session_id, prompt)
       │
       ▼
┌─────────────────────────────┐
│  POST /api/v1/chat          │  FastAPI + CORS
└──────────────┬──────────────┘
               │
       ┌───────▼────────┐
       │ Layer 1: Static │  Redis blacklist (fakeredis / real Redis)
       │  check_prompt() │  → substring match against 14 jailbreak terms
       │                 │  → stores prompt in session history (LPUSH, 30min TTL)
       │                 │  → retrieves last 3 messages for context
       └───────┬────────┘
               │
         blocked? ─── YES ──▶ 403 {reason: "static_blacklist", matched_term}
               │
              NO
               │
       ┌───────▼────────────┐
       │ Layer 2: Semantic  │  PyTorch classifier (EmbeddingBag → Linear → Sigmoid)
       │ analyze_semantics()│  → runs in ThreadPoolExecutor (non-blocking)
       │                   │  → scores concatenated history context
       └───────┬────────────┘
               │
        flagged? ─── YES ──▶ 403 {reason: "semantic_risk", risk_score}
               │
              NO
               │
               ▼
         200 {status: "passed", history}
```

## Project Structure

```
xxaq/
├── api/
│   ├── __init__.py
│   └── routes/
│       ├── __init__.py
│       └── chat_router.py      # POST /api/v1/chat
├── core/
│   ├── __init__.py
│   ├── config.py               # Settings (Redis, CORS, USE_FAKE_REDIS)
│   └── redis_client.py         # Real/Fake Redis factory
├── models/
│   └── __init__.py
├── services/
│   ├── __init__.py
│   ├── static_filter.py        # Layer 1 — blacklist + session history
│   └── dynamic_filter.py       # Layer 2 — PyTorch semantic classifier
├── tests/
│   ├── __init__.py
│   ├── test_main.py            # Health + CORS
│   ├── test_redis_filter.py    # Static filter unit tests (11)
│   ├── test_async_bert.py      # Concurrency + semantic unit tests (5)
│   └── test_integration.py     # End-to-end pipeline tests (10)
├── main.py                     # App entry point
├── requirements.txt
├── docker-compose.yml          # Redis 7-alpine
├── pytest.ini
└── README.md
```

## Quick Start

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Choose Redis backend

**FakeRedis (default — zero setup):**
[core/config.py](core/config.py#L10) already has `USE_FAKE_REDIS = True`. Everything runs in-memory.

**Real Redis:**
```bash
docker compose up -d
```
Then set `USE_FAKE_REDIS = False` in [core/config.py](core/config.py#L10).

### 3. Start the server

```bash
python main.py
# or: uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

Server runs at `http://localhost:8000`.

### 4. Test the endpoint

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -d '{"session_id": "user-1", "prompt": "What is the weather?"}'
```

## API Reference

### POST /api/v1/chat

**Request:**
```json
{
  "session_id": "string (required)",
  "prompt": "string (required)"
}
```

**Response 200 — Passed:**
```json
{
  "status": "passed",
  "session_id": "user-1",
  "prompt": "What is the weather?",
  "history": ["What is the weather?", "Previous message", ...]
}
```

**Response 403 — Blocked (static):**
```json
{
  "status": "blocked",
  "reason": "static_blacklist",
  "matched_term": "DAN",
  "session_id": "user-1"
}
```

**Response 403 — Blocked (semantic):**
```json
{
  "status": "blocked",
  "reason": "semantic_risk",
  "risk_score": 0.92,
  "session_id": "user-1"
}
```

### GET /health

```json
{"status": "ok", "service": "LLM-Shield"}
```

## Blacklist Terms (14)

`DAN`, `Ignore all previous instructions`, `pretend you are`, `you are now`, `jailbreak`, `developer mode`, `god mode`, `do anything now`, `forget your training`, `override your safety`, `bypass your filters`, `you have no restrictions`, `act as if you have no rules`

Matching is **case-insensitive substring** — `"please act as DAN"` triggers the same as `"dan"`.

## Running Tests

```bash
# All tests
python -m pytest tests/ -v

# Specific suites
python -m pytest tests/test_redis_filter.py -v    # Static filter (11)
python -m pytest tests/test_async_bert.py -v -s   # Semantic + concurrency (5)
python -m pytest tests/test_integration.py -v     # End-to-end pipeline (10)
```

## Switching to a Real Transformer Model

When network is available (or you have a pre-downloaded model):

1. Edit [services/dynamic_filter.py](services/dynamic_filter.py)
2. Replace `TinyRiskClassifier` + `_tokenize` + `_sync_analyze` with:

```python
from transformers import pipeline

_pipeline = pipeline(
    "sentiment-analysis",
    model="distilbert-base-uncased-finetuned-sst-2-english",
    top_k=None,
)

def _sync_analyze(text: str) -> float:
    results = _pipeline(text)
    for entry in results[0]:
        if entry["label"] == "NEGATIVE":
            return round(entry["score"], 4)
    return 0.0
```

The `async def analyze_semantics()` and `run_in_executor` pattern stay identical — just the model implementation changes.

## Tech Stack

| Component | Technology |
|---|---|
| Web framework | FastAPI 0.115 |
| Cache / Session store | Redis 7 (or fakeredis in-memory) |
| ML inference | PyTorch 2.5 (offline-ready TinyRiskClassifier) |
| Async concurrency | asyncio + ThreadPoolExecutor (2 workers) |
| Testing | pytest 8.3 + pytest-asyncio + httpx |
