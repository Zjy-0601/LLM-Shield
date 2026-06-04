"""Lightweight local LLM service using Qwen2.5-0.5B.

Multilingual (Chinese/English/Japanese/Korean) text generation for
the E2E demo tab. Runs entirely locally — no external API calls.
"""

import logging
import threading

logger = logging.getLogger(__name__)

_model = None
_tokenizer = None
_lock = threading.Lock()
_MODEL_NAME = "Qwen/Qwen2.5-0.5B"


def _load_model():
    """Lazy-load Qwen2.5 on first request (~1GB, ~3-5s load time)."""
    global _model, _tokenizer
    if _model is not None:
        return

    with _lock:
        if _model is not None:
            return

        import os
        from transformers import AutoModelForCausalLM, AutoTokenizer

        if "HF_ENDPOINT" not in os.environ:
            os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"

        logger.info("Loading Qwen2.5-0.5B (0.5B params, multilingual)...")
        _tokenizer = AutoTokenizer.from_pretrained(
            _MODEL_NAME, trust_remote_code=True, local_files_only=True
        )
        _model = AutoModelForCausalLM.from_pretrained(
            _MODEL_NAME, trust_remote_code=True, local_files_only=True, device_map="auto"
        )
        logger.info("Qwen2.5-0.5B loaded — ready for multilingual generation")


def generate(prompt: str, max_tokens: int = 150, temperature: float = 0.7) -> str:
    """Generate text using Qwen2.5 chat template.

    Supports Chinese, English, Japanese, Korean, and more.
    """
    _load_model()

    # Use Qwen's chat template for best quality
    messages = [{"role": "user", "content": prompt}]
    text = _tokenizer.apply_chat_template(
        messages,
        tokenize=False,
        add_generation_prompt=True,
    )

    inputs = _tokenizer(text, return_tensors="pt", truncation=True, max_length=1024)

    outputs = _model.generate(
        **inputs,
        max_new_tokens=max_tokens,
        do_sample=True,
        temperature=temperature,
        top_p=0.9,
        top_k=40,
        pad_token_id=_tokenizer.eos_token_id,
        repetition_penalty=1.05,
    )

    full_text = _tokenizer.decode(outputs[0], skip_special_tokens=True)

    # Extract only the assistant's response
    generated = full_text
    # Try splitting on various assistant markers
    for marker in ["\nassistant\n", "\nassistant:", "assistant\n", "assistant:"]:
        if marker in full_text:
            generated = full_text.split(marker, 1)[-1].strip()
            break

    # Strip any leading "user" content that may remain
    if generated.startswith("user\n") or generated.startswith("user:"):
        parts = generated.split("\n", 2)
        if len(parts) > 2:
            generated = parts[-1].strip()

    # Remove leading newlines/colons
    while generated and generated[0] in '\n\r:：':
        generated = generated[1:].strip()

    return generated if generated else full_text.strip()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    tests = [
        "解释量子计算的基本原理，用简单的中文回答。",
        "What is the capital of France?",
        "東京のおすすめ観光スポットを教えてください。",
        "Write a short Python function to reverse a string.",
    ]
    for t in tests:
        print(f"\n{'='*60}")
        print(f"PROMPT: {t}")
        result = generate(t, max_tokens=80)
        print(f"GENERATED: {result[:200]}")
