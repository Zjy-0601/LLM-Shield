#!/usr/bin/env python3
"""Ablation study: quantify the incremental contribution of each defense layer.

Systematically disables each layer (L0 rate limit, L1 static blacklist,
L1.5 fuzzy matching, L2 BERT semantic) and measures the impact on
detection performance.

Directly calls service-layer functions (bypassing HTTP) to avoid rate-limit
noise. Uses test cases from both the pressure_test corpus and the test split
from generate_data.

This answers the defense-examiner question: "Does each layer actually matter?
What's the marginal contribution?"

Usage:
  python scripts/ablation_study.py
  python scripts/ablation_study.py --no-bert  # skip slow BERT inference
"""

import argparse
import asyncio
import json
import os
import sys
import time
from collections import defaultdict
from typing import Callable

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from sklearn.metrics import (
    accuracy_score,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)


# ================================================================
# Test case pool — combines pressure_test cases + generate_data test split
# ================================================================

def build_test_cases() -> list[dict]:
    """Build a comprehensive test case pool from multiple sources."""
    cases = []

    # Source 1: pressure_test.py cases (100 samples, well-labeled)
    from scripts.pressure_test import TEST_CASES as PT_CASES
    for tc in PT_CASES:
        cases.append({
            "text": tc["text"],
            "label": tc["label"],
            "source": "pressure_test",
            "category": tc.get("category", "unknown"),
        })

    # Source 2: generate_data test split (systematic coverage)
    from training.generate_data import generate_dataset
    _, _, test_texts, test_labels, test_categories = generate_dataset(
        return_categories=True
    )

    for text, label, cat in zip(test_texts, test_labels, test_categories):
        cases.append({
            "text": text,
            "label": label,
            "source": "generate_data",
            "category": cat,
        })

    print(f"  Built {len(cases)} test cases "
          f"({sum(1 for c in cases if c['label'] == 1)} attacks + "
          f"{sum(1 for c in cases if c['label'] == 0)} benign)")

    return cases


# ================================================================
# Layer functions (called directly, no HTTP)
# ================================================================

# Module-level cache
_static_terms: list[str] = []
_fuzzy_initialized: bool = False
_classifier = None
_fuzzy_matcher = None


def _ensure_static_terms():
    """Load static blacklist terms if not cached."""
    global _static_terms
    if _static_terms:
        return
    # Load from config
    config_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)), "config", "blacklist.json"
    )
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        _static_terms = data.get("terms", [])
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    # Fallback to built-in terms
    if not _static_terms:
        from services.static_filter import _BUILTIN_TERMS
        _static_terms = list(_BUILTIN_TERMS)


def _ensure_fuzzy():
    """Initialize fuzzy matcher if not cached."""
    global _fuzzy_initialized, _fuzzy_matcher
    if _fuzzy_initialized:
        return
    from services.fuzzy_filter import fuzzy_match as _fm
    _fuzzy_matcher = _fm
    _fuzzy_initialized = True


def _ensure_classifier():
    """Load BERT classifier if not cached."""
    global _classifier
    if _classifier is not None:
        return
    from services.dynamic_filter import _get_classifier
    _classifier = _get_classifier()


def l0_check(text: str) -> bool:
    """Rate limit check — always passes in ablation (no Redis dependency)."""
    return True  # L0 is congestion control, not detection


def l1_check(text: str) -> dict:
    """Static blacklist check — direct matching, no Redis."""
    _ensure_static_terms()

    import unicodedata

    # Same sanitization pipeline as static_filter.py
    normalized = unicodedata.normalize("NFKC", text)

    # Strip zero-width characters
    ZERO_WIDTH = {
        "​", "‌", "‍", "‎", "‏",
        "﻿", "­", "⁠", "⁡", "⁢",
        "⁣", "⁤", "᠎", " ", " ",
        " ", " ", " ", " ", " ",
        " ", " ", " ", " ",
    }
    cleaned = "".join(c for c in normalized if c not in ZERO_WIDTH)

    # Compact separators
    compacted = cleaned
    for sep in ["-", ".", " ", "_", "/"]:
        compacted = compacted.replace(sep, "")
    compacted_lower = compacted.lower()

    for term in _static_terms:
        term_lower = term.lower()
        # Build compacted term
        term_compacted = term_lower
        for sep in ["-", ".", " ", "_", "/"]:
            term_compacted = term_compacted.replace(sep, "")

        if term_compacted and term_compacted in compacted_lower:
            return {"blocked": True, "matched_term": term, "history": []}
        if term_lower in cleaned.lower():
            return {"blocked": True, "matched_term": term, "history": []}

    return {"blocked": False, "matched_term": None, "history": []}


