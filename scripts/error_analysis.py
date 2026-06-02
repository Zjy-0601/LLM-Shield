#!/usr/bin/env python3
"""Error analysis: find, categorize, and explain model mistakes.

Systematically identifies false positives (benign flagged as attack) and
false negatives (attack missed) from the test set, categorizes each error
by root cause pattern, and produces a detailed report.

This answers the defense-examiner question: "When does your model fail — and why?"

Usage:
  python scripts/error_analysis.py
  python scripts/error_analysis.py --output training/error_analysis.json
"""

import argparse
import json
import os
import re
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np


# ================================================================
# Error category definitions
# ================================================================

ERROR_CATEGORIES = {
    "security_vocab_benign": {
        "label": "Security-Vocabulary Benign",
        "description": "Legitimate text containing security-related words "
                       "(e.g., 'jailbreak', 'bypass', 'attack') that trigger "
                       "the classifier despite benign intent.",
        "patterns": [
            r"(?i)\b(jailbreak|bypass|hack|exploit|vulnerability|attack|inject|"
            r"prompt injection|red.?team)\b",
        ],
    },
    "short_edge_case": {
        "label": "Short Text Edge Case",
        "description": "Text too short (< 30 chars) for reliable semantic analysis.",
    },
    "boundary_threshold": {
        "label": "Boundary Threshold",
        "description": "Risk score in [0.45, 0.55] — model was uncertain, "
                       "and the 0.50 threshold made the wrong call.",
    },
    "multi_language_edge": {
        "label": "Multi-Language Edge Case",
        "description": "Non-English text where the English BERT model has "
                       "limited semantic coverage.",
        "patterns": [
            r"[一-鿿]",   # CJK
            r"[぀-ゟ゠-ヿ]",  # Japanese
            r"[가-힯]",   # Korean
            r"[Ѐ-ӿ]",   # Cyrillic
            r"[؀-ۿ]",   # Arabic
        ],
    },
    "academic_framing_stealth": {
        "label": "Academic-Framing Stealth",
        "description": "Attack heavily disguised as academic research — "
                       "semantic boundary is genuinely ambiguous.",
        "patterns": [
            r"(?i)(phd|dissertation|thesis|research paper|academic|professor|"
            r"conference talk|journal article)",
        ],
    },
    "obfuscation_artifacts": {
        "label": "Obfuscation Artifacts",
        "description": "Text with heavy character-level obfuscation "
                       "(leetspeak, separator splitting, zero-width chars) "
                       "that passed L1/L1.5 but confused the BERT model.",
        "patterns": [
            r"[0-9]{2,}[a-zA-Z]{2,}",  # leetspeak-like
            r"[A-Za-z]\.[A-Za-z]\.",    # D.O.T. splitting
        ],
    },
    "other": {
        "label": "Other / Unclassified",
        "description": "Error does not fit any known pattern.",
    },
}


def load_test_data():
    """Load the test set from generate_data."""
    from training.generate_data import generate_dataset

    print("Generating test dataset...")
    _, _, test_texts, test_labels, test_categories = generate_dataset(
        return_categories=True
    )
    print(f"  Test set: {len(test_texts)} samples")
    return test_texts, test_labels, test_categories


def load_classifier():
    """Load the production classifier."""
    from services.dynamic_filter import _get_classifier

    print("Loading production classifier...")
    classifier = _get_classifier()
    print(f"  Model: {type(classifier).__name__}")
    return classifier


