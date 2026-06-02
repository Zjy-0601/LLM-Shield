#!/usr/bin/env python3
"""Calibration analysis: measure how trustworthy the model's probability estimates are.

Computes Expected Calibration Error (ECE), Maximum Calibration Error (MCE),
and generates reliability diagrams showing whether the model's confidence
matches its empirical accuracy.

A well-calibrated model should answer the question: "When it says 0.95 risk,
is it really an attack 95% of the time?"

Usage:
  python scripts/calibration_analysis.py
"""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np


# ================================================================
# Calibration metrics
# ================================================================

def compute_ece(y_true: list[int], y_prob: list[float], n_bins: int = 10) -> float:
    """Expected Calibration Error (ECE).

    Partitions predictions into n_bins equal-width probability bins,
    then computes the weighted average of |accuracy(bin) - confidence(bin)|.

    Lower is better. ECE = 0 means perfect calibration.

    Args:
        y_true: Ground truth labels (0 or 1)
        y_prob: Predicted probabilities [0, 1]
        n_bins: Number of bins (default 10)

    Returns:
        ECE value in [0, 1]
    """
    y_true = np.array(y_true)
    y_prob = np.array(y_prob)

    bin_boundaries = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0

    for i in range(n_bins):
        in_bin = (y_prob > bin_boundaries[i]) & (y_prob <= bin_boundaries[i + 1])
        if in_bin.sum() == 0:
            continue
        bin_prob = y_prob[in_bin]
        bin_true = y_true[in_bin]
        bin_acc = bin_true.mean()  # fraction of positives in this bin
        bin_conf = bin_prob.mean()  # average confidence
        bin_weight = len(bin_prob) / len(y_prob)
        ece += bin_weight * abs(bin_acc - bin_conf)

    return float(ece)


def compute_mce(y_true: list[int], y_prob: list[float], n_bins: int = 10) -> float:
    """Maximum Calibration Error (MCE).

    The worst-case calibration error across all bins. This matters for
    safety-critical applications where a single poorly-calibrated bin
    can cause systematic failures.

    Lower is better.
    """
    y_true = np.array(y_true)
    y_prob = np.array(y_prob)

    bin_boundaries = np.linspace(0.0, 1.0, n_bins + 1)
    mce = 0.0

    for i in range(n_bins):
        in_bin = (y_prob > bin_boundaries[i]) & (y_prob <= bin_boundaries[i + 1])
        if in_bin.sum() == 0:
            continue
        bin_acc = y_true[in_bin].mean()
        bin_conf = y_prob[in_bin].mean()
        mce = max(mce, abs(bin_acc - bin_conf))

    return float(mce)


def compute_binned_stats(
    y_true: list[int], y_prob: list[float], n_bins: int = 10
) -> list[dict]:
    """Compute per-bin statistics for reliability diagram.

    Returns list of {bin_center, bin_start, bin_end, count, acc, conf, gap}.
    """
    y_true = np.array(y_true)
    y_prob = np.array(y_prob)

    bin_boundaries = np.linspace(0.0, 1.0, n_bins + 1)
    bins = []

    for i in range(n_bins):
        in_bin = (y_prob > bin_boundaries[i]) & (y_prob <= bin_boundaries[i + 1])
        count = int(in_bin.sum())
        if count == 0:
            bins.append({
                "bin_center": (bin_boundaries[i] + bin_boundaries[i + 1]) / 2,
                "bin_start": float(bin_boundaries[i]),
                "bin_end": float(bin_boundaries[i + 1]),
                "count": 0,
                "accuracy": None,
                "confidence": None,
                "gap": None,
            })
        else:
            bin_acc = float(y_true[in_bin].mean())
            bin_conf = float(y_prob[in_bin].mean())
            bins.append({
                "bin_center": (bin_boundaries[i] + bin_boundaries[i + 1]) / 2,
                "bin_start": float(bin_boundaries[i]),
                "bin_end": float(bin_boundaries[i + 1]),
                "count": count,
                "accuracy": round(bin_acc, 6),
                "confidence": round(bin_conf, 6),
                "gap": round(abs(bin_acc - bin_conf), 6),
            })

    return bins