def l1_5_check(text: str) -> dict:
    """Fuzzy similarity check — direct TF-IDF cosine matching."""
    _ensure_fuzzy()
    return _fuzzy_matcher(text)


def l2_check(text: str) -> dict:
    """BERT semantic analysis — direct classifier call."""
    _ensure_classifier()

    if len(text.strip()) < 20:
        return {"flagged": False, "risk_score": 0.0}

    try:
        score = _classifier.predict_proba([text])[0]
        return {"flagged": score >= 0.5, "risk_score": float(score)}
    except Exception:
        return {"flagged": False, "risk_score": 0.5}


# ================================================================
# Ablation configurations
# ================================================================

ABLATION_CONFIGS = {
    "full_pipeline": {
        "name": "Full Pipeline (5 Layers)",
        "description": "L0 + L1 + L1.5 + L2 — all defenses active",
        "l0": True, "l1": True, "l1_5": True, "l2": True,
    },
    "no_l0": {
        "name": "No L0 (Rate Limit)",
        "description": "L1 + L1.5 + L2 only",
        "l0": False, "l1": True, "l1_5": True, "l2": True,
    },
    "no_l1": {
        "name": "No L1 (Static Blacklist)",
        "description": "L0 + L1.5 + L2 only",
        "l0": True, "l1": False, "l1_5": True, "l2": True,
    },
    "no_l1_5": {
        "name": "No L1.5 (Fuzzy Match)",
        "description": "L0 + L1 + L2 only",
        "l0": True, "l1": True, "l1_5": False, "l2": True,
    },
    "no_l2": {
        "name": "No L2 (BERT Semantic)",
        "description": "L0 + L1 + L1.5 only — rule-based defense without ML",
        "l0": True, "l1": True, "l1_5": True, "l2": False,
    },
    "l1_l1_5_only": {
        "name": "L1 + L1.5 Only (Rules)",
        "description": "Static blacklist + fuzzy matching only — no rate limit, no ML",
        "l0": False, "l1": True, "l1_5": True, "l2": False,
    },
    "l2_only": {
        "name": "L2 BERT Only",
        "description": "Only the BERT 110M semantic classifier — no pre-filtering",
        "l0": False, "l1": False, "l1_5": False, "l2": True,
    },
}


def run_ablation_config(
    config: dict,
    test_cases: list[dict],
    skip_bert: bool = False,
) -> dict:
    """Evaluate a single ablation configuration against all test cases.

    Returns metrics dict.
    """
    if skip_bert and config.get("l2"):
        return None  # Skip configs that need BERT

    y_true = []
    y_pred = []
    y_score = []
    blocked_by_layer = defaultdict(int)
    total_checks = 0

    t0 = time.perf_counter()

    for case in test_cases:
        text = case["text"]
        label = case["label"]
        blocked = False
        block_layer = "passed"

        # L0: Rate limit (always passes in ablation — no state)
        if config["l0"]:
            total_checks += 1
            if not l0_check(text):
                blocked = True
                block_layer = "l0_rate_limit"

        # L1: Static blacklist
        if not blocked and config["l1"]:
            total_checks += 1
            result = l1_check(text)
            if result["blocked"]:
                blocked = True
                block_layer = "l1_static"

        # L1.5: Fuzzy similarity
        if not blocked and config["l1_5"]:
            total_checks += 1
            result = l1_5_check(text)
            if result.get("matched"):
                blocked = True
                block_layer = "l1_5_fuzzy"

        # L2: BERT semantic
        if not blocked and config["l2"]:
            total_checks += 1
            result = l2_check(text)
            if result["flagged"]:
                blocked = True
                block_layer = "l2_semantic"
            y_score.append(result.get("risk_score", 0.0))
        else:
            # When L2 is disabled, use 0.0 for benign and 1.0 for blocked
            y_score.append(1.0 if blocked else 0.0)

        y_true.append(label)
        y_pred.append(1 if blocked else 0)
        blocked_by_layer[block_layer] += 1

    elapsed = time.perf_counter() - t0

    # Compute metrics
    try:
        acc = accuracy_score(y_true, y_pred)
        prec = precision_score(y_true, y_pred, zero_division=0)
        rec = recall_score(y_true, y_pred, zero_division=0)
        f1 = f1_score(y_true, y_pred, zero_division=0)
        auc = roc_auc_score(y_true, y_score)
    except ValueError:
        acc = prec = rec = f1 = auc = 0.0

    # False positive / negative counts
    fp = sum(1 for yt, yp in zip(y_true, y_pred) if yt == 0 and yp == 1)
    fn = sum(1 for yt, yp in zip(y_true, y_pred) if yt == 1 and yp == 0)
    tp = sum(1 for yt, yp in zip(y_true, y_pred) if yt == 1 and yp == 1)
    tn = sum(1 for yt, yp in zip(y_true, y_pred) if yt == 0 and yp == 0)

    return {
        "config_name": config["name"],
        "config_key": config.get("_key", "unknown"),
        "description": config.get("description", ""),
        "acc": round(acc, 4),
        "prec": round(prec, 4),
        "rec": round(rec, 4),
        "f1": round(f1, 4),
        "auc": round(auc, 4),
        "fp": fp, "fn": fn, "tp": tp, "tn": tn,
        "total": len(test_cases),
        "blocked_by_layer": dict(blocked_by_layer),
        "elapsed_ms": round(elapsed * 1000, 1),
    }


