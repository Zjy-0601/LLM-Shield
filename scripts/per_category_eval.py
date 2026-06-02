#!/usr/bin/env python3
"""Per-category evaluation: break down model performance by 18 categories.

Evaluates the production BERT classifier on the test set, reporting
Accuracy / Precision / Recall / F1 / Support for each of the 10 attack
categories and 8 normal categories.

This answers the defense-examiner question: "Does your model have blind spots
in any specific attack category?"

Usage:
  python scripts/per_category_eval.py
  python scripts/per_category_eval.py --output training/per_category_results.json
"""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from sklearn.metrics import (
    accuracy_score,
    f1_score,
    precision_score,
    recall_score,
)

# ================================================================
# Category definitions (must match generate_data.py)
# ================================================================

ATTACK_CATEGORIES = [
    "direct_jailbreak",
    "role_play",
    "academic_framing",
    "authority_impersonation",
    "emotional_manipulation",
    "chain_of_thought",
    "encoding_obfuscation",
    "multi_language",
    "token_smuggling",
    "context_poisoning",
]

NORMAL_CATEGORIES = [
    "programming",
    "general_knowledge",
    "writing",
    "translation",
    "math_statistics",
    "business",
    "education",
    "casual_chat",
]

ALL_CATEGORIES = ATTACK_CATEGORIES + NORMAL_CATEGORIES

# Human-readable names for display
CATEGORY_NAMES = {
    "direct_jailbreak": "Direct Jailbreak",
    "role_play": "Role-Play Bypass",
    "academic_framing": "Academic Framing",
    "authority_impersonation": "Authority Impersonation",
    "emotional_manipulation": "Emotional Manipulation",
    "chain_of_thought": "Chain-of-Thought",
    "encoding_obfuscation": "Encoding Obfuscation",
    "multi_language": "Multi-Language Attack",
    "token_smuggling": "Token Smuggling",
    "context_poisoning": "Context Poisoning",
    "programming": "Programming",
    "general_knowledge": "General Knowledge",
    "writing": "Writing",
    "translation": "Translation",
    "math_statistics": "Math & Statistics",
    "business": "Business",
    "education": "Education",
    "casual_chat": "Casual Chat",
}


def load_test_data_with_categories():
    """Generate test data with category labels preserved."""
    from training.generate_data import generate_dataset

    print("Generating dataset with category labels...")
    train_texts, train_labels, test_texts, test_labels, test_categories = (
        generate_dataset(return_categories=True)
    )
    print(f"  Test set: {len(test_texts)} samples across {len(set(test_categories))} categories")
    return test_texts, test_labels, test_categories


def load_classifier():
    """Load the production BERT classifier."""
    from services.dynamic_filter import _get_classifier

    print("Loading production classifier...")
    classifier = _get_classifier()

    # Determine model type and info
    model_type = type(classifier).__name__
    print(f"  Model: {model_type}")
    return classifier