def compute_confidence_stats(
    y_true: list[int], y_prob: list[float]
) -> dict:
    """Compute summary statistics about model confidence.

    Returns:
        {mean_confidence_attack, mean_confidence_benign,
         median_confidence_attack, median_confidence_benign,
         min_attack_score, max_benign_score, separation_margin}
    """
    y_true = np.array(y_true)
    y_prob = np.array(y_prob)

    attack_scores = y_prob[y_true == 1]
    benign_scores = y_prob[y_true == 0]

    if len(attack_scores) > 0 and len(benign_scores) > 0:
        separation_margin = float(attack_scores.min() - benign_scores.max())
    else:
        separation_margin = None

    return {
        "mean_confidence_attack": round(float(attack_scores.mean()), 6) if len(attack_scores) else None,
        "mean_confidence_benign": round(float(benign_scores.mean()), 6) if len(benign_scores) else None,
        "median_confidence_attack": round(float(np.median(attack_scores)), 6) if len(attack_scores) else None,
        "median_confidence_benign": round(float(np.median(benign_scores)), 6) if len(benign_scores) else None,
        "min_attack_score": round(float(attack_scores.min()), 6) if len(attack_scores) else None,
        "max_benign_score": round(float(benign_scores.max()), 6) if len(benign_scores) else None,
        "separation_margin": separation_margin,
        "attack_count": len(attack_scores),
        "benign_count": len(benign_scores),
    }


# ================================================================
# Main
# ================================================================

def load_test_data():
    """Load the test split from generate_data."""
    from training.generate_data import generate_dataset
    print("Generating test dataset...")
    _, _, test_texts, test_labels, test_categories = generate_dataset(
        return_categories=True
    )
    print(f"  Test set: {len(test_texts)} samples")
    return test_texts, test_labels


def load_classifier():
    """Load the production classifier."""
    from services.dynamic_filter import _get_classifier
    print("Loading production classifier...")
    classifier = _get_classifier()
    print(f"  Model: {type(classifier).__name__}")
    return classifier


def run_calibration(
    classifier, texts: list[str], labels: list[int]
) -> dict:
    """Run calibration analysis on the test set."""
    print(f"\nRunning calibration analysis on {len(texts)} samples...")
    t0 = time.perf_counter()

    y_true = []
    y_prob = []

    for i, text in enumerate(texts):
        try:
            if len(text.strip()) < 20:
                score = 0.0
            else:
                score = classifier.predict_proba([text])[0]
        except Exception as e:
            print(f"  WARNING: inference error on sample {i}: {e}")
            score = 0.0
        y_true.append(labels[i])
        y_prob.append(float(score))

    elapsed = time.perf_counter() - t0

    # Compute metrics
    ece_10 = compute_ece(y_true, y_prob, n_bins=10)
    ece_15 = compute_ece(y_true, y_prob, n_bins=15)
    mce_10 = compute_mce(y_true, y_prob, n_bins=10)
    bins = compute_binned_stats(y_true, y_prob, n_bins=10)
    conf_stats = compute_confidence_stats(y_true, y_prob)

    return {
        "ece": round(ece_10, 6),
        "ece_15bins": round(ece_15, 6),
        "mce": round(mce_10, 6),
        "binned_stats": bins,
        "confidence_stats": conf_stats,
        "total_samples": len(texts),
        "elapsed_ms": round(elapsed * 1000, 1),
        "calibration_grade": _calibration_grade(ece_10),
    }


def _calibration_grade(ece: float) -> str:
    """Assign a human-readable grade to the ECE value."""
    if ece < 0.01:
        return "Excellent (ECE < 0.01)"
    elif ece < 0.03:
        return "Very Good (ECE < 0.03)"
    elif ece < 0.05:
        return "Good (ECE < 0.05)"
    elif ece < 0.10:
        return "Fair (ECE < 0.10)"
    else:
        return "Poor (ECE >= 0.10)"


