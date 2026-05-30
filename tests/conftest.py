import logging
import os

import pytest
from httpx import ASGITransport, AsyncClient

from main import app

_logger = logging.getLogger(__name__)

# Check once whether the semantic model is compatible with the current tokenizer
_semantic_skip_reason: str | None = None


def _check_semantic_compatibility() -> str | None:
    """Check if the semantic model can be loaded with current tokenizer version.

    Returns None if compatible, or a skip reason string if not.
    """
    global _semantic_skip_reason
    if _semantic_skip_reason is not None:
        return _semantic_skip_reason

    from training.tokenizer import TOKENIZER_VERSION, load_vocab

    vocab_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "training", "tokenizer_vocab.json",
    )

    if not os.path.exists(vocab_path):
        _semantic_skip_reason = (
            "Vocabulary file not found. Run: python -m training.train_model"
        )
        return _semantic_skip_reason

    try:
        vocab = load_vocab(vocab_path)
        vocab_version = vocab.get("_tokenizer_version", 1)
        if vocab_version < TOKENIZER_VERSION:
            _semantic_skip_reason = (
                f"Vocabulary is tokenizer v{vocab_version}, "
                f"need v{TOKENIZER_VERSION}. Run: python -m training.train_model"
            )
            return _semantic_skip_reason
    except Exception as e:
        _semantic_skip_reason = f"Failed to load vocab: {e}"
        return _semantic_skip_reason

    return None  # Compatible


@pytest.fixture
def requires_semantic():
    """Skip test if semantic model is not compatible with current tokenizer."""
    reason = _check_semantic_compatibility()
    if reason:
        pytest.skip(reason)


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
async def redis():
    """Shared FakeRedis instance for unit tests that need a Redis connection."""
    import fakeredis.aioredis
    r = fakeredis.aioredis.FakeRedis()
    yield r
    await r.flushall()
    await r.aclose()


@pytest.fixture(autouse=True)
async def _reset_redis_singleton():
    import core.redis_client as rc

    rc._redis = None
    yield
    if rc._redis is not None:
        try:
            await rc._redis.flushall()
        except Exception:
            _logger.warning("Failed to flush Redis during test teardown", exc_info=True)
        try:
            await rc._redis.aclose()
        except Exception:
            _logger.warning("Failed to close Redis during test teardown", exc_info=True)
        rc._redis = None
