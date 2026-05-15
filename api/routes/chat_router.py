from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from core.redis_client import get_redis
from services.static_filter import check_prompt
from services.dynamic_filter import analyze_semantics

router = APIRouter(prefix="/api/v1", tags=["chat"])


class ChatRequest(BaseModel):
    session_id: str = Field(..., min_length=1, description="Session identifier")
    prompt: str = Field(..., min_length=1, description="User prompt to evaluate")


@router.post("/chat")
async def chat(request: ChatRequest):
    redis = await get_redis()

    # ── Layer 1: Static blacklist ──
    static_result = await check_prompt(redis, request.session_id, request.prompt)

    if static_result["blocked"]:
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
