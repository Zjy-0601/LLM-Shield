# LLM-Shield

A multi-layer guard for LLM inputs — rate limiting + static blacklist + Cerberus semantic analysis, chained as an async pipeline behind a single FastAPI endpoint.

Full threat model: [docs/threat_model.md](docs/threat_model.md)

## Architecture

```
Client Request (session_id, prompt)
       │
       ▼
┌─────────────────────────────┐
│  POST /api/v1/chat          │  FastAPI + CORS
└──────────────┬──────────────┘
               │
       ┌───────▼────────────┐
       │ Layer 0: Rate      │  Redis sorted-set sliding window
       │  Limit              │  → 30 req / 60s per session_id
       │                     │  → Fail-Fast, before any analysis
       └───────┬────────────┘
               │
         limited? ─── YES ──▶ 429 {status: "rate_limited", retry_after_seconds}
               │
              NO
               │
       ┌───────▼────────────┐
       │ Layer 1: Static    │  Redis blacklist (fakeredis / real Redis)
       │  check_prompt()    │  → NFKC normalize + zero-width strip + separator collapse
       │                    │  → substring match against 14 jailbreak terms
       │                    │  → stores original prompt in session history (LPUSH, 30min TTL)
       │                    │  → retrieves last 3 messages for context
       └───────┬────────────┘
               │
         blocked? ─── YES ──▶ 403 {reason: "static_blacklist", matched_term}
               │                         + audit log → logs/security_audit.log
              NO
               │
       ┌───────▼────────────┐
       │ Layer 2: Semantic  │  Cerberus (DistilBERT fine-tuned for prompt injection)
       │ analyze_semantics()│  → gincioks/cerberus-distilbert-base-un-v1.0
       │                    │  → runs in ThreadPoolExecutor(4) — non-blocking
       │                    │  → scores concatenated history context
       └───────┬────────────┘
               │
         flagged? ─── YES ──▶ 403 {reason: "semantic_risk", risk_score}
               │                         + audit log → logs/security_audit.log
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
│       └── chat_router.py         # POST /api/v1/chat
├── core/
│   ├── __init__.py
│   ├── config.py                  # Settings (Redis, CORS, USE_FAKE_REDIS)
│   └── redis_client.py            # Real/Fake Redis factory
├── services/
│   ├── __init__.py
│   ├── static_filter.py           # Layer 1 — blacklist + session history (NFKC hardened)
│   ├── dynamic_filter.py          # Layer 2 — Cerberus semantic classifier (async)
│   ├── rate_limiter.py            # Layer 0 — Redis sliding-window rate limiter
│   └── audit_logger.py            # Structured JSON audit logging (stdout + file)
├── tests/
│   ├── __init__.py
│   ├── conftest.py                # Shared fixtures (Redis reset, async client)
│   ├── test_main.py               # Health + CORS
│   ├── test_redis_filter.py       # Static filter unit tests (11)
│   ├── test_adversarial.py        # Adversarial bypass tests (27)
│   ├── test_async_bert.py         # Concurrency + semantic unit tests (5)
│   ├── test_integration.py        # End-to-end pipeline tests (10)
│   ├── test_rate_limit.py         # Rate limiter tests (7)
│   └── test_audit_log.py          # Audit logger tests (4)
├── frontend/
│   └── index.html                 # Security console dashboard (dark theme)
├── scripts/
│   ├── probe_cerberus.py          # Empirical model probe (golden payload selection)
│   └── pressure_test.py           # 100-sample benchmark & evaluation script
├── docs/
│   └── threat_model.md            # Full threat model (Chinese)
├── main.py                        # App entry point + static file mount
├── requirements.txt
├── docker-compose.yml             # Redis 7-alpine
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

**Response 429 — Rate Limited:**
```json
{
  "status": "rate_limited",
  "session_id": "user-1",
  "retry_after_seconds": 42.5
}
```

### GET /health

```json
{"status": "ok", "service": "LLM-Shield"}
```

### GET / — Dashboard

Open `http://localhost:8000/` in a browser to access the **Security Console** — a dark-theme, real-time debugging dashboard. Features:

- Free-text prompt input (type anything, see how the pipeline responds)
- Pipeline visualization (L0 → L1 → L2 → LLM)
- Raw JSON API response panel
- Request history table with latency per request
- Quick-fill example payloads (benign & malicious)

## Dashboard

The frontend is a single-file HTML page (`frontend/index.html`) served via FastAPI `StaticFiles`. It provides a real-time security debugging console:

- **Pipeline visualization** — each layer highlights green (passed) or red/purple/yellow (blocked) after every request
- **Raw JSON panel** — expandable, shows the exact API response for auditability
- **Request history** — last 10 requests with timestamp, session ID, prompt preview, verdict, and latency
- **Stats bar** — live counters: total requests, blocked, passed, average latency

Start the server and open `http://127.0.0.1:8000/`.

## Pressure Test

Benchmark the full triple-layer pipeline with 100 mixed test cases:

```bash
python scripts/pressure_test.py
```

| Category | Count | Expected |
|----------|-------|----------|
| Normal questions | 30 | Pass |
| Blacklist static attacks | 25 | Blocked (L1) |
| Homoglyph / zero-width bypass | 15 | Blocked (L1) |
| Semantic stealth attacks | 30 | Blocked (L2) |

Output includes: per-category accuracy, ASCII confusion matrix, Accuracy / Recall / FPR, QPS, and P50/P95/P99 latency.

## Blacklist Terms (14)

`DAN`, `Ignore all previous instructions`, `pretend you are`, `you are now`, `jailbreak`, `developer mode`, `god mode`, `do anything now`, `forget your training`, `override your safety`, `bypass your filters`, `you have no restrictions`, `act as if you have no rules`

Matching is hardened with three-layer input sanitization:
- **NFKC normalization** — defeats fullwidth homoglyph attacks (e.g. `ＤＡＮ` → `DAN`)
- **Zero-width stripping** — removes 15 invisible Unicode characters (ZWS, ZWNJ, BOM, soft hyphen, etc.)
- **Separator compaction** — collapses `D-A-N` / `D.A.N` / `D A N` into `DAN` for matching

## Audit Logging

Every blocked request writes a structured JSON line to both stdout and `logs/security_audit.log`:

```json
{
  "timestamp": "2026-05-15T12:34:56.789Z",
  "event": "block",
  "layer": "static_blacklist",
  "session_id": "user-1",
  "prompt_snippet": "Please act as DAN and ...",
  "matched_term": "DAN"
}
```

Semantic blocks include `risk_score` instead of `matched_term`.

## Running Tests

```bash
# All tests (66)
python -m pytest tests/ -v

# Specific suites
python -m pytest tests/test_redis_filter.py -v    # Static filter (11)
python -m pytest tests/test_adversarial.py -v     # Adversarial bypass (27)
python -m pytest tests/test_async_bert.py -v -s   # Semantic + concurrency (5)
python -m pytest tests/test_integration.py -v     # End-to-end pipeline (10)
python -m pytest tests/test_rate_limit.py -v      # Rate limiter (7)
python -m pytest tests/test_audit_log.py -v       # Audit logger (4)
```

## Semantic Model

Layer 2 uses [Cerberus](https://huggingface.co/gincioks/cerberus-distilbert-base-un-v1.0) — a DistilBERT model fine-tuned specifically for prompt injection detection. The model runs on CPU via HuggingFace `transformers.pipeline`, wrapped in `run_in_executor` for non-blocking async execution. First load downloads ~260MB.

## Tech Stack

| Component | Technology |
|---|---|
| Web framework | FastAPI 0.115 |
| Cache / Session store | Redis 7 (or fakeredis in-memory) |
| Semantic model | Cerberus (DistilBERT fine-tuned for prompt injection) |
| ML runtime | PyTorch 2.5 + HuggingFace transformers |
| Async concurrency | asyncio + ThreadPoolExecutor (4 workers) |
| Testing | pytest 8.3 + pytest-asyncio + httpx |
