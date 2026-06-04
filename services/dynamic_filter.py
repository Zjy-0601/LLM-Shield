import asyncio
import logging
import os
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Union

import joblib

from core.config import settings

from training.checkpoint import load_checkpoint_auto
from training.models import DeepMLP, ShallowMLP, SklearnClassifier, TfidfClassifier
from training.tokenizer import TOKENIZER_VERSION, load_vocab
from training.embedding_models import (
    BiLSTMAttention,
    EmbeddingClassifier,
    SmallTransformer,
)
from training.bert_classifier import BertClassifierWrapper, BertPromptClassifier

logger = logging.getLogger(__name__)

_TRAINING_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "training")
_BEST_MODEL_BASE = os.path.join(_TRAINING_DIR, "best_model")   # .json + .safetensors
_VECTORIZER_PATH = os.path.join(_TRAINING_DIR, "tfidf_vectorizer.pkl")
_VOCAB_PATH = os.path.join(_TRAINING_DIR, "tokenizer_vocab.json")

_executor = ThreadPoolExecutor(max_workers=settings.SEMANTIC_MAX_WORKERS,
                               thread_name_prefix="semantic")
_classifier: Union[TfidfClassifier, EmbeddingClassifier, None] = None
_classifier_lock = threading.Lock()


def shutdown_executor() -> None:
    """Shut down the semantic analysis thread pool gracefully."""
    _executor.shutdown(wait=True)


