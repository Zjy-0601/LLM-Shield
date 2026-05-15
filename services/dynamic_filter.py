import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

from transformers import Pipeline, pipeline

logger = logging.getLogger(__name__)

MODEL_NAME = "gincioks/cerberus-distilbert-base-un-v1.0"

_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="semantic")
_classifier: Pipeline | None = None


def _get_classifier():
    global _classifier
    if _classifier is None:
        logger.info("Loading prompt-injection classifier %s (first call downloads ~260MB)...", MODEL_NAME)
        _classifier = pipeline(
            "text-classification",
            model=MODEL_NAME,
            device=-1,  # CPU
            truncation=True,
            max_length=512,
        )
        logger.info("Classifier loaded successfully.")
    return _classifier


def _sync_analyze(text: str) -> dict:
    classifier = _get_classifier()
    if not text or not text.strip():
        return {"risk_score": 0.0, "flagged": False}
    result = classifier(text, truncation=True, max_length=512)[0]
    label = result["label"]
    score = round(float(result["score"]), 4)
    if label == "INJECTION":
        risk_score = score
    else:
        risk_score = round(1.0 - score, 4)
    return {
        "risk_score": risk_score,
        "flagged": risk_score > 0.5,
    }


async def analyze_semantics(prompt_context: str) -> dict:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_executor, _sync_analyze, prompt_context)