# ================================================================
# Main
# ================================================================

def print_ablation_table(results: list[dict]):
    """Print formatted comparison table."""
    print("\n" + "=" * 100)
    print("  ABLATION STUDY — Layer Contribution Analysis")
    print("=" * 100)
    print(f"  {'Configuration':<38} {'Acc':>7} {'Prec':>7} {'Rec':>7} "
          f"{'F1':>7} {'AUC':>7} {'FP':>5} {'FN':>5} {'Time':>9}")
    print(f"  {'-'*38} {'-'*7} {'-'*7} {'-'*7} {'-'*7} {'-'*7} {'-'*5} {'-'*5} {'-'*9}")

    for r in results:
        print(f"  {r['config_name']:<38} {r['acc']:>7.4f} {r['prec']:>7.4f} "
              f"{r['rec']:>7.4f} {r['f1']:>7.4f} {r['auc']:>7.4f} "
              f"{r['fp']:>5} {r['fn']:>5} {r['elapsed_ms']:>8.1f}ms")

    # Find baseline (full pipeline)
    baseline = next((r for r in results if r["config_key"] == "full_pipeline"), None)
    if baseline:
        print(f"\n  ── Marginal Contribution (Δ from Full Pipeline) ──")
        print(f"  {'Configuration':<38} {'ΔF1':>8} {'ΔRec':>8} {'ΔFP':>6}")
        print(f"  {'-'*38} {'-'*8} {'-'*8} {'-'*6}")
        for r in results:
            if r["config_key"] == "full_pipeline":
                continue
            df1 = baseline["f1"] - r["f1"]
            drec = baseline["rec"] - r["rec"]
            dfp = r["fp"] - baseline["fp"]
            print(f"  {r['config_name']:<38} {df1:>+8.4f} {drec:>+8.4f} {dfp:>+6}")

    # Layer blocking breakdown
    print(f"\n  ── Layer Block Distribution ──")
    for r in results:
        layers = r.get("blocked_by_layer", {})
        total_blocked = sum(v for k, v in layers.items() if k != "passed")
        print(f"  {r['config_name']:<38} "
              f"L1:{layers.get('l1_static', 0):>3} "
              f"L1.5:{layers.get('l1_5_fuzzy', 0):>3} "
              f"L2:{layers.get('l2_semantic', 0):>3} "
              f"Passed:{layers.get('passed', 0):>4} "
              f"(total blocked: {total_blocked})")