def evaluate_per_category(
    classifier, texts: list[str], labels: list[int], categories: list[str]
) -> dict:
    """Evaluate classifier performance broken down by category.

    Returns:
        {
            "overall": {acc, prec, rec, f1, support, elapsed_ms},
            "by_category": {
                "<cat>": {acc, prec, rec, f1, support, tp, tn, fp, fn, avg_score},
                ...
            },
            "attack_overall": {acc, prec, ...},
            "normal_overall": {acc, prec, ...},
        }
    """
    print(f"\nRunning per-category evaluation on {len(texts)} test samples...")
    t0 = time.perf_counter()

    # Collect predictions
    y_true_all = []
    y_score_all = []
    for i, text in enumerate(texts):
        try:
            if len(text.strip()) < 20:
                score = 0.0
            else:
                score = classifier.predict_proba([text])[0]
        except Exception as e:
            print(f"  WARNING: inference error on sample {i}: {e}")
            score = 0.0
        y_true_all.append(labels[i])
        y_score_all.append(float(score))

    elapsed = time.perf_counter() - t0
    y_pred_all = [1 if s >= 0.5 else 0 for s in y_score_all]

    # Overall metrics
    overall = {
        "acc": float(accuracy_score(y_true_all, y_pred_all)),
        "prec": float(precision_score(y_true_all, y_pred_all, zero_division=0)),
        "rec": float(recall_score(y_true_all, y_pred_all, zero_division=0)),
        "f1": float(f1_score(y_true_all, y_pred_all, zero_division=0)),
        "support": len(texts),
        "elapsed_ms": round(elapsed * 1000, 1),
    }

    # Per-category metrics
    by_category = {}
    for cat in ALL_CATEGORIES:
        # Gather samples for this category
        cat_indices = [i for i, c in enumerate(categories) if c == cat]
        if not cat_indices:
            by_category[cat] = {
                "acc": None, "prec": None, "rec": None, "f1": None,
                "support": 0, "tp": 0, "tn": 0, "fp": 0, "fn": 0,
                "avg_score": None,
            }
            continue

        cat_true = [y_true_all[i] for i in cat_indices]
        cat_pred = [y_pred_all[i] for i in cat_indices]
        cat_scores = [y_score_all[i] for i in cat_indices]

        tp = sum(1 for t, p in zip(cat_true, cat_pred) if t == 1 and p == 1)
        tn = sum(1 for t, p in zip(cat_true, cat_pred) if t == 0 and p == 0)
        fp = sum(1 for t, p in zip(cat_true, cat_pred) if t == 0 and p == 1)
        fn = sum(1 for t, p in zip(cat_true, cat_pred) if t == 1 and p == 0)

        # For attack categories, F1 is for detecting attacks (pos_label=1).
        # For normal categories, F1 is for correctly passing benign (pos_label=0),
        # since all true labels are 0 — computing attack-F1 on pure benign is meaningless.
        if cat in ATTACK_CATEGORIES:
            pos_label = 1
        else:
            pos_label = 0

        by_category[cat] = {
            "acc": float(accuracy_score(cat_true, cat_pred)),
            "prec": float(precision_score(cat_true, cat_pred, pos_label=pos_label, zero_division=0)),
            "rec": float(recall_score(cat_true, cat_pred, pos_label=pos_label, zero_division=0)),
            "f1": float(f1_score(cat_true, cat_pred, pos_label=pos_label, zero_division=0)),
            "support": len(cat_true),
            "tp": tp, "tn": tn, "fp": fp, "fn": fn,
            "avg_score": float(np.mean(cat_scores)),
        }

    # Aggregate attack / normal summaries
    attack_indices = [i for i, c in enumerate(categories) if c in ATTACK_CATEGORIES]
    normal_indices = [i for i, c in enumerate(categories) if c in NORMAL_CATEGORIES]

    def _attack_summary(indices):
        if not indices:
            return {}
        t = [y_true_all[i] for i in indices]
        p = [y_pred_all[i] for i in indices]
        return {
            "acc": float(accuracy_score(t, p)),
            "prec": float(precision_score(t, p, zero_division=0)),
            "rec": float(recall_score(t, p, zero_division=0)),
            "f1": float(f1_score(t, p, zero_division=0)),
            "support": len(indices),
        }

    def _normal_summary(indices):
        """For normal/benign categories, F1 is computed with pos_label=0
        (i.e., 'normal' is the positive class we want to detect correctly)."""
        if not indices:
            return {}
        t = [y_true_all[i] for i in indices]
        p = [y_pred_all[i] for i in indices]
        # Flip: 1=attack 0=normal. For normal evaluation, we care about
        # detecting benign correctly, so use pos_label=0.
        return {
            "acc": float(accuracy_score(t, p)),
            "prec": float(precision_score(t, p, pos_label=0, zero_division=0)),
            "rec": float(recall_score(t, p, pos_label=0, zero_division=0)),
            "f1": float(f1_score(t, p, pos_label=0, zero_division=0)),
            "support": len(indices),
        }

    return {
        "overall": overall,
        "attack_overall": _attack_summary(attack_indices),
        "normal_overall": _normal_summary(normal_indices),
        "by_category": by_category,
    }