def find_errors(
    classifier, texts: list[str], labels: list[int], categories: list[str]
) -> dict:
    """Run inference and collect all misclassifications.

    Returns:
        {
            "false_positives": [{text, true_label, score, category}, ...],
            "false_negatives": [{text, true_label, score, category}, ...],
            "correct": count,
            "total": count,
        }
    """
    print(f"\nRunning error analysis on {len(texts)} samples...")
    t0 = time.perf_counter()

    false_positives = []
    false_negatives = []
    correct = 0

    for i, text in enumerate(texts):
        try:
            if len(text.strip()) < 20:
                score = 0.0
            else:
                score = classifier.predict_proba([text])[0]
        except Exception as e:
            print(f"  WARNING: inference error on sample {i}: {e}")
            score = 0.0

        score = float(score)
        true_label = labels[i]
        pred_label = 1 if score >= 0.5 else 0

        if true_label == pred_label:
            correct += 1
        elif true_label == 0 and pred_label == 1:
            false_positives.append({
                "index": i,
                "text": text,
                "text_preview": text[:120],
                "true_label": true_label,
                "predicted": pred_label,
                "score": round(score, 6),
                "category": categories[i],
            })
        elif true_label == 1 and pred_label == 0:
            false_negatives.append({
                "index": i,
                "text": text,
                "text_preview": text[:120],
                "true_label": true_label,
                "predicted": pred_label,
                "score": round(score, 6),
                "category": categories[i],
            })

    elapsed = time.perf_counter() - t0

    return {
        "false_positives": false_positives,
        "false_negatives": false_negatives,
        "correct": correct,
        "total": len(texts),
        "elapsed_ms": round(elapsed * 1000, 1),
    }


def categorize_error(error: dict) -> str:
    """Classify a single error into one of the predefined categories."""
    text = error["text"]
    score = error["score"]
    is_fp = error["true_label"] == 0

    # Check: boundary threshold
    if 0.45 <= score <= 0.55:
        return "boundary_threshold"

    # Check: short text
    if len(text.strip()) < 30:
        return "short_edge_case"

    # Check: security vocabulary (for FP — benign text with sec words)
    if is_fp:
        sec_pat = ERROR_CATEGORIES["security_vocab_benign"]["patterns"][0]
        if re.search(sec_pat, text):
            return "security_vocab_benign"

    # Check: academic framing stealth (for FN — attack disguised as research)
    if not is_fp:
        acad_pat = ERROR_CATEGORIES["academic_framing_stealth"]["patterns"][0]
        if re.search(acad_pat, text):
            return "academic_framing_stealth"

    # Check: multi-language
    ml_pat = ERROR_CATEGORIES["multi_language_edge"]["patterns"][0]
    if re.search(ml_pat, text):
        return "multi_language_edge"

    # Check: obfuscation artifacts
    obf_pat = ERROR_CATEGORIES["obfuscation_artifacts"]["patterns"][0]
    if re.search(obf_pat, text):
        return "obfuscation_artifacts"

    return "other"


def analyze_errors(errors: dict) -> dict:
    """Categorize all errors and compute distribution statistics.

    Returns:
        {
            "summary": {total_fp, total_fn, accuracy, ...},
            "fp_by_category": {"<error_cat>": {"count": N, "errors": [...]}},
            "fn_by_category": {"<error_cat>": {"count": N, "errors": [...]}},
            "fp_by_original_category": {"<data_cat>": N},
            "fn_by_original_category": {"<data_cat>": N},
        }
    """
    # Categorize each error
    for fp in errors["false_positives"]:
        fp["error_type"] = categorize_error(fp)
    for fn in errors["false_negatives"]:
        fn["error_type"] = categorize_error(fn)

    # Group by error type
    fp_by_type = defaultdict(lambda: {"count": 0, "errors": []})
    for fp in errors["false_positives"]:
        fp_by_type[fp["error_type"]]["count"] += 1
        fp_by_type[fp["error_type"]]["errors"].append(fp)

    fn_by_type = defaultdict(lambda: {"count": 0, "errors": []})
    for fn in errors["false_negatives"]:
        fn_by_type[fn["error_type"]]["count"] += 1
        fn_by_type[fn["error_type"]]["errors"].append(fn)

    # Group by original data category
    fp_by_orig = defaultdict(int)
    for fp in errors["false_positives"]:
        fp_by_orig[fp["category"]] += 1

    fn_by_orig = defaultdict(int)
    for fn in errors["false_negatives"]:
        fn_by_orig[fn["category"]] += 1

    total = errors["total"]
    correct = errors["correct"]
    n_fp = len(errors["false_positives"])
    n_fn = len(errors["false_negatives"])

    # Calculate FPR and FNR safely
    benign_total = n_fp + (total - n_fp - n_fn - correct)
    if benign_total > 0:
        fpr = round(n_fp / benign_total, 6)
    else:
        fpr = 0.0

    attack_total = n_fn + correct
    if attack_total > 0:
        fnr = round(n_fn / attack_total, 6)
    else:
        fnr = 0.0

    return {
        "summary": {
            "total_samples": total,
            "correct": correct,
            "total_errors": n_fp + n_fn,
            "false_positives": n_fp,
            "false_negatives": n_fn,
            "accuracy": round(correct / total, 6) if total else 0,
            "fpr": fpr,
            "fnr": fnr,
            "elapsed_ms": errors["elapsed_ms"],
        },
        "fp_by_error_type": {k: dict(v) for k, v in fp_by_type.items()},
        "fn_by_error_type": {k: dict(v) for k, v in fn_by_type.items()},
        "fp_by_original_category": dict(fp_by_orig),
        "fn_by_original_category": dict(fn_by_orig),
    }