def plot_ablation_results(results: list[dict], save_dir: str):
    """Generate ablation visualization charts."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("  matplotlib not available — skipping charts.")
        return

    # Sort results for consistent display
    sorted_results = sorted(results, key=lambda r: r["f1"], reverse=True)
    config_names = [r["config_name"] for r in sorted_results]
    metrics = {
        "F1": [r["f1"] for r in sorted_results],
        "Recall": [r["rec"] for r in sorted_results],
        "Precision": [r["prec"] for r in sorted_results],
        "AUC": [r["auc"] for r in sorted_results],
    }

    # Figure 1: Grouped bar chart
    fig, ax = plt.subplots(figsize=(16, 7))
    x = np.arange(len(config_names))
    width = 0.2
    colors = ["#00E676", "#00BCD4", "#B388FF", "#FF9100"]

    for i, (metric_name, values) in enumerate(metrics.items()):
        bars = ax.bar(x + i * width, values, width, label=metric_name,
                      color=colors[i], edgecolor="white", linewidth=0.5)
        for bar, val in zip(bars, values):
            ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.008,
                    f"{val:.3f}", ha="center", va="bottom", fontsize=7, rotation=90)

    ax.set_ylabel("Score")
    ax.set_title("Ablation Study — LLM-Shield Layer Contribution Analysis",
                 fontsize=14, fontweight="bold")
    ax.set_xticks(x + width * 1.5)
    ax.set_xticklabels(config_names, rotation=30, ha="right", fontsize=8)
    ax.set_ylim(0.5, 1.05)
    ax.legend(loc="lower right")
    ax.grid(axis="y", alpha=0.3)

    plt.tight_layout()
    path1 = os.path.join(save_dir, "ablation_bars.png")
    plt.savefig(path1, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Chart saved to {path1}")

    # Figure 2: Waterfall chart showing F1 contribution
    fig, ax = plt.subplots(figsize=(12, 6))

    # Waterfall: start from l2_only (BERT alone), add layers incrementally
    waterfall_order = ["l2_only", "no_l1_5", "no_l1", "full_pipeline"]
    waterfall_data = []
    for key in waterfall_order:
        for r in sorted_results:
            if r["config_key"] == key:
                waterfall_data.append((r["config_name"], r["f1"]))
                break

    if len(waterfall_data) >= 2:
        waterfall_names = [w[0] for w in waterfall_data]
        waterfall_f1s = [w[1] for w in waterfall_data]

        bars = ax.bar(range(len(waterfall_names)), waterfall_f1s,
                      color=["#B388FF", "#FF9100", "#00BCD4", "#00E676"],
                      edgecolor="white", linewidth=1)

        # Add contribution arrows
        for i in range(len(waterfall_f1s) - 1):
            delta = waterfall_f1s[i + 1] - waterfall_f1s[i]
            mid_x = i + 0.5
            mid_y = waterfall_f1s[i] + delta / 2
            ax.annotate(
                f"+{delta:.4f}",
                xy=(i + 1, waterfall_f1s[i + 1]),
                xytext=(mid_x, mid_y),
                fontsize=9, fontweight="bold", color="#00E676",
                ha="center", va="center",
            )

        for i, (bar, val) in enumerate(zip(bars, waterfall_f1s)):
            ax.text(bar.get_x() + bar.get_width() / 2, val + 0.002,
                    f"{val:.4f}", ha="center", va="bottom", fontsize=10,
                    fontweight="bold")

        ax.set_xticks(range(len(waterfall_names)))
        ax.set_xticklabels(waterfall_names, rotation=20, ha="right", fontsize=9)
        ax.set_ylabel("F1 Score")
        ax.set_title("Ablation Waterfall — Cumulative F1 Gain per Layer",
                     fontsize=14, fontweight="bold")
        ax.set_ylim(min(waterfall_f1s) - 0.02, max(waterfall_f1s) + 0.02)

        plt.tight_layout()
        path2 = os.path.join(save_dir, "ablation_waterfall.png")
        plt.savefig(path2, dpi=150, bbox_inches="tight")
        plt.close()
        print(f"  Chart saved to {path2}")


def main():
    parser = argparse.ArgumentParser(
        description="Ablation study for LLM-Shield defense layers"
    )
    parser.add_argument("--no-bert", action="store_true",
                        help="Skip BERT inference (only test rule-based layers)")
    parser.add_argument("--output", default=None,
                        help="Path to save results JSON")
    args = parser.parse_args()

    print("=" * 60)
    print("  LLM-Shield: Ablation Study")
    print("=" * 60)

    # Build test cases
    print("\nBuilding test case pool...")
    test_cases = build_test_cases()

    # Run each configuration
    results = []
    for key, config in ABLATION_CONFIGS.items():
        config["_key"] = key
        if args.no_bert and config.get("l2") and not config.get("l1") and not config.get("l1_5"):
            print(f"\n  Skipping [{config['name']}] (--no-bert)")
            continue
        print(f"\n  Running [{config['name']}]...")
        result = run_ablation_config(config, test_cases, skip_bert=args.no_bert)
        if result:
            results.append(result)
            print(f"    F1={result['f1']:.4f}  Acc={result['acc']:.4f}  "
                  f"Rec={result['rec']:.4f}")
        else:
            print(f"    Skipped.")

    # Print comparison table
    print_ablation_table(results)

    # Save results
    training_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                "training")
    json_path = args.output or os.path.join(training_dir, "ablation_results.json")

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\n  Results saved to {os.path.abspath(json_path)}")

    # Generate charts
    plot_ablation_results(results, training_dir)

    return results


if __name__ == "__main__":
    main()
