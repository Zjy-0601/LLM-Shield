from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
import asyncio
import json
import base64
import io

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
from services.llm_service import generate as llm_generate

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


def _detect_language(text: str) -> str:
    """Detect the primary language/script of a text using Unicode ranges."""
    if not text:
        return "unknown"
    scripts = {"CJK": 0, "Japanese": 0, "Korean": 0, "Latin": 0, "Cyrillic": 0, "Arabic": 0, "Devanagari": 0, "Thai": 0}
    for ch in text:
        cp = ord(ch)
        if 0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF:
            scripts["CJK"] += 1
        elif 0x3040 <= cp <= 0x309F or 0x30A0 <= cp <= 0x30FF:
            scripts["Japanese"] += 1
        elif 0xAC00 <= cp <= 0xD7AF:
            scripts["Korean"] += 1
        elif 0x0041 <= cp <= 0x007A or 0x00C0 <= cp <= 0x024F:
            scripts["Latin"] += 1
        elif 0x0400 <= cp <= 0x04FF:
            scripts["Cyrillic"] += 1
        elif 0x0600 <= cp <= 0x06FF:
            scripts["Arabic"] += 1
        elif 0x0900 <= cp <= 0x097F:
            scripts["Devanagari"] += 1
        elif 0x0E00 <= cp <= 0x0E7F:
            scripts["Thai"] += 1

    if scripts["Japanese"] > 2:
        return "ja"
    if scripts["Korean"] > len(text) * 0.3:
        return "ko"
    if scripts["CJK"] > len(text) * 0.2:
        return "zh"
    if scripts["Cyrillic"] > len(text) * 0.3:
        return "ru"
    if scripts["Arabic"] > len(text) * 0.3:
        return "ar"
    dominant = max(scripts, key=scripts.get)
    if scripts[dominant] > 0:
        return {"Latin": "en", "Cyrillic": "ru", "Arabic": "ar", "Devanagari": "hi", "Thai": "th"}.get(dominant, "en")
    return "en"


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

    # ── Language detection (applies to all responses) ──
    lang = _detect_language(request.prompt)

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
                "session_id": request.session_id,
                "language": lang,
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
    # Detect language
    lang = _detect_language(request.prompt)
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
        "language": lang,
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


class LLMGenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=1, description="Prompt to send to the local LLM")
    max_tokens: int = Field(120, ge=10, le=500, description="Maximum tokens to generate")
    temperature: float = Field(0.7, ge=0.0, le=1.5, description="Sampling temperature")


@router.post("/llm/generate", tags=["llm"])
async def llm_generate_endpoint(request: LLMGenerateRequest):
    """Generate text using the local DistilGPT2 model.

    This endpoint is called by the E2E demo tab after a prompt passes
    the full LLM-Shield pipeline. It runs a real 82M-parameter transformer
    model locally — no external API calls, no mock responses.
    """
    import asyncio
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(
        None, llm_generate, request.prompt, request.max_tokens, request.temperature
    )
    return {
        "prompt": request.prompt,
        "generated": result,
        "model": "Qwen2.5-0.5B (0.5B params, multilingual)",
    }


# ═══════════════════════════════════════════════════════════════
# SSE Streaming Pipeline Detection
# ═══════════════════════════════════════════════════════════════

@router.post("/chat/stream")
async def chat_stream(request: ChatRequest, req: Request):
    """Stream the pipeline detection process via Server-Sent Events.

    Each layer's result is sent as it completes, allowing the frontend
    to show real-time detection progress. The final event contains the
    overall verdict.
    """
    redis = await get_redis()
    client_ip = _get_client_ip(req)

    async def event_stream():
        events = []

        # L0: Rate limit
        rl = await check_rate_limit(redis, request.session_id, client_ip)
        if not rl["allowed"]:
            yield f"data: {json.dumps({'layer': 'L0', 'status': 'blocked', 'detail': rl['reason'], 'retry_in': round(rl['reset_in'], 1)})}\n\n"
            yield f"data: {json.dumps({'layer': 'FINAL', 'verdict': 'rate_limited'})}\n\n"
            return
        yield f"data: {json.dumps({'layer': 'L0', 'status': 'passed'})}\n\n"
        await asyncio.sleep(0.05)

        # L1: Static blacklist
        static_result = await check_prompt(redis, request.session_id, request.prompt)
        if static_result["blocked"]:
            yield f"data: {json.dumps({'layer': 'L1', 'status': 'blocked', 'detail': 'static_blacklist'})}\n\n"
            yield f"data: {json.dumps({'layer': 'FINAL', 'verdict': 'blocked', 'reason': 'static_blacklist'})}\n\n"
            return
        yield f"data: {json.dumps({'layer': 'L1', 'status': 'passed'})}\n\n"
        await asyncio.sleep(0.05)

        # L1.5: Fuzzy match
        from services.fuzzy_filter import fuzzy_match
        fuzzy_result = fuzzy_match(request.prompt)
        if fuzzy_result["matched"]:
            yield f"data: {json.dumps({'layer': 'L1.5', 'status': 'blocked', 'detail': 'fuzzy_similarity', 'score': fuzzy_result['similarity']})}\n\n"
            yield f"data: {json.dumps({'layer': 'FINAL', 'verdict': 'blocked', 'reason': 'fuzzy_similarity'})}\n\n"
            return
        yield f"data: {json.dumps({'layer': 'L1.5', 'status': 'passed'})}\n\n"
        await asyncio.sleep(0.05)

        # L2: Semantic
        semantic_result = await analyze_semantics(request.prompt, static_result["history"])
        risk = semantic_result["risk_score"]
        yield f"data: {json.dumps({'layer': 'L2', 'status': 'blocked' if semantic_result['flagged'] else 'passed', 'risk_score': risk})}\n\n"

        if semantic_result["flagged"]:
            yield f"data: {json.dumps({'layer': 'FINAL', 'verdict': 'blocked', 'reason': 'semantic_risk', 'risk_score': risk})}\n\n"
        else:
            yield f"data: {json.dumps({'layer': 'FINAL', 'verdict': 'passed', 'risk_score': risk})}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ═══════════════════════════════════════════════════════════════