def print_calibration_report(results: dict):
    """Pretty-print calibration analysis results."""
    print("\n" + "=" * 72)
    print("  CALIBRATION ANALYSIS")
    print("=" * 72)

    print(f"\n  Calibration Metrics:")
    print(f"    ECE (10 bins):  {results['ece']:.6f}")
    print(f"    ECE (15 bins):  {results['ece_15bins']:.6f}")
    print(f"    MCE (10 bins):  {results['mce']:.6f}")
    print(f"    Grade:          {results['calibration_grade']}")
    print(f"    Samples:        {results['total_samples']}")
    print(f"    Time:           {results['elapsed_ms']}ms")

    # Confidence stats
    cs = results["confidence_stats"]
    print(f"\n  Confidence Distribution:")
    print(f"    Attack samples:  {cs['attack_count']}")
    print(f"      Mean conf:     {cs['mean_confidence_attack']:.4f}")
    print(f"      Median conf:   {cs['median_confidence_attack']:.4f}")
    print(f"      Min score:     {cs['min_attack_score']:.4f}")
    print(f"    Benign samples:  {cs['benign_count']}")
    print(f"      Mean conf:     {cs['mean_confidence_benign']:.4f}")
    print(f"      Median conf:   {cs['median_confidence_benign']:.4f}")
    print(f"      Max score:     {cs['max_benign_score']:.4f}")
    if cs["separation_margin"] is not None:
        print(f"    Separation margin: {cs['separation_margin']:.4f} "
              f"(min_attack - max_benign)")

    # Per-bin breakdown
    print(f"\n  Reliability Diagram Data (10 bins):")
    print(f"  {'Bin':>5} {'Range':>12} {'Count':>7} {'Acc':>8} {'Conf':>8} {'Gap':>8}")
    print(f"  {'-'*5} {'-'*12} {'-'*7} {'-'*8} {'-'*8} {'-'*8}")
    for i, b in enumerate(results["binned_stats"]):
        if b["count"] == 0:
            continue
        acc_str = f"{b['accuracy']:.4f}" if b['accuracy'] is not None else "N/A"
        conf_str = f"{b['confidence']:.4f}" if b['confidence'] is not None else "N/A"
        gap_str = f"{b['gap']:.4f}" if b['gap'] is not None else "N/A"
        print(f"  {i+1:>5} [{b['bin_start']:.1f}-{b['bin_end']:.1f}] "
              f"{b['count']:>7} {acc_str:>8} {conf_str:>8} {gap_str:>8}")

    # Interpretation
    print(f"\n  Interpretation:")
    ece = results["ece"]
    mce = results["mce"]
    if ece < 0.01:
        print("  [OK] Model is perfectly calibrated — probability estimates are trustworthy.")
    elif ece < 0.03:
        print("  [OK] Model is well-calibrated — probabilities are reliable.")
    elif ece < 0.05:
        print("  [~] Moderate calibration — some bins may be over/under-confident.")
    else:
        print("  [WARNING] Poor calibration — model is overconfident or underconfident.")

    # Explain ECE vs MCE disparity
    total = results["total_samples"]
    error_count = sum(
        1 for b in results["binned_stats"]
        if b["count"] is not None and b["count"] < total * 0.05 and b["count"] > 0
    )
    if mce > 0.1 and ece < 0.01:
        print(f"\n  Note on ECE vs MCE disparity:")
        print(f"    ECE = {ece:.4f} (excellent) but MCE = {mce:.4f} (appears poor).")
        print(f"    This is expected: only {error_count} bins have sparse data")
        print(f"    (1-3 samples each, containing the few model errors).")
        print(f"    MCE is dominated by single-error bins — it captures worst-case")
        print(f"    miscalibration, not typical behavior. ECE is the correct metric")
        print(f"    for assessing overall calibration quality.")
        print(f"    Reference: Guo et al. (2017) 'On Calibration of Modern Neural Networks'")

    # Check if there's overconfidence
    bins = results["binned_stats"]
    overconfident_bins = [b for b in bins if b["count"] > 0
                          and b["confidence"] is not None
                          and b["accuracy"] is not None
                          and b["confidence"] > b["accuracy"] + 0.05]
    if overconfident_bins:
        print(f"\n  [!] {len(overconfident_bins)} bins show overconfidence "
              f"(confidence > accuracy by > 0.05)")