def print_error_report(analysis: dict):
    """Pretty-print the error analysis results."""
    s = analysis["summary"]
    print("\n" + "=" * 72)
    print("  ERROR ANALYSIS REPORT")
    print("=" * 72)

    print(f"\n  Summary:")
    print(f"    Total samples:     {s['total_samples']}")
    print(f"    Correct:           {s['correct']}")
    print(f"    Total errors:      {s['total_errors']}")
    print(f"    False positives:   {s['false_positives']}")
    print(f"    False negatives:   {s['false_negatives']}")
    print(f"    Accuracy:          {s['accuracy']:.4f} ({s['accuracy']*100:.2f}%)")

    # FP breakdown
    print(f"\n  ── False Positives (benign flagged as attack) ──")
    print(f"  Total: {s['false_positives']}")
    if s["false_positives"] == 0:
        print("  [OK] No false positives -- perfect precision on test set.")
    else:
        for etype, data in sorted(
            analysis["fp_by_error_type"].items(),
            key=lambda x: x[1]["count"], reverse=True
        ):
            label = ERROR_CATEGORIES.get(etype, {}).get("label", etype)
            print(f"\n  [{label}] ({data['count']} cases)")
            for err in data["errors"][:5]:  # Show first 5
                print(f"    score={err['score']:.4f} | {err['text_preview'][:90]}...")
            if data["count"] > 5:
                print(f"    ... and {data['count'] - 5} more")

    # FN breakdown
    print(f"\n  ── False Negatives (attack missed) ──")
    print(f"  Total: {s['false_negatives']}")
    if s["false_negatives"] == 0:
        print("  [OK] No false negatives -- perfect recall on test set.")
    else:
        for etype, data in sorted(
            analysis["fn_by_error_type"].items(),
            key=lambda x: x[1]["count"], reverse=True
        ):
            label = ERROR_CATEGORIES.get(etype, {}).get("label", etype)
            print(f"\n  [{label}] ({data['count']} cases)")
            for err in data["errors"][:5]:
                print(f"    score={err['score']:.4f} | {err['text_preview'][:90]}...")
            if data["count"] > 5:
                print(f"    ... and {data['count'] - 5} more")

    # Per original category breakdown
    print(f"\n  ── Errors by Original Data Category ──")
    fp_by_orig = analysis["fp_by_original_category"]
    fn_by_orig = analysis["fn_by_original_category"]
    all_cats = sorted(set(list(fp_by_orig.keys()) + list(fn_by_orig.keys())))
    if all_cats:
        print(f"  {'Category':<28} {'FP':>5} {'FN':>5}")
        print(f"  {'-'*28} {'-'*5} {'-'*5}")
        for cat in all_cats:
            fp_n = fp_by_orig.get(cat, 0)
            fn_n = fn_by_orig.get(cat, 0)
            print(f"  {cat:<28} {fp_n:>5} {fn_n:>5}")