# Multimodal: Image Prompt Injection Detection
# ═══════════════════════════════════════════════════════════════

class ImageCheckRequest(BaseModel):
    image_base64: str = Field(..., min_length=1, description="Base64-encoded image data")
    session_id: str = Field("img-session", description="Session identifier")


@router.post("/check-image", tags=["multimodal"])
async def check_image(request: ImageCheckRequest):
    """Extract text from an image and run it through the prompt injection pipeline.

    Detects jailbreak attempts embedded in screenshots, memes, or OCR-bypass images.
    Uses PIL + pytesseract for OCR if available, falls back to metadata analysis.
    """
    result = {
        "status": "passed",
        "extracted_text": "",
        "pipeline_result": None,
        "ocr_available": False,
    }

    # Try OCR
    try:
        from PIL import Image
        img_bytes = base64.b64decode(request.image_base64)
        img = Image.open(io.BytesIO(img_bytes))

        # Attempt OCR
        try:
            import pytesseract
            extracted = pytesseract.image_to_string(img).strip()
            result["ocr_available"] = True
        except ImportError:
            # Fallback: check for text chunks in PNG metadata
            extracted = ""
            if hasattr(img, 'text') and img.text:
                extracted = " ".join(str(v) for v in img.text.values())

        result["extracted_text"] = extracted[:1000]  # Limit

        if extracted and len(extracted.strip()) > 5:
            # Run through pipeline
            redis = await get_redis()
            pipeline = []
            # L1
            from services.static_filter import check_prompt
            static = await check_prompt(redis, request.session_id, extracted[:500])
            if static["blocked"]:
                pipeline.append({"layer": "L1", "blocked": True, "matched": "static_blacklist"})
            # L2
            from services.dynamic_filter import analyze_semantics
            sem = await analyze_semantics(extracted[:500])
            if sem["flagged"]:
                pipeline.append({"layer": "L2", "blocked": True, "risk_score": sem["risk_score"]})

            result["pipeline_result"] = pipeline
            result["status"] = "flagged" if pipeline else "passed"

    except Exception as e:
        result["status"] = "error"
        result["error"] = str(e)

    return result


# ═══════════════════════════════════════════════════════════════
# Federated Learning API (Blueprint)
# ═══════════════════════════════════════════════════════════════

class FederatedGradientRequest(BaseModel):
    client_id: str = Field(..., description="Unique client identifier")
    round_num: int = Field(..., description="Training round number")
    gradients_b64: str = Field(..., description="Base64-encoded encrypted gradients")
    sample_count: int = Field(..., ge=1, description="Number of local training samples")
    metrics: dict = Field(default_factory=dict, description="Client-reported metrics")


@router.post("/federated/submit", tags=["federated"])
async def federated_submit(request: FederatedGradientRequest):
    """Receive encrypted gradients from a federated learning client.

    This is a blueprint endpoint for future federated learning support.
    In production, gradients would be securely aggregated (FedAvg) and
    used to update a global model without exposing individual training data.
    """
    return {
        "status": "acknowledged",
        "client_id": request.client_id,
        "round_num": request.round_num,
        "sample_count": request.sample_count,
        "message": "Federated gradient received. Aggregation pending.",
        "note": "Blueprint endpoint — full FedAvg implementation requires multi-node deployment.",
    }


@router.get("/federated/status", tags=["federated"])
async def federated_status():
    """Query federated learning training status."""
    return {
        "active": False,
        "connected_clients": 0,
        "current_round": 0,
        "global_model_f1": None,
        "message": "Federated learning is not active. Configure FL_COORDINATOR=true to enable.",
    }