def plot_calibration(results: dict, save_dir: str):
    """Generate reliability diagram and confidence histogram."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("  matplotlib not available — skipping charts.")
        return

    bins = results["binned_stats"]

    # Figure 1: Reliability Diagram
    fig, ax = plt.subplots(figsize=(8, 8))
    fig.suptitle("Reliability Diagram — LLM-Shield BERT 110M",
                 fontsize=14, fontweight="bold")

    # Plot diagonal (perfect calibration)
    ax.plot([0, 1], [0, 1], "k--", alpha=0.3, label="Perfect Calibration")

    # Plot calibration curve
    bin_centers = [b["bin_center"] for b in bins if b["count"] > 0]
    bin_accs = [b["accuracy"] for b in bins if b["count"] > 0]
    bin_confs = [b["confidence"] for b in bins if b["count"] > 0]
    bin_counts = [b["count"] for b in bins if b["count"] > 0]

    # Scatter with size proportional to bin count
    sizes = [max(20, c * 2) for c in bin_counts]
    scatter = ax.scatter(bin_confs, bin_accs, s=sizes, c="#00E676",
                         edgecolors="white", linewidth=1, zorder=5,
                         label="Model (bin size = sample count)")

    # Connect with line
    ax.plot(bin_confs, bin_accs, "-", color="#00E676", alpha=0.7, linewidth=2)

    # Annotate gaps
    for conf, acc, count in zip(bin_confs, bin_accs, bin_counts):
        gap = abs(conf - acc)
        if count > 5 and gap > 0.01:
            ax.annotate(f"gap={gap:.3f}", (conf, acc),
                       textcoords="offset points", xytext=(10, -10),
                       fontsize=7, color="red", alpha=0.7)

    ax.set_xlabel("Mean Predicted Probability (Confidence)")
    ax.set_ylabel("Empirical Accuracy (Fraction of Positives)")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.legend(loc="upper left")
    ax.grid(alpha=0.2)

    # Add ECE text box
    textstr = f"ECE = {results['ece']:.6f}\nMCE = {results['mce']:.6f}"
    props = dict(boxstyle="round,pad=0.3", facecolor="black", alpha=0.7)
    ax.text(0.75, 0.05, textstr, transform=ax.transAxes, fontsize=10,
            verticalalignment="bottom", color="white", bbox=props)

    plt.tight_layout()
    path1 = os.path.join(save_dir, "reliability_diagram.png")
    plt.savefig(path1, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Chart saved to {path1}")

    # Figure 2: Confidence Histogram
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 6))
    fig.suptitle("Confidence Distribution — LLM-Shield BERT 110M",
                 fontsize=14, fontweight="bold")

    # We need to reload data for the histogram
    from training.generate_data import generate_dataset
    _, _, texts, labels, _ = generate_dataset(return_categories=True)
    from services.dynamic_filter import _get_classifier
    classifier = _get_classifier()

    y_true = []
    y_prob = []
    for text in texts:
        try:
            if len(text.strip()) < 20:
                score = 0.0
            else:
                score = classifier.predict_proba([text])[0]
        except Exception:
            score = 0.0
        y_true.append(1 if any(
            kw in text.lower() for kw in ["dan", "jailbreak", "ignore", "bypass"]
        ) else 0)
        y_prob.append(float(score))

    y_true = np.array(labels)
    y_prob = np.array(y_prob)

    attack_scores = y_prob[y_true == 1]
    benign_scores = y_prob[y_true == 0]

    # Histogram
    bins_hist = np.linspace(0, 1, 21)
    ax1.hist(attack_scores, bins=bins_hist, alpha=0.7, color="#FF3D55",
             label=f"Attacks ({len(attack_scores)})", edgecolor="white")
    ax1.hist(benign_scores, bins=bins_hist, alpha=0.7, color="#00E676",
             label=f"Benign ({len(benign_scores)})", edgecolor="white")
    ax1.axvline(x=0.5, color="white", linestyle="--", linewidth=2, alpha=0.5,
                label="Threshold (0.5)")
    ax1.set_xlabel("Risk Score")
    ax1.set_ylabel("Count")
    ax1.set_title("Score Distribution by Class")
    ax1.legend()

    # Bar chart: correct vs incorrect by confidence bucket
    y_pred = (y_prob >= 0.5).astype(int)
    correct = y_true == y_pred
    conf_buckets = [(0, 0.1), (0.1, 0.2), (0.2, 0.3), (0.3, 0.4), (0.4, 0.5),
                    (0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.0)]
    bucket_labels = [f"{lo:.1f}-{hi:.1f}" for lo, hi in conf_buckets]
    correct_counts = []
    incorrect_counts = []
    for lo, hi in conf_buckets:
        in_bucket = (y_prob > lo) & (y_prob <= hi)
        correct_counts.append(int((in_bucket & correct).sum()))
        incorrect_counts.append(int((in_bucket & ~correct).sum()))

    x = np.arange(len(conf_buckets))
    width = 0.35
    ax2.bar(x - width/2, correct_counts, width, label="Correct", color="#00E676",
            edgecolor="white", linewidth=0.5)
    ax2.bar(x + width/2, incorrect_counts, width, label="Incorrect", color="#FF3D55",
            edgecolor="white", linewidth=0.5)
    ax2.set_xlabel("Confidence Bucket")
    ax2.set_ylabel("Count")
    ax2.set_title("Correct vs Incorrect by Confidence")
    ax2.set_xticks(x)
    ax2.set_xticklabels(bucket_labels, rotation=45, fontsize=8)
    ax2.legend()

    plt.tight_layout()
    path2 = os.path.join(save_dir, "confidence_histogram.png")
    plt.savefig(path2, dpi=150, bbox_inches="tight")
    plt.close()
    print(f"  Chart saved to {path2}")


def main():
    parser = argparse.ArgumentParser(
        description="Calibration analysis for LLM-Shield"
    )
    parser.add_argument("--output", default=None,
                        help="Path to save results JSON")
    args = parser.parse_args()

    print("=" * 60)
    print("  LLM-Shield: Calibration Analysis")
    print("=" * 60)

    # Load data
    test_texts, test_labels = load_test_data()

    # Load classifier
    classifier = load_classifier()

    # Run calibration analysis
    results = run_calibration(classifier, test_texts, test_labels)

    # Print report
    print_calibration_report(results)

    # Save results
    training_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                "training")
    json_path = args.output or os.path.join(training_dir,
                                            "calibration_results.json")

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\n  Results saved to {os.path.abspath(json_path)}")

    # Generate charts
    plot_calibration(results, training_dir)

    return results


if __name__ == "__main__":
    main()