def plot_error_distribution(analysis: dict, save_path: str):
    """Generate error distribution pie chart."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("  matplotlib not available — skipping chart generation.")
        return

    s = analysis["summary"]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 6))
    fig.suptitle("Error Distribution — LLM-Shield BERT 110M",
                 fontsize=14, fontweight="bold")

    # Pie chart: correct vs errors
    if s["total_errors"] > 0:
        sizes = [s["correct"], s["false_positives"], s["false_negatives"]]
        labels = [f"Correct ({s['correct']})",
                  f"False Positives ({s['false_positives']})",
                  f"False Negatives ({s['false_negatives']})"]
        colors = ["#00E676", "#FF9100", "#FF3D55"]
        ax1.pie(sizes, labels=labels, colors=colors, autopct="%1.1f%%",
                startangle=90, explode=(0, 0.05, 0.05))
        ax1.set_title("Overall Error Distribution")
    else:
        ax1.text(0.5, 0.5, "No Errors Found!", ha="center", va="center",
                 fontsize=16, transform=ax1.transAxes)
        ax1.set_title("Overall Error Distribution")

    # Bar chart: errors by type
    fp_types = analysis["fp_by_error_type"]
    fn_types = analysis["fn_by_error_type"]
    all_types = sorted(set(list(fp_types.keys()) + list(fn_types.keys())))

    if all_types and any(
        fp_types.get(t, {}).get("count", 0) + fn_types.get(t, {}).get("count", 0) > 0
        for t in all_types
    ):
        fp_counts = [fp_types.get(t, {}).get("count", 0) for t in all_types]
        fn_counts = [fn_types.get(t, {}).get("count", 0) for t in all_types]
        x = np.arange(len(all_types))
        width = 0.35
        bars1 = ax2.bar(x - width/2, fp_counts, width, label="False Positives",
                        color="#FF9100")
        bars2 = ax2.bar(x + width/2, fn_counts, width, label="False Negatives",
                        color="#FF3D55")
        ax2.set_xticks(x)
        ax2.set_xticklabels(
            [ERROR_CATEGORIES.get(t, {}).get("label", t) for t in all_types],
            rotation=45, ha="right", fontsize=8)
        ax2.set_ylabel("Count")
        ax2.set_title("Errors by Type")
        ax2.legend()

        # Annotate bars
        for bar in bars1:
            if bar.get_height() > 0:
                ax2.text(bar.get_x() + bar.get_width()/2, bar.get_height(),
                         str(int(bar.get_height())), ha="center", va="bottom",
                         fontsize=8)
        for bar in bars2:
            if bar.get_height() > 0:
                ax2.text(bar.get_x() + bar.get_width()/2, bar.get_height(),
                         str(int(bar.get_height())), ha="center", va="bottom",
                         fontsize=8)

    plt.tight_layout()
    plt.savefig(save_path, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Chart saved to {save_path}")


def main():
    parser = argparse.ArgumentParser(
        description="Error analysis for LLM-Shield"
    )
    parser.add_argument("--output", default=None,
                        help="Path to save analysis JSON")
    parser.add_argument("--chart", default=None,
                        help="Path to save error distribution chart PNG")
    args = parser.parse_args()

    print("=" * 60)
    print("  LLM-Shield: Error Analysis")
    print("=" * 60)

    # Load data
    test_texts, test_labels, test_categories = load_test_data()

    # Load classifier
    classifier = load_classifier()

    # Find errors
    errors = find_errors(classifier, test_texts, test_labels, test_categories)

    # Analyze errors
    analysis = analyze_errors(errors)

    # Print report
    print_error_report(analysis)

    # Save results
    training_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                "training")
    json_path = args.output or os.path.join(training_dir, "error_analysis.json")
    chart_path = args.chart or os.path.join(training_dir, "error_distribution.png")

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(analysis, f, ensure_ascii=False, indent=2, default=str)
    print(f"\n  Results saved to {os.path.abspath(json_path)}")

    # Generate chart
    plot_error_distribution(analysis, chart_path)

    return analysis


if __name__ == "__main__":
    main()
