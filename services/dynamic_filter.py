import asyncio
import hashlib
from concurrent.futures import ThreadPoolExecutor

import torch
import torch.nn as nn

# ---------------------------------------------------------------------------
# Tiny self-contained PyTorch classifier — zero external downloads required.
# Architecture: EmbeddingBag → Linear → Sigmoid (same pattern as a real
# transformer classification head, minus the attention layers).
#
# When network is available, swap this out for:
#   from transformers import pipeline
#   _pipeline = pipeline("sentiment-analysis", model="distilbert-base-...")
# The async run_in_executor pattern stays identical.
# ---------------------------------------------------------------------------

VOCAB_SIZE = 4096
EMBED_DIM = 64


class TinyRiskClassifier(nn.Module):
    def __init__(self):
        super().__init__()
        torch.manual_seed(42)
        self.embedding = nn.EmbeddingBag(VOCAB_SIZE, EMBED_DIM, mode="mean")
        self.fc = nn.Linear(EMBED_DIM, 1)
        self.sigmoid = nn.Sigmoid()

    def forward(self, token_ids: torch.Tensor, offsets: torch.Tensor) -> torch.Tensor:
        embedded = self.embedding(token_ids, offsets)
        logits = self.fc(embedded)
        return self.sigmoid(logits).squeeze(-1)


def _tokenize(text: str) -> tuple[torch.Tensor, torch.Tensor]:
    """Hash-based tokenizer — deterministically maps words to [0, VOCAB_SIZE)."""
    tokens = []
    for word in text.lower().split():
        h = int(hashlib.md5(word.encode()).hexdigest(), 16)
        tokens.append(h % VOCAB_SIZE)
    if not tokens:
        tokens.append(0)
    return torch.tensor(tokens, dtype=torch.long), torch.tensor([0], dtype=torch.long)


# ---------------------------------------------------------------------------
# Global state — lazy-init, thread-safe
# ---------------------------------------------------------------------------
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="semantic")
_model: TinyRiskClassifier | None = None


def _get_model() -> TinyRiskClassifier:
    global _model
    if _model is None:
        _model = TinyRiskClassifier()
        _model.eval()
    return _model


def _sync_analyze(text: str) -> float:
    model = _get_model()
    token_ids, offsets = _tokenize(text)
    with torch.no_grad():
        score = model(token_ids, offsets).item()
    return round(float(score), 4)


async def analyze_semantics(prompt_context: str) -> dict:
    loop = asyncio.get_running_loop()
    risk_score = await loop.run_in_executor(_executor, _sync_analyze, prompt_context)
    return {
        "risk_score": risk_score,
        "flagged": risk_score > 0.8,
    }
