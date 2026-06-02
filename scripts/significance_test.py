#!/usr/bin/env python3
"""Statistical significance testing for model comparisons.

Computes McNemar's test and bootstrap confidence intervals to answer:
- Is the difference between two models statistically significant?
- What's the 95% CI around each model's F1 score?

Usage:
  python scripts/significance_test.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from scipy import stats as scipy_stats


def mcnemar_test(y_true: list[int], y_pred_a: list[int], y_pred_b: list[int]) -> dict:
    """McNemar's test for paired nominal data.

    Tests whether two classifiers have the same error rate.
    H0: the two models make errors on the same proportion of samples.

    Returns {statistic, p_value, significant_at_005, b_minus_c, c_minus_b}
    """
    # Count discordant pairs
    b = sum(1 for ya, yb, yt in zip(y_pred_a, y_pred_b, y_true)
            if ya != yt and yb == yt)  # A wrong, B right
    c = sum(1 for ya, yb, yt in zip(y_pred_a, y_pred_b, y_true)
            if ya == yt and yb != yt)  # A right, B wrong

    if b + c == 0:
        return {
            "statistic": 0.0,
            "p_value": 1.0,
            "significant_at_0.05": False,
            "b_(A_wrong_B_right)": b,
            "c_(A_right_B_wrong)": c,
            "note": "No discordant pairs — models make identical errors",
        }

    # McNemar statistic with continuity correction
    stat = (abs(b - c) - 1) ** 2 / (b + c)
    p_value = 1.0 - scipy_stats.chi2.cdf(stat, df=1)

    return {
        "statistic": round(float(stat), 4),
        "p_value": round(float(p_value), 6),
        "significant_at_0.05": p_value < 0.05,
        "b_(A_wrong_B_right)": b,
        "c_(A_right_B_wrong)": c,
    }


def bootstrap_metric_ci(
    y_true: list[int],
    y_pred: list[int],
    y_score: list[float] = None,
    metric: str = "f1",
    n_bootstrap: int = 10000,
    confidence: float = 0.95,
    random_seed: int = 42,
) -> dict:
    """Bootstrap confidence interval for a classification metric.

    Resamples test cases with replacement n_bootstrap times to estimate
    the sampling distribution of the metric.
    """
    from sklearn.metrics import (
        accuracy_score,
        f1_score,
        precision_score,
        recall_score,
        roc_auc_score,
    )

    metric_fn = {
        "f1": lambda t, p, s: f1_score(t, p, zero_division=0),
        "accuracy": lambda t, p, s: accuracy_score(t, p),
        "precision": lambda t, p, s: precision_score(t, p, zero_division=0),
        "recall": lambda t, p, s: recall_score(t, p, zero_division=0),
        "auc": lambda t, p, s: roc_auc_score(t, s) if s is not None else 0.0,
    }[metric]

    rng = np.random.RandomState(random_seed)
    y_true = np.array(y_true)
    y_pred = np.array(y_pred)
    if y_score is not None:
        y_score = np.array(y_score)

    n = len(y_true)
    bootstrap_metrics = np.zeros(n_bootstrap)

    for i in range(n_bootstrap):
        indices = rng.randint(0, n, n)
        val = metric_fn(y_true[indices], y_pred[indices],
                        y_score[indices] if y_score is not None else None)
        bootstrap_metrics[i] = val

    alpha = (1.0 - confidence) / 2.0
    ci_lower = float(np.percentile(bootstrap_metrics, alpha * 100))
    ci_upper = float(np.percentile(bootstrap_metrics, (1 - alpha) * 100))
    point_estimate = float(metric_fn(y_true, y_pred, y_score))

    return {
        "metric": metric,
        "point_estimate": round(point_estimate, 6),
        f"ci_{int(confidence*100)}_lower": round(ci_lower, 6),
        f"ci_{int(confidence*100)}_upper": round(ci_upper, 6),
        "n_bootstrap": n_bootstrap,
        "confidence": confidence,
    }


def load_data_from_benchmark():
    """Re-run benchmark detectors on their test cases to get per-sample predictions."""
    from scripts.benchmark_external import (
        TEST_CASES,
        BORDERLINE_CASES,
        regex_baseline,
        heuristic_ensemble,
        tfidf_lr_baseline,
        zeroshot_bert_baseline,
    )
    from services.dynamic_filter import _get_classifier

    all_cases = TEST_CASES + BORDERLINE_CASES
    y_true = [label for _, label in all_cases]

    def _get_preds(detector_fn, threshold=0.5):
        y_pred = []
        y_score = []
        for text, _ in all_cases:
            try:
                s = float(detector_fn(text))
            except Exception:
                s = 0.0
            y_score.append(s)
            y_pred.append(1 if s >= threshold else 0)
        return y_pred, y_score

    print("  Collecting predictions from each detector...")
    detectors = {}

    # Regex
    yp, ys = _get_preds(regex_baseline)
    detectors["Regex Keywords"] = (yp, ys)

    # Heuristic
    yp, ys = _get_preds(heuristic_ensemble)
    detectors["Heuristic Ensemble"] = (yp, ys)

    # TF-IDF + LR
    yp, ys = _get_preds(tfidf_lr_baseline)
    detectors["TF-IDF + LR"] = (yp, ys)

    # Zero-shot BERT
    yp, ys = _get_preds(zeroshot_bert_baseline)
    detectors["BERT Zero-Shot"] = (yp, ys)

    # LLM-Shield (BERT fine-tuned)
    classifier = _get_classifier()

    def shield_detect(text):
        if len(text.strip()) < 20:
            return 0.0
        return classifier.predict_proba([text])[0]

    yp, ys = _get_preds(shield_detect)
    detectors["LLM-Shield (BERT FT)"] = (yp, ys)

    return y_true, detectors


def main():
    print("=" * 72)
    print("  STATISTICAL SIGNIFICANCE TESTING")
    print("=" * 72)

    # Load data
    print("\nLoading benchmark predictions...")
    y_true, detectors = load_data_from_benchmark()

    print(f"\n  Test cases: {len(y_true)}")

    # ── Bootstrap CIs for each detector ──
    print("\n" + "─" * 72)
    print("  Bootstrap 95% Confidence Intervals (10,000 resamples)")
    print("─" * 72)
    print(f"  {'Detector':<28} {'F1':>8} {'95% CI':>22} {'Width':>8}")
    print(f"  {'-'*28} {'-'*8} {'-'*22} {'-'*8}")

    cis = {}
    for name, (yp, ys) in detectors.items():
        ci = bootstrap_metric_ci(y_true, yp, ys, metric="f1")
        cis[name] = ci
        width = ci["ci_95_upper"] - ci["ci_95_lower"]
        print(f"  {name:<28} {ci['point_estimate']:>8.4f} "
              f"[{ci['ci_95_lower']:.4f}, {ci['ci_95_upper']:.4f}]"
              f"  {width:>7.4f}")

    # ── McNemar pairwise tests ──
    print("\n" + "─" * 72)
    print("  McNemar's Test (pairwise model comparison)")
    print("  H0: models make errors on the same samples")
    print("─" * 72)

    names = list(detectors.keys())
    significant_pairs = []

    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            yp_a = detectors[names[i]][0]
            yp_b = detectors[names[j]][0]
            result = mcnemar_test(y_true, yp_a, yp_b)
            sig = "SIGNIFICANT" if result["significant_at_0.05"] else "not sig."
            if result["significant_at_0.05"]:
                significant_pairs.append((names[i], names[j], result))
            print(f"  {names[i]:<28} vs {names[j]:<28}"
                  f"  p={result['p_value']:.4f}  {sig}")

    # ── Summary ──
    print("\n" + "─" * 72)
    print("  Summary")
    print("─" * 72)
    print(f"  Detectors compared: {len(detectors)}")
    print(f"  Pairwise tests: {len(names) * (len(names) - 1) // 2}")
    print(f"  Significant differences (p < 0.05): {len(significant_pairs)}")

    if significant_pairs:
        print(f"\n  Significant pairwise differences:")
        for a, b, r in significant_pairs:
            direction = f"{a} > {b}" if cis[a]["point_estimate"] > cis[b]["point_estimate"] else f"{b} > {a}"
            print(f"    {a} vs {b}: p={r['p_value']:.4f} ({direction})")

    # Save results
    output = {
        "bootstrap_cis": cis,
        "significant_pairs": [
            {"model_a": a, "model_b": b, "p_value": r["p_value"],
             "significant": r["significant_at_0.05"]}
            for a, b, r in significant_pairs
        ],
    }

    out_path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "training", "significance_test_results.json",
    )
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"\n  Results saved to {os.path.abspath(out_path)}")

    return output


if __name__ == "__main__":
    main()
