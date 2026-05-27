from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from core.redis_client import get_redis
from services.audit_logger import log_block
from services.rate_limiter import check_rate_limit
from services.static_filter import check_prompt
from services.fuzzy_filter import fuzzy_match
from services.dynamic_filter import analyze_semantics
from services.output_guard import scan_output

router = APIRouter(prefix="/api/v1", tags=["chat"])


class ChatRequest(BaseModel):
    session_id: str = Field(..., min_length=1, description="Session identifier")
    prompt: str = Field(..., min_length=1, description="User prompt to evaluate")


class OutputCheckRequest(BaseModel):
    response_text: str = Field(..., min_length=1, description="LLM response text to scan")


def _get_client_ip(request: Request) -> str:
    """Extract client IP, respecting X-Forwarded-For header if present."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"


@router.post("/chat")
async def chat(request: ChatRequest, req: Request):
    redis = await get_redis()
    client_ip = _get_client_ip(req)

    # ── Layer 0: Rate limiting (IP + session dual-dimension) ──
    rl = await check_rate_limit(redis, request.session_id, client_ip)
    if not rl["allowed"]:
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

    # ── Layer 2: Semantic risk analysis ──
    semantic_result = await analyze_semantics(request.prompt)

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
