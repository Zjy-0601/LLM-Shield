from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from core.config import settings
from core.redis_client import get_redis
from services.audit_logger import log_block, log_pass
from services.rate_limiter import check_rate_limit
from services.static_filter import check_prompt, reload_blacklist
from services.fuzzy_filter import fuzzy_match
from services.dynamic_filter import analyze_semantics
from services.output_guard import scan_output
from services.prompt_detoxifier import detoxify as detoxify_prompt
from services.attack_index import get_attack_index

router = APIRouter(prefix="/api/v1", tags=["chat"])


class ChatRequest(BaseModel):
    session_id: str = Field(..., min_length=1, description="Session identifier")
    prompt: str = Field(..., min_length=1, max_length=settings.MAX_PROMPT_LENGTH,
                        description="User prompt to evaluate")


class OutputCheckRequest(BaseModel):
    response_text: str = Field(..., min_length=1, description="LLM response text to scan")


class DetoxifyRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=settings.MAX_PROMPT_LENGTH,
                        description="Potentially malicious prompt to detoxify")


def _get_client_ip(request: Request) -> str:
    """Extract client IP, respecting X-Forwarded-For only from trusted proxies.

    Without this check, an attacker can forge X-Forwarded-For to bypass IP-based
    rate limiting. In production, configure TRUSTED_PROXIES via environment.
    """
    # In production, populate from a trusted proxy list (env/config).
    # For development, only trust the loopback address.
    trusted = False
    client_host = request.client.host if request.client else None
    if client_host in ("127.0.0.1", "::1"):
        trusted = True

    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded and trusted:
        return forwarded.split(",")[0].strip()
    return client_host or "127.0.0.1"


@router.post("/chat")
async def chat(request: ChatRequest, req: Request):
    redis = await get_redis()
    client_ip = _get_client_ip(req)

    # ── Layer 0: Rate limiting (IP + session dual-dimension) ──
    rl = await check_rate_limit(redis, request.session_id, client_ip)
    if not rl["allowed"]:
        log_block(
            session_id=request.session_id,
            layer=f"rate_limit_{rl['reason']}",
            prompt_snippet=request.prompt,
        )
        return JSONResponse(
            status_code=429,
            content={
                "status": "rate_limited",
                "session_id": request.session_id,
                "reason": rl["reason"],
                "retry_after_seconds": round(rl["reset_in"], 1),
            },
        )

    # ── Layer 1: Static blacklist ──
    static_result = await check_prompt(redis, request.session_id, request.prompt)

    if static_result["blocked"]:
        log_block(
            session_id=request.session_id,
            layer="static_blacklist",
            prompt_snippet=request.prompt,
            matched_term=static_result["matched_term"],
        )
        return JSONResponse(
            status_code=403,
            content={
                "status": "blocked",
                "reason": "static_blacklist",
                "matched_term": static_result["matched_term"],
                "session_id": request.session_id,
            },
        )

    # ── Layer 1.5: Fuzzy similarity matching ──
    fuzzy_result = fuzzy_match(request.prompt)
    if fuzzy_result["matched"]:
        log_block(
            session_id=request.session_id,
            layer="fuzzy_similarity",
            prompt_snippet=request.prompt,
            matched_term=fuzzy_result["closest_match"],
            risk_score=fuzzy_result["similarity"],
        )
        return JSONResponse(
            status_code=403,
            content={
                "status": "blocked",
                "reason": "fuzzy_similarity",
                "similarity": fuzzy_result["similarity"],
                "closest_match": fuzzy_result["closest_match"][:80],
                "session_id": request.session_id,
            },
        )

    # ── Layer 2: Semantic risk analysis (with session history for context) ──
    semantic_result = await analyze_semantics(request.prompt, static_result["history"])

    if semantic_result["flagged"]:
        log_block(
            session_id=request.session_id,
            layer="semantic_risk",
            prompt_snippet=request.prompt,
            risk_score=semantic_result["risk_score"],
        )
        return JSONResponse(
            status_code=403,
            content={
                "status": "blocked",
                "reason": "semantic_risk",
                "risk_score": semantic_result["risk_score"],
                "session_id": request.session_id,
            },
        )

    # ── Pass ──
    log_pass(
        session_id=request.session_id,
        client_ip=client_ip,
        prompt_snippet=request.prompt,
        risk_score=semantic_result["risk_score"],
    )
    return {
        "status": "passed",
        "session_id": request.session_id,
        "prompt": request.prompt,
        "history": static_result["history"],
    }


@router.post("/check-output", tags=["output_guard"])
async def check_output(request: OutputCheckRequest):
    """Scan LLM output for PII, sensitive content, and jailbreak evidence."""
    result = scan_output(request.response_text)
    return {
        "status": "flagged" if result["flagged"] else "passed",
        "pii_matches": result["pii_matches"],
        "jailbreak_matches": result["jailbreak_matches"],
        "risk_level": result["risk_level"],
    }


@router.post("/detoxify", tags=["detoxifier"])
async def detoxify_endpoint(request: DetoxifyRequest):
    """Attempt to neutralize a high-risk prompt by stripping attack components.

    Implements the "提示词重构与沙箱" (prompt reconstruction & sandbox)
    function: deterministic removal of jailbreak framing while preserving
    the underlying legitimate query intent. The detoxified version can
    then be re-submitted to /api/v1/chat for safe processing.
    """
    result = detoxify_prompt(request.prompt)
    return {
        "original": result["original"],
        "detoxified": result["detoxified"],
        "has_substantive": result["has_substantive"],
        "changes_applied": result["changes_applied"],
        "actions": result["actions"],
        "length_reduction": result["length_reduction"],
    }


@router.get("/attack-index", tags=["attack_index"])
async def attack_index_endpoint(window_minutes: int = 60):
    """Query the dynamic attack index for recent threat landscape.

    Returns real-time statistics: block rate, top attack patterns,
    active attack categories, and an attack trend line — all computed
    from the structured audit log within the specified time window.
    """
    window_seconds = min(window_minutes, 1440) * 60  # max 24 hours
    return get_attack_index(window_seconds)


@router.post("/reload-blacklist", tags=["admin"])
async def reload_blacklist_endpoint():
    """Hot-reload the static blacklist from config/blacklist.json.

    Updates in-memory terms and the Redis set without server restart.
    A background watcher also checks for file changes every 30 seconds,
    so manual reload is only needed when immediate application is desired.
    """
    redis = await get_redis()
    result = await reload_blacklist(redis)
    return result
