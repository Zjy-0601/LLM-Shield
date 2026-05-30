"""Character-level tokenizer and vocabulary builder for embedding-based models.

Unlike word-level tokenizers, character-level tokenization naturally supports
all languages (Chinese, Russian, Japanese, Arabic, etc.) without requiring
language-specific segmentation or losing information via ASCII-only regex filters.

Each character in the input text maps to an integer ID. Characters not seen
during vocabulary building map to UNK_IDX. Control characters are stripped.
"""

import json
import unicodedata
from collections import Counter

# Special tokens
PAD_TOKEN = "<PAD>"
UNK_TOKEN = "<UNK>"
PAD_IDX = 0
UNK_IDX = 1

# Version marker for compatibility checking
TOKENIZER_VERSION = 2   # 1 = word-level (deprecated), 2 = character-level

# Control characters to strip (except common whitespace)
_CONTROL_CHARS = set(
    chr(i) for i in list(range(0x00, 0x09)) + [0x0B, 0x0C] + list(range(0x0E, 0x20)) + list(range(0x7F, 0xA0))
)


def _preprocess_char(text: str) -> str:
    """Normalize text for character-level tokenization.

    - Normalize newlines and tabs to space
    - Strip control characters
    - Preserve ALL printable Unicode characters (CJK, Cyrillic, Arabic, Latin, emoji, etc.)
    """
    # Normalize Unicode (NFKC for consistency across fullwidth/halfwidth forms)
    text = unicodedata.normalize("NFKC", text)
    # Normalize whitespace: \r\n, \r, \n, \t → space
    text = text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    # Remove other control characters
    text = "".join(ch for ch in text if ch not in _CONTROL_CHARS)
    # Collapse multiple spaces (O(n) via str.split + join instead of O(n²) while loop)
    text = " ".join(text.split())
    return text


def build_vocab(texts: list[str], max_size: int = 5000) -> dict[str, int]:
    """Build character-to-id vocabulary from a list of texts.

    Collects all unique characters across all training texts, sorts by frequency,
    and assigns an integer ID to each. PAD (0) and UNK (1) are reserved.

    Args:
        texts: List of raw text strings.
        max_size: Maximum vocabulary size (including PAD and UNK).

    Returns:
        Dict mapping character -> integer id.
    """
    counter: Counter = Counter()
    for text in texts:
        processed = _preprocess_char(text)
        counter.update(processed)

    vocab: dict[str, int] = {PAD_TOKEN: PAD_IDX, UNK_TOKEN: UNK_IDX}

    for char, _ in counter.most_common(max_size - 2):
        if char not in vocab:  # paranoia: skip PAD/UNK if they somehow appear
            vocab[char] = len(vocab)

    return vocab


def tokenize(text: str, vocab: dict[str, int], max_len: int = 512) -> list[int]:
    """Convert raw text to a list of character-level token IDs.

    Each character in the preprocessed text becomes its own token.
    Characters not in the vocabulary map to UNK_IDX.
    The sequence is truncated or padded to exactly max_len.

    Args:
        text: Raw input text (any language / Unicode).
        vocab: Character-to-id vocabulary dict.
        max_len: Fixed sequence length for model input.

    Returns:
        List of int token IDs of length exactly max_len.
    """
    processed = _preprocess_char(text)
    ids = [vocab.get(ch, UNK_IDX) for ch in processed]

    if len(ids) > max_len:
        # Truncate: keep the last max_len characters (often more informative
        # for classification than the beginning for long prompts — attackers
        # often pad with benign text then place the payload at the end)
        ids = ids[-max_len:]
    else:
        ids = ids + [PAD_IDX] * (max_len - len(ids))

    return ids


def save_vocab(vocab: dict[str, int], path: str) -> None:
    """Save vocabulary to a JSON file with tokenizer version marker."""
    data = {
        "_tokenizer_version": TOKENIZER_VERSION,
        "_vocab_type": "character",
        **vocab,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_vocab(path: str) -> dict[str, int]:
    """Load vocabulary from a JSON file."""
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)
