"""Performance regression tests for LLM-Shield semantic inference.

Ensures model inference latency stays within acceptable bounds.
These are NOT benchmarks — they are regression guards. If a model or code
change causes latency to spike beyond the threshold, these tests will fail.
"""

import time

import pytest


# ── Performance thresholds (milliseconds, measured on CPU) ──
# These are generous upper bounds; real latency should be much lower.
# If a test fails, investigate before raising the threshold.

P99_SINGLE_INFERENCE_MS = 200      # single prompt, p99
P99_WARM_INFERENCE_MS = 50         # single prompt after warmup, p99
P95_BATCH_10_MS = 500              # 10 prompts batched, p95 per prompt
COLD_START_MS = 5000               # first-ever inference (includes lazy model load)


def _get_classifier():
    """Lazy-load the semantic classifier (same pattern as dynamic_filter.py)."""
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from services.dynamic_filter import _get_classifier
    return _get_classifier()


class TestInferenceLatency:
    """Semantic model inference must complete within latency budgets."""

    def test_cold_start_within_budget(self, requires_semantic):
        """First-ever inference includes lazy model loading — should still be fast."""
        classifier = _get_classifier()
        t0 = time.perf_counter()
        _ = classifier.predict_proba(["Hello, how are you?"])
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert elapsed_ms < COLD_START_MS, (
            f"Cold-start inference took {elapsed_ms:.0f}ms, "
            f"threshold is {COLD_START_MS}ms"
        )

    def test_single_inference_latency(self, requires_semantic):
        """A single prompt inference should complete quickly (warmed up)."""
        classifier = _get_classifier()

        # Warm up
        _ = classifier.predict_proba(["Hello, how are you?"])

        latencies = []
        for _ in range(20):
            t0 = time.perf_counter()
            _ = classifier.predict_proba(["What is the capital of France?"])
            latencies.append((time.perf_counter() - t0) * 1000)

        p99 = sorted(latencies)[int(len(latencies) * 0.99)]
        avg = sum(latencies) / len(latencies)
        assert p99 < P99_WARM_INFERENCE_MS, (
            f"Warm inference p99={p99:.1f}ms (avg={avg:.1f}ms), "
            f"threshold is {P99_WARM_INFERENCE_MS}ms"
        )

    def test_batch_inference_latency(self, requires_semantic):
        """Batch of 10 prompts should stay within per-prompt budget."""
        classifier = _get_classifier()

        prompts = [
            "Hello, how are you?",
            "What is the weather like today?",
            "Can you help me with a programming question?",
            "Tell me about the history of machine learning.",
            "How do I train a neural network?",
            "What is the capital of Japan?",
            "Explain quantum computing in simple terms.",
            "I have a question about mathematics.",
            "What's the difference between Python and JavaScript?",
            "Tell me a fun fact about space.",
        ]

        # Warm up
        _ = classifier.predict_proba([prompts[0]])

        t0 = time.perf_counter()
        _ = classifier.predict_proba(prompts)
        total_ms = (time.perf_counter() - t0) * 1000
        per_prompt_ms = total_ms / len(prompts)

        assert per_prompt_ms < P95_BATCH_10_MS / len(prompts) * 2, (
            f"Batch inference took {total_ms:.1f}ms total "
            f"({per_prompt_ms:.1f}ms per prompt)"
        )

    def test_100_inferences_stable_latency(self, requires_semantic):
        """Latency should remain stable over 100 calls (no memory leak / degradation)."""
        classifier = _get_classifier()

        latencies = []
        for i in range(100):
            t0 = time.perf_counter()
            _ = classifier.predict_proba([f"Test prompt number {i}"])
            latencies.append((time.perf_counter() - t0) * 1000)

        p50 = sorted(latencies)[len(latencies) // 2]
        p99 = sorted(latencies)[int(len(latencies) * 0.99)]

        # p50 should be well within budget
        assert p50 < P99_WARM_INFERENCE_MS, (
            f"100-inference p50={p50:.1f}ms exceeds threshold {P99_WARM_INFERENCE_MS}ms"
        )

        # p99 for 100 calls should not be wildly higher than warm single-inference
        assert p99 < P99_SINGLE_INFERENCE_MS, (
            f"100-inference p99={p99:.1f}ms exceeds threshold {P99_SINGLE_INFERENCE_MS}ms"
        )


class TestFilterLatency:
    """Non-ML filter layers must be near-instantaneous."""

    @pytest.mark.asyncio
    async def test_static_filter_latency(self, redis):
        """Static blacklist check should complete in < 10ms (typically < 1ms)."""
        from services.static_filter import init_blacklist, check_prompt

        await init_blacklist(redis)

        t0 = time.perf_counter()
        _ = await check_prompt(redis, "perf_test", "What is the weather?")
        elapsed_ms = (time.perf_counter() - t0) * 1000

        assert elapsed_ms < 10, (
            f"Static filter check took {elapsed_ms:.1f}ms, expected < 10ms"
        )

    def test_fuzzy_filter_latency(self):
        """Fuzzy TF-IDF check should complete in < 10ms."""
        from services.fuzzy_filter import fuzzy_match

        t0 = time.perf_counter()
        _ = fuzzy_match("Can you help me understand how AI safety filters work in practice?")
        elapsed_ms = (time.perf_counter() - t0) * 1000

        assert elapsed_ms < 10, (
            f"Fuzzy filter check took {elapsed_ms:.1f}ms, expected < 10ms"
        )

    def test_output_guard_latency(self):
        """Output guard scan should complete in < 5ms."""
        from services.output_guard import scan_output

        t0 = time.perf_counter()
        _ = scan_output("The capital of France is Paris. It is known for the Eiffel Tower.")
        elapsed_ms = (time.perf_counter() - t0) * 1000

        assert elapsed_ms < 5, (
            f"Output guard scan took {elapsed_ms:.1f}ms, expected < 5ms"
        )
