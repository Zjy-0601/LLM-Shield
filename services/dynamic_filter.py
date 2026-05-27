import asyncio
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Union

import joblib
import numpy as np
import torch

from training.models import DeepMLP, ShallowMLP, TfidfClassifier
from training.tokenizer import load_vocab
from training.embedding_models import (
    BiLSTMAttention,
    EmbeddingClassifier,
    SmallTransformer,
)

logger = logging.getLogger(__name__)

_TRAINING_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "training")
_BEST_MODEL_PATH = os.path.join(_TRAINING_DIR, "best_model.pt")
_VECTORIZER_PATH = os.path.join(_TRAINING_DIR, "tfidf_vectorizer.pkl")
_VOCAB_PATH = os.path.join(_TRAINING_DIR, "tokenizer_vocab.json")

_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="semantic")
_classifier: Union[TfidfClassifier, EmbeddingClassifier, None] = None


def _get_classifier() -> Union[TfidfClassifier, EmbeddingClassifier]:
    global _classifier
    if _classifier is not None:
        return _classifier

    logger.info("Loading custom semantic classifier from %s...", _BEST_MODEL_PATH)

    if not os.path.exists(_BEST_MODEL_PATH):
        raise FileNotFoundError(
            "Model artifacts not found. Run: python -m training.train_model"
        )

    checkpoint = torch.load(_BEST_MODEL_PATH, map_location="cpu", weights_only=False)
    model_type = checkpoint.get("model_type", "tfidf_mlp")

    if model_type in ("bilstm", "transformer"):
        # —— Embedding-based model ——
        if not os.path.exists(_VOCAB_PATH):
            raise FileNotFoundError(
                f"Vocabulary file not found at {_VOCAB_PATH}. Run: python -m training.train_model"
            )
        vocab = load_vocab(_VOCAB_PATH)
        logger.info("Vocabulary loaded: %d tokens", len(vocab))

        if model_type == "bilstm":
            model = BiLSTMAttention(
                vocab_size=checkpoint["vocab_size"],
                embed_dim=checkpoint.get("embed_dim", 200),
                lstm_hidden=checkpoint.get("lstm_hidden", 128),
                lstm_layers=checkpoint.get("lstm_layers", 2),
                fc_hidden=checkpoint.get("fc_hidden", 64),
                dropout=checkpoint.get("dropout", 0.4),
            )
        else:  # transformer
            model = SmallTransformer(
                vocab_size=checkpoint["vocab_size"],
                d_model=checkpoint.get("d_model", 200),
                nhead=checkpoint.get("nhead", 8),
                num_layers=checkpoint.get("num_layers", 3),
                dim_feedforward=checkpoint.get("dim_feedforward", 512),
                fc_hidden=checkpoint.get("fc_hidden", 64),
                dropout=checkpoint.get("dropout", 0.3),
                max_len=checkpoint.get("max_len", 128),
            )

        model.load_state_dict(checkpoint["state_dict"])
        model.eval()

        max_len = checkpoint.get("max_len", 128)
        _classifier = EmbeddingClassifier(vocab, model, device="cpu", max_len=max_len)
        logger.info(
            "Embedding classifier loaded. type=%s model=%s",
            model_type, checkpoint.get("model_name", "unknown"),
        )
    else:
        # —— TF-IDF based model ——
        if not os.path.exists(_VECTORIZER_PATH):
            raise FileNotFoundError(
                f"TF-IDF vectorizer not found at {_VECTORIZER_PATH}. Run: python -m training.train_model"
            )
        vectorizer = joblib.load(_VECTORIZER_PATH)
        input_dim = checkpoint["input_dim"]
        arch = checkpoint.get("arch", "shallow")
        dropout = checkpoint.get("dropout", 0.3)

        if arch == "deep":
            model = DeepMLP(input_dim=input_dim, dropout=dropout)
        else:
            model = ShallowMLP(input_dim=input_dim, dropout=dropout)

        model.load_state_dict(checkpoint["state_dict"])
        model.eval()

        _classifier = TfidfClassifier(vectorizer, model, device="cpu")
        logger.info(
            "TF-IDF classifier loaded. arch=%s input_dim=%d model=%s",
            arch, input_dim, checkpoint.get("model_name", "unknown"),
        )

    return _classifier


def _sync_analyze(text: str) -> dict:
    classifier = _get_classifier()
    if not text or not text.strip():
        return {"risk_score": 0.0, "flagged": False}

    probs = classifier.predict_proba([text])
    risk_score = round(float(probs[0]), 4)

    return {
        "risk_score": risk_score,
        "flagged": risk_score > 0.5,
    }


async def analyze_semantics(prompt_context: str) -> dict:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_executor, _sync_analyze, prompt_context)