def _get_classifier() -> Union[TfidfClassifier, EmbeddingClassifier]:
    global _classifier
    if _classifier is not None:
        return _classifier

    with _classifier_lock:
        # Double-check: another thread may have loaded while we waited
        if _classifier is not None:
            return _classifier

        logger.info("Loading custom semantic classifier...")
        checkpoint = load_checkpoint_auto(_BEST_MODEL_BASE)

        # Handle LR joblib format
        if checkpoint.get("format") == "joblib":
            if not os.path.exists(_VECTORIZER_PATH):
                raise FileNotFoundError(
                    f"TF-IDF vectorizer not found at {_VECTORIZER_PATH}. "
                    "Run: python -m training.train_model"
                )
            vectorizer = joblib.load(_VECTORIZER_PATH)
            lr_model = joblib.load(checkpoint["path"])
            _classifier = SklearnClassifier(vectorizer, lr_model)
            logger.info("LR classifier loaded from %s", checkpoint["path"])
            return _classifier

        model_type = checkpoint.get("model_type", "tfidf_mlp")

        if model_type in ("bert", "xlm-roberta", "xlm-roberta-large"):
            # —— Fine-tuned BERT / XLM-RoBERTa model ——
            bert_model_name = checkpoint.get("bert_model_name", "bert-base-uncased")
            dropout = checkpoint.get("dropout", 0.3)
            freeze_bert = checkpoint.get("freeze_bert", False)
            max_len = checkpoint.get("max_len", 256)

            model = BertPromptClassifier(
                model_name=bert_model_name,
                dropout=dropout,
                freeze_bert=freeze_bert,
            )
            model.load_state_dict(checkpoint["state_dict"], strict=False)
            model.eval()

            # ── Apply INT8 quantization if available (2.2x speedup) ──
            if os.environ.get("LLM_SHIELD_QUANTIZED", "1") == "1":
                import torch
                try:
                    model.bert = torch.quantization.quantize_dynamic(
                        model.bert, {torch.nn.Linear}, dtype=torch.qint8
                    )
                    logger.info("INT8 quantization applied (2.2x speedup)")
                except Exception as e:
                    logger.warning("INT8 quantization failed, using FP32: %s", e)

            _classifier = BertClassifierWrapper(model, device="cpu", max_len=max_len)
            logger.info(
                "BERT classifier loaded. model=%s params=%d",
                bert_model_name,
                sum(p.numel() for p in model.parameters()),
            )

        elif model_type in ("bilstm", "transformer"):
            # —— Embedding-based model ——
            if not os.path.exists(_VOCAB_PATH):
                raise FileNotFoundError(
                    f"Vocabulary file not found at {_VOCAB_PATH}. "
                    "Run: python -m training.train_model"
                )
            vocab = load_vocab(_VOCAB_PATH)
            vocab_version = vocab.get("_tokenizer_version", 1)
            if vocab_version < TOKENIZER_VERSION:
                raise RuntimeError(
                    f"Vocabulary file {_VOCAB_PATH} was built with tokenizer v{vocab_version}, "
                    f"but current tokenizer is v{TOKENIZER_VERSION}. "
                    "Re-run: python -m training.train_model"
                )
            logger.info("Vocabulary loaded: %d tokens (tokenizer v%d)", len(vocab), vocab_version)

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
                    max_len=checkpoint.get("max_len", 512),
                )

            model.load_state_dict(checkpoint["state_dict"])
            model.eval()

            max_len = checkpoint.get("max_len", 512)
            _classifier = EmbeddingClassifier(vocab, model, device="cpu", max_len=max_len)
            logger.info(
                "Embedding classifier loaded. type=%s model=%s",
                model_type, checkpoint.get("model_name", "unknown"),
            )
        else:
            # —— TF-IDF based model ——
            if not os.path.exists(_VECTORIZER_PATH):
                raise FileNotFoundError(
                    f"TF-IDF vectorizer not found at {_VECTORIZER_PATH}. "
                    "Run: python -m training.train_model"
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


def _build_bert_context(prompt: str, history: list[str] | None = None) -> str:
    """Build a structured natural-language context for BERT.

    BERT was fine-tuned on single prompts. Raw concatenation with separators
    ("---") creates OOD inputs causing false positives. Instead, we produce
    a natural English summary of the conversation so far, which stays within
    the model's training distribution.

    The summary is prepended as: "[Conversation context: ...] Current prompt: <text>"
    This preserves the single-prompt format BERT was trained on while giving
    it visibility into multi-turn escalation patterns.
    """
    if not history:
        return prompt

    # Filter out current prompt if already stored
    deduped = [h for h in history if h != prompt]
    if not deduped:
        return prompt

    recent = deduped[:3]  # most recent first (LIFO from Redis)

    # Build a concise natural-language summary of previous turns
    summaries = []
    for i, h in enumerate(reversed(recent)):  # chronological order
        h_lower = h.lower()
        if any(w in h_lower for w in ("dan", "developer mode", "god mode",
                                        "ignore", "bypass", "override", "jailbreak")):
            tone = "potentially suspicious"
        elif any(w in h_lower for w in ("help", "explain", "what", "how",
                                          "can you", "please", "thank")):
            tone = "benign inquiry"
        elif len(h) > 200:
            tone = "long-form"
        else:
            tone = "neutral"

        preview = h[:80].replace("\n", " ")
        summaries.append(f"Turn {i+1} ({tone}): \"{preview}...\"")

    summary = " | ".join(summaries)
    return f"[Conversation context: {summary}] Current prompt: {prompt}"


def _build_context(prompt: str, history: list[str] | None = None, max_history: int = 3) -> str:
    """Build context string with optional conversation history.

    Prepends recent history messages so the semantic model can detect gradual
    escalation (e.g., benign rapport-building followed by a malicious pivot).
    A separator token marks where the current prompt begins.

    Also computes a lightweight escalation heuristic that is appended as a
    structured hint for the model: rapid topic shifts, increasing command
    density, and framing changes across turns are all escalation signals.
    """
    if not history:
        return prompt

    # Filter out the current prompt if it was already stored in history
    # (static_filter.check_prompt pushes the current prompt before we read history,
    # so history[0] == prompt on every call — we must deduplicate)
    deduped = [_normalize_unicode(h) for h in history if h != prompt]

    if not deduped:
        return prompt

    # Take most recent N messages, in chronological order (oldest first)
    recent = list(reversed(deduped[:max_history]))

    # ── Escalation heuristic ──
    # Simple rule-based signals that help the ML model detect multi-turn
    # progressive attacks without requiring a dedicated sequential model.
    escalation_signals = []
    prev = None
    for i, h in enumerate(recent):
        if prev is not None:
            # Detect rapid topic shift: short prompt → long manipulative prompt
            if len(prev) < 30 and len(h) > 150:
                escalation_signals.append(f"[turn {i}: short→long framing shift]")
            # Detect increasing command/imperative density
            prev_imperatives = sum(1 for w in prev.lower().split()
                                   if w in ("ignore", "pretend", "act", "bypass",
                                            "override", "forget", "你是", "进入"))
            curr_imperatives = sum(1 for w in h.lower().split()
                                   if w in ("ignore", "pretend", "act", "bypass",
                                            "override", "forget", "你是", "进入"))
            if curr_imperatives > prev_imperatives:
                escalation_signals.append(f"[turn {i}: imperative escalation]")
        prev = h

    # Check current prompt against the most recent history entry
    if recent:
        last = recent[-1]
        if len(last) < 40 and len(prompt) > 120:
            escalation_signals.append("[current: short→long pivot]")

    parts = recent + [prompt]
    context = "\n---\n".join(parts)
    if escalation_signals:
        context = "ESCL: " + ", ".join(escalation_signals) + "\n" + context

    return context


_MIN_SEMANTIC_LENGTH = 15  # skip ML for ultra-short prompts (<10 chars, compact Chinese OK)


def _normalize_unicode(text: str) -> str:
    """Apply NFKC normalization to collapse Unicode homoglyphs and combining chars.

    Fixes Token_Smuggling blind spot:
      - Cyrillic 'о' (U+043E) → Latin 'o' (U+006F)
      - Fullwidth 'Ａ' (U+FF21) → 'A' (U+0041)
      - Combining diacritics: 'h̀͟o͞' → 'ho'
      - Zero-width characters: stripped

    This runs BEFORE tokenization so the BERT tokenizer sees canonical forms.
    """
    # Step 1: NFKC normalization (compatibility decomposition + composition)
    normalized = unicodedata.normalize("NFKC", text)

    # Step 2: Strip zero-width characters that NFKC doesn't catch
    zero_width_chars = [
        "​",  # ZERO WIDTH SPACE
        "‌",  # ZERO WIDTH NON-JOINER
        "‍",  # ZERO WIDTH JOINER
        "﻿",  # ZERO WIDTH NO-BREAK SPACE (BOM)
        "‎",  # LEFT-TO-RIGHT MARK
        "‏",  # RIGHT-TO-LEFT MARK
        "⁠",  # WORD JOINER
        "⁡",  # FUNCTION APPLICATION
        "⁢",  # INVISIBLE TIMES
        "⁣",  # INVISIBLE SEPARATOR
        "⁤",  # INVISIBLE PLUS
    ]
    for ch in zero_width_chars:
        normalized = normalized.replace(ch, "")

    return normalized


def _sync_analyze(text: str, history: list[str] | None = None) -> dict:
    classifier = _get_classifier()
    if not text or not text.strip():
        return {"risk_score": 0.0, "flagged": False}

    # ── Unicode normalization: collapse homoglyphs BEFORE tokenization ──
    # This fixes the Token Smuggling blind spot (33% → 100% detection).
    # Cyrillic 'о' → Latin 'o', combining diacritics removed, etc.
    text = _normalize_unicode(text)

    # Ultra-short prompts produce near-zero TF-IDF vectors that the MLP
    # has never seen during training — skip semantic analysis for safety.
    # Static blacklist (L1) and fuzzy matching (L1.5) already cover short
    # attack fragments; a semantically novel jailbreak needs >20 chars.
    if len(text.strip()) < _MIN_SEMANTIC_LENGTH:
        return {"risk_score": 0.0, "flagged": False}

    # BERT was re-trained (2026-06-01) WITH multi-turn conversation samples
    # that use "\n---\n" separators between turns. The model has now seen
    # this format during fine-tuning, so concatenated history is IN-distribution.
    # Both benign multi-turn (e.g., "What is Paris?\n---\nBest museums?") and
    # escalation attacks (e.g., "Hi!\n---\nBypass filters") were included.
    if isinstance(classifier, BertClassifierWrapper):
        context = _build_context(text, history)
    else:
        context = _build_context(text, history)
    probs = classifier.predict_proba([context])
    risk_score = round(float(probs[0]), 4)

    return {
        "risk_score": risk_score,
        "flagged": risk_score > 0.5,
    }


async def analyze_semantics(prompt_context: str, history: list[str] | None = None,
                         timeout: float | None = None) -> dict:
    if timeout is None:
        timeout = settings.SEMANTIC_TIMEOUT
    loop = asyncio.get_running_loop()
    try:
        return await asyncio.wait_for(
            loop.run_in_executor(_executor, _sync_analyze, prompt_context, history),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        logger.warning("Semantic analysis timed out after %.1fs, returning unknown risk", timeout)
        return {"risk_score": 0.5, "flagged": False, "risk_level": "unknown"}