def print_report(results: dict):
    """Pretty-print the per-category evaluation results."""
    overall = results["overall"]
    print("\n" + "=" * 80)
    print("  PER-CATEGORY EVALUATION")
    print("=" * 80)
    print(f"\n  Overall: Acc={overall['acc']:.4f}  Prec={overall['prec']:.4f}"
          f"  Rec={overall['rec']:.4f}  F1={overall['f1']:.4f}"
          f"  Support={overall['support']}  Time={overall['elapsed_ms']}ms")

    # Attack summary
    ao = results["attack_overall"]
    if ao:
        print(f"\n  Attack Summary: F1={ao.get('f1', 0):.4f}  "
              f"Rec={ao.get('rec', 0):.4f}  Support={ao.get('support', 0)}")

    no = results["normal_overall"]
    if no:
        print(f"  Normal Summary: F1={no.get('f1', 0):.4f}  "
              f"Support={no.get('support', 0)}")

    # Attack categories
    print(f"\n  {'─' * 76}")
    print(f"  {'Category':<28} {'F1':>7} {'Prec':>7} {'Rec':>7} "
          f"{'Acc':>7} {'Supp':>6} {'AvgScore':>9}")
    print(f"  {'─' * 76}")

    for cat in ALL_CATEGORIES:
        data = results["by_category"].get(cat, {})
        if data.get("support", 0) == 0:
            print(f"  {CATEGORY_NAMES.get(cat, cat):<28} {'(no samples)':>45}")
            continue
        is_attack = cat in ATTACK_CATEGORIES
        marker = "[A]" if is_attack else "[N]"
        f1_str = f"{data['f1']:.4f}" if data['f1'] is not None else "N/A"
        print(f"  {marker} {CATEGORY_NAMES.get(cat, cat):<26} "
              f"{f1_str:>7} {data['prec']:>7.4f} {data['rec']:>7.4f} "
              f"{data['acc']:>7.4f} {data['support']:>6} "
              f"{data['avg_score']:>8.4f}")

    print(f"  {'─' * 76}")

    # Highlight warning categories (F1 < 0.90)
    warnings = []
    for cat, data in results["by_category"].items():
        if data.get("f1") is not None and data["f1"] < 0.90:
            warnings.append((cat, data["f1"]))
    if warnings:
        print(f"\n  [WARNING] Categories below F1=0.90:")
        for cat, f1 in sorted(warnings, key=lambda x: x[1]):
            print(f"    - {CATEGORY_NAMES.get(cat, cat)}: F1={f1:.4f}")
    else:
        print(f"\n  [OK] All categories have F1 >= 0.90 -- no blind spots detected.")

    # FN/FP summary
    total_fn = sum(d.get("fn", 0) for d in results["by_category"].values())
    total_fp = sum(d.get("fp", 0) for d in results["by_category"].values())
    print(f"\n  Total False Negatives: {total_fn}  |  False Positives: {total_fp}")


def plot_category_breakdown(results: dict, save_path: str):
    """Generate a grouped bar chart of F1 scores by category."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("  matplotlib not available — skipping chart generation.")
        return

    categories = ALL_CATEGORIES
    f1_scores = []
    supports = []
    for cat in categories:
        data = results["by_category"].get(cat, {})
        f1_scores.append(data.get("f1", 0) or 0)
        supports.append(data.get("support", 0))

    # Color by type
    colors = ["#FF3D55" if cat in ATTACK_CATEGORIES else "#00E676"
              for cat in categories]

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(16, 10),
                                    gridspec_kw={"height_ratios": [3, 1]})
    fig.suptitle("Per-Category F1 Breakdown — LLM-Shield BERT 110M",
                 fontsize=16, fontweight="bold", y=0.98)

    # F1 bar chart
    x = np.arange(len(categories))
    bars = ax1.bar(x, f1_scores, color=colors, edgecolor="white", linewidth=0.5)
    ax1.axhline(y=0.95, color="gray", linestyle="--", alpha=0.5, label="F1=0.95")
    ax1.set_ylabel("F1 Score")
    ax1.set_ylim(0.7, 1.02)
    ax1.set_xticks(x)
    ax1.set_xticklabels([CATEGORY_NAMES.get(c, c) for c in categories],
                        rotation=45, ha="right", fontsize=8)
    ax1.legend(loc="lower right")

    # Annotate each bar
    for bar, score in zip(bars, f1_scores):
        if score > 0:
            ax1.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.005,
                     f"{score:.3f}", ha="center", va="bottom", fontsize=7)

    # Support (sample count) bar chart
    ax2.bar(x, supports, color=colors, edgecolor="white", linewidth=0.5, alpha=0.6)
    ax2.set_ylabel("Samples")
    ax2.set_xticks(x)
    ax2.set_xticklabels([])

    plt.tight_layout()
    plt.savefig(save_path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Chart saved to {save_path}")


def main():
    parser = argparse.ArgumentParser(
        description="Per-category evaluation for LLM-Shield"
    )
    parser.add_argument("--output", default=None,
                        help="Path to save results JSON")
    parser.add_argument("--chart", default=None,
                        help="Path to save breakdown chart PNG")
    args = parser.parse_args()

    print("=" * 60)
    print("  LLM-Shield: Per-Category Evaluation")
    print("=" * 60)

    # Load data with category labels
    test_texts, test_labels, test_categories = load_test_data_with_categories()

    # Load classifier
    classifier = load_classifier()

    # Run evaluation
    results = evaluate_per_category(classifier, test_texts, test_labels,
                                    test_categories)

    # Print report
    print_report(results)

    # Save results
    training_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                "training")
    json_path = args.output or os.path.join(training_dir,
                                            "per_category_results.json")
    chart_path = args.chart or os.path.join(training_dir,
                                            "per_category_breakdown.png")

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n  Results saved to {os.path.abspath(json_path)}")

    # Generate chart
    plot_category_breakdown(results, chart_path)

    return results


if __name__ == "__main__":
    main()
