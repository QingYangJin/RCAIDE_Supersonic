"""Error and rank metrics for CMTE#2 (issue #18 section 2.1 and section 6).

The campaign reports prediction accuracy only as a *mechanism* diagnostic, but
the numbers still have to be defined once and reused everywhere: MSE, MAE,
Spearman, Kendall tau-b and top-k overlap, all before and after adaptation.

Ties are handled explicitly because a VLM lattice contains designs whose CL
differs by less than the solver resolution; pretending they are ordered would
inflate every rank correlation.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Sequence

import numpy as np

SCHEMA = "cmte2.metrics.v1"
METRICS_VERSION = "1.0.0"


class MetricsError(RuntimeError):
    """Raised when a metric is handed inconsistent arrays."""


def _pair(prediction: Any, target: Any):
    estimate = np.asarray(prediction, dtype=float).reshape(-1)
    truth = np.asarray(target, dtype=float).reshape(-1)
    if estimate.size != truth.size:
        raise MetricsError(
            "prediction/target length mismatch: %d vs %d" % (estimate.size, truth.size)
        )
    if estimate.size == 0:
        raise MetricsError("cannot score an empty prediction")
    return estimate, truth


def average_ranks(values: Any) -> np.ndarray:
    """Ranks with ties sharing their average rank (1-based)."""
    array = np.asarray(values, dtype=float).reshape(-1)
    order = np.argsort(array, kind="mergesort")
    ranks = np.empty(array.size, dtype=float)
    position = 0
    while position < array.size:
        end = position
        while end + 1 < array.size and array[order[end + 1]] == array[order[position]]:
            end += 1
        ranks[order[position : end + 1]] = 0.5 * (position + end) + 1.0
        position = end + 1
    return ranks


def spearman(prediction: Any, target: Any) -> float:
    """Spearman rho on average ranks; NaN when either side is constant."""
    estimate, truth = _pair(prediction, target)
    if estimate.size < 2:
        return float("nan")
    a = average_ranks(estimate)
    b = average_ranks(truth)
    a_centred = a - a.mean()
    b_centred = b - b.mean()
    denominator = float(np.sqrt(np.sum(a_centred ** 2) * np.sum(b_centred ** 2)))
    if denominator <= 0.0:
        return float("nan")
    return float(np.sum(a_centred * b_centred) / denominator)


def kendall_tau_b(prediction: Any, target: Any) -> float:
    """Kendall tau-b: corrects for ties on either side."""
    estimate, truth = _pair(prediction, target)
    n = estimate.size
    if n < 2:
        return float("nan")
    concordant = 0
    discordant = 0
    ties_estimate = 0
    ties_truth = 0
    for i in range(n - 1):
        for j in range(i + 1, n):
            delta_a = estimate[i] - estimate[j]
            delta_b = truth[i] - truth[j]
            if delta_a == 0.0 and delta_b == 0.0:
                ties_estimate += 1
                ties_truth += 1
            elif delta_a == 0.0:
                ties_estimate += 1
            elif delta_b == 0.0:
                ties_truth += 1
            elif delta_a * delta_b > 0.0:
                concordant += 1
            else:
                discordant += 1
    pairs = 0.5 * n * (n - 1)
    denominator = math.sqrt((pairs - ties_estimate) * (pairs - ties_truth))
    if denominator <= 0.0:
        return float("nan")
    return float((concordant - discordant) / denominator)


def top_k_overlap(prediction: Any, target: Any, k: int, *, tolerance: float = 0.0) -> float:
    """Fraction of the true top-k that the prediction also puts in its top-k.

    ``tolerance`` widens the true top-k into a tie band: every item whose label
    is within ``tolerance`` of the k-th best label counts as genuinely top-k, so
    a prediction is not punished for the arbitrary order of numerically tied
    designs.
    """
    estimate, truth = _pair(prediction, target)
    n = truth.size
    k = int(k)
    if k < 1 or k > n:
        raise MetricsError("k=%r out of range for %d rows" % (k, n))
    threshold = float(np.sort(truth)[::-1][k - 1])
    truth_top = set(np.flatnonzero(truth >= threshold - float(tolerance)).tolist())
    predicted_top = set(np.argsort(-estimate, kind="mergesort")[:k].tolist())
    return float(len(truth_top & predicted_top) / float(len(truth_top)))


def regression_metrics(prediction: Any, target: Any) -> Dict[str, float]:
    """MSE / MAE / RMSE / max error / R^2 (the last NaN for constant targets)."""
    estimate, truth = _pair(prediction, target)
    residual = estimate - truth
    mse = float(np.mean(residual ** 2))
    variance = float(np.sum((truth - truth.mean()) ** 2))
    r2 = float(1.0 - np.sum(residual ** 2) / variance) if variance > 0.0 else float("nan")
    return {
        "n": int(estimate.size),
        "mse": mse,
        "mae": float(np.mean(np.abs(residual))),
        "rmse": float(math.sqrt(mse)),
        "max_abs_error": float(np.max(np.abs(residual))),
        "r2": r2,
    }


def rank_metrics(prediction: Any, target: Any, *, top_k: int = 5) -> Dict[str, float]:
    """Spearman, Kendall tau-b and top-k overlap for one block of designs."""
    estimate, truth = _pair(prediction, target)
    k = int(min(max(1, top_k), estimate.size))
    return {
        "spearman": spearman(estimate, truth),
        "kendall_tau": kendall_tau_b(estimate, truth),
        "top_k": k,
        "top_k_overlap": top_k_overlap(estimate, truth, k),
    }


def score_block(prediction: Any, target: Any, *, top_k: int = 5) -> Dict[str, float]:
    """Every metric the S1 tables need for one (task, arm, K) cell."""
    payload: Dict[str, float] = {}
    payload.update(regression_metrics(prediction, target))
    payload.update(rank_metrics(prediction, target, top_k=top_k))
    return payload


def mean_over_tasks(rows: Sequence[Dict[str, Any]], keys: Sequence[str]) -> Dict[str, float]:
    """Task is the statistical unit: average each key over tasks, ignoring NaN."""
    out: Dict[str, float] = {}
    for key in keys:
        values = [float(row[key]) for row in rows if key in row]
        finite = [value for value in values if math.isfinite(value)]
        out[key] = float(np.mean(finite)) if finite else float("nan")
        out[key + "_n_tasks"] = float(len(finite))
    return out
