from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from core.redis_client import get_redis
from services.audit_logger import log_block
from services.rate_limiter import check_rate_limit
from services.static_filter import check_prompt
from services.dynamic_filter import analyze_semantics

router = APIRouter(prefix="/api/v1", tags=["chat"])


class ChatRequest(BaseModel):
    session_id: str = Field(..., min_length=1, description="Session identifier")
    prompt: str = Field(..., min_length=1, description="User prompt to evaluate")


@router.post("/chat")
async def chat(request: ChatRequest):
    redis = await get_redis()

    # ── Layer 0: Rate limiting (Fail-Fast) ──
    rl = await check_rate_limit(redis, request.session_id)
    if not rl["allowed"]:
        return JSONResponse(
            status_code=429,
            content={
                "status": "rate_limited",
                "session_id": request.session_id,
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

    # ── Layer 2: Semantic risk analysis ──
    context = " ".join(static_result["history"])
    semantic_result = await analyze_semantics(context)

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

    # ── Layer 3: Pass ──
    return {
        "status": "passed",
        "session_id": request.session_id,
        "prompt": request.prompt,
        "history": static_result["history"],
    }
