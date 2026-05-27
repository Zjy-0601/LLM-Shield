"""Word-level tokenizer and vocabulary builder for embedding-based models."""

import json
import re
from collections import Counter

# Special tokens
PAD_TOKEN = "<PAD>"
UNK_TOKEN = "<UNK>"
PAD_IDX = 0
UNK_IDX = 1


def _simple_tokenize(text: str) -> list[str]:
    """Lowercase, split on whitespace and punctuation, keep word tokens only."""
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s']", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text.split()


def build_vocab(texts: list[str], max_size: int = 10000) -> dict[str, int]:
    """Build word-to-id vocabulary from a list of texts.

    Args:
        texts: List of raw text strings.
        max_size: Maximum vocabulary size (including PAD and UNK).

    Returns:
        Dict mapping word -> integer id.
    """
    counter: Counter = Counter()
    for text in texts:
        tokens = _simple_tokenize(text)
        counter.update(tokens)

    vocab: dict[str, int] = {PAD_TOKEN: PAD_IDX, UNK_TOKEN: UNK_IDX}

    for word, _ in counter.most_common(max_size - 2):
        vocab[word] = len(vocab)

    return vocab


def tokenize(text: str, vocab: dict[str, int], max_len: int = 128) -> list[int]:
    """Convert raw text to a list of token IDs, padded/truncated to max_len.

    Args:
        text: Raw input text.
        vocab: Word-to-id vocabulary dict.
        max_len: Fixed sequence length.

    Returns:
        List of int token IDs of length exactly max_len.
    """
    tokens = _simple_tokenize(text)
    ids = [vocab.get(t, UNK_IDX) for t in tokens]

    if len(ids) > max_len:
        ids = ids[:max_len]
    else:
        ids = ids + [PAD_IDX] * (max_len - len(ids))

    return ids


def save_vocab(vocab: dict[str, int], path: str) -> None:
    """Save vocabulary to a JSON file."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump(vocab, f, ensure_ascii=False)


def load_vocab(path: str) -> dict[str, int]:
    """Load vocabulary from a JSON file."""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
