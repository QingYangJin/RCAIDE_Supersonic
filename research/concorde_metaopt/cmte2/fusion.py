"""CMTE#2 fusion: scale-consistent, rejection-capable support calibration.

Issue #18 section 2.2 keeps CMTE's leave-one-out shape but names the defect in
CMTE#1's arithmetic: the calibration compared *physical* CL predictions, so
``mean(d^2)`` was of order 1e-8 while ``lambda_K`` was of order 1, and the
shrinkage term therefore dominated the data term by eight orders of magnitude.
The resulting weight was pinned near the prior (CMTE#1 reported w* in
0.303-0.375 with ``lambda_base = 1``) and the support labels never got to
decide anything.

The repair is a single change of units:

    d_i = (p_M_i^(-i) - p_J_i^(-i)) / s_train
    b_i = (y_i - p_J_i^(-i)) / s_train
    w*  = clip((mean(d*b) + lambda_K*w0) / (mean(d*d) + lambda_K), 0, 1)

with ``s_train`` the fold's source-label scale (a positive standard deviation
with a floor, computed only from the fold's training tasks).  Both d and b are
now dimensionless and of order one, so a lambda grid of 0 .. 1 spans the whole
range from "let the support decide" to "stay at the prior".

The module also implements the *rejection* half of section 2.2.  A fusion that
cannot beat the better single expert on the source leave-one-out risk is not
forced into the arm: the calibration says so, the weight is reported as
rejected, and the prediction falls back to JT.  Falling back everywhere is
called a robust fallback, never a CMTE advantage.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract as contract1
from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod
from research.concorde_metaopt.cmte1 import support_calibration as calib1
from research.concorde_metaopt.cmte1 import tasks as task_mod
from research.concorde_metaopt.cmte2 import contract

SCHEMA = "cmte2.fusion.v1"
FUSION_VERSION = "1.0.0"

# A fused prediction is rejected when its source leave-one-out error is worse
# than the better single expert's by more than this fraction.  Registered here
# and carried into the S1 selection record; it is never tuned on a test task.
DEFAULT_LOO_RISK_RATIO_MAX = 1.02
# Below this scaled mean(d^2) the two experts are numerically indistinguishable
# and the weight carries no information.
DEFAULT_MIN_MEAN_D_SQUARED = 1e-6
# Effective support below the contract minimum cannot support a LOO estimate.
MIN_LOO_POINTS = contract.REJECTION_K_MIN

REASON_ACCEPTED = "ACCEPTED"
REASON_TOO_FEW_POINTS = "REJECTED_TOO_FEW_LOO_POINTS"
REASON_EXPERTS_IDENTICAL = "REJECTED_EXPERTS_IDENTICAL"
REASON_LOO_RISK = "REJECTED_LOO_RISK"
REASON_NONFINITE = "REJECTED_NONFINITE"


class FusionError(RuntimeError):
    """Raised on a programming error; data pathologies are reported, not raised."""


def train_scale(labels: Sequence[float], *, floor: float = contract.SCALE_FLOOR) -> float:
    """The fold's source-label scale: a floored standard deviation.

    Only the fold's *training* task labels may arrive here.  A standard
    deviation is the natural scale for a squared-error calibration, and the
    floor keeps a degenerate fold from dividing by ~0.
    """
    values = np.asarray(list(labels), dtype=float).reshape(-1)
    if values.size == 0:
        raise FusionError("cannot derive a training scale from zero labels")
    if not np.all(np.isfinite(values)):
        raise FusionError("training labels must be finite")
    spread = float(np.std(values))
    return float(max(spread, float(floor)))


def _spearman(a: Sequence[float], b: Sequence[float]) -> float:
    """Spearman rank correlation with average ranks for ties."""
    left = np.asarray(a, dtype=float).reshape(-1)
    right = np.asarray(b, dtype=float).reshape(-1)
    if left.size != right.size or left.size < 2:
        return float("nan")
    if np.allclose(left, left[0]) or np.allclose(right, right[0]):
        return float("nan")
    left_rank = _average_ranks(left)
    right_rank = _average_ranks(right)
    left_rank = left_rank - left_rank.mean()
    right_rank = right_rank - right_rank.mean()
    denominator = float(np.sqrt(np.sum(left_rank ** 2) * np.sum(right_rank ** 2)))
    if denominator <= 0.0:
        return float("nan")
    return float(np.sum(left_rank * right_rank) / denominator)


def _average_ranks(values: np.ndarray) -> np.ndarray:
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(values.size, dtype=float)
    position = 0
    while position < values.size:
        end = position
        while end + 1 < values.size and values[order[end + 1]] == values[order[position]]:
            end += 1
        average = 0.5 * (position + end) + 1.0
        ranks[order[position : end + 1]] = average
        position = end + 1
    return ranks


@dataclass(frozen=True)
class RejectionPolicy:
    """The pre-registered gates that decide whether a fusion may be used."""

    loo_risk_ratio_max: float = DEFAULT_LOO_RISK_RATIO_MAX
    min_mean_d_squared: float = DEFAULT_MIN_MEAN_D_SQUARED
    min_loo_points: int = MIN_LOO_POINTS

    def __post_init__(self) -> None:
        if self.loo_risk_ratio_max < 1.0:
            raise FusionError("loo_risk_ratio_max must be at least 1")
        if self.min_mean_d_squared < 0.0:
            raise FusionError("min_mean_d_squared must be non-negative")
        if self.min_loo_points < 1:
            raise FusionError("min_loo_points must be positive")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "loo_risk_ratio_max": self.loo_risk_ratio_max,
            "min_mean_d_squared": self.min_mean_d_squared,
            "min_loo_points": self.min_loo_points,
        }


DEFAULT_POLICY = RejectionPolicy()


def _risk(prediction: Sequence[float], labels: Sequence[float]) -> float:
    estimate = np.asarray(prediction, dtype=float).reshape(-1)
    truth = np.asarray(labels, dtype=float).reshape(-1)
    if estimate.size != truth.size or estimate.size == 0:
        return float("nan")
    return float(np.mean((estimate - truth) ** 2))


def risk_ratio_vs_best_single(risk_jt: float, risk_maml: float, risk_fused: float) -> float:
    """fused risk divided by the better single expert (1.0 means no loss)."""
    values = (float(risk_jt), float(risk_maml), float(risk_fused))
    if not all(math.isfinite(value) for value in values):
        return float("inf")
    best = min(values[0], values[1])
    if best > 0.0:
        return float(values[2] / best)
    return 1.0 if values[2] <= 0.0 else float("inf")


def rejection_verdict(
    risk_jt: float,
    risk_maml: float,
    risk_fused: float,
    *,
    policy: RejectionPolicy = DEFAULT_POLICY,
) -> Dict[str, Any]:
    """The pure gate: may this fusion be used, and if not which expert stands in?

    Kept separate from scaled_calibration so the gate can be exercised on
    fabricated risk triples.  That matters because leave-one-out residuals
    satisfy sum_i b_i = 0 exactly, so a constant expert gap always drives the
    closed-form weight to zero and an end-to-end test can never reach the risk
    branch on its own.
    """
    ratio = risk_ratio_vs_best_single(risk_jt, risk_maml, risk_fused)
    finite = all(math.isfinite(float(v)) for v in (risk_jt, risk_maml, risk_fused))
    if not finite:
        return {
            "accepted": False,
            "rejection_reason": REASON_NONFINITE,
            "fallback_to": "JT",
            "weight": 0.0,
            "risk_ratio": ratio,
        }
    if ratio <= policy.loo_risk_ratio_max:
        return {
            "accepted": True,
            "rejection_reason": REASON_ACCEPTED,
            "fallback_to": None,
            "weight": None,
            "risk_ratio": ratio,
        }
    use_jt = float(risk_jt) <= float(risk_maml)
    return {
        "accepted": False,
        "rejection_reason": REASON_LOO_RISK,
        "fallback_to": "JT" if use_jt else "MAML",
        "weight": 0.0 if use_jt else 1.0,
        "risk_ratio": ratio,
    }

def calibration_points(
    fold_model: "crossfit_mod.FoldModel",
    task: "task_mod.CMTETask",
    support_designs: Sequence[Mapping[str, float]],
    support_labels: Sequence[float],
    *,
    scale: float,
) -> Dict[str, Any]:
    """Run the leave-one-out refits once and return every residual it produced.

    Both the raw (physical CL) and the scaled (divided by s_train) deltas are
    kept: the raw pair is what CMTE#1 consumed and what the diagnosis has to
    quote, the scaled pair is what the new weight rule consumes.  Separating
    this from the weight rule lets a caller sweep ``lambda_base`` over the same
    refits -- six lambdas would otherwise mean six full leave-one-out passes.
    """
    if scale is None or not math.isfinite(float(scale)) or float(scale) <= 0.0:
        raise FusionError("scale must be a positive finite number")
    s_train = float(scale)
    loo = calib1.loo_predictions(fold_model, task, support_designs, support_labels)
    labels = np.asarray(loo["labels"], dtype=float)
    jt_points: List[float] = []
    maml_points: List[float] = []
    truth: List[float] = []
    deltas_raw: List[float] = []
    residuals_raw: List[float] = []
    deltas_scaled: List[float] = []
    residuals_scaled: List[float] = []
    for index in range(labels.size):
        jt_value = loo["jt_points"][index]
        maml_value = loo["maml_points"][index]
        if jt_value is None or maml_value is None:
            continue
        jt_points.append(float(jt_value))
        maml_points.append(float(maml_value))
        truth.append(float(labels[index]))
        deltas_raw.append(float(maml_value) - float(jt_value))
        residuals_raw.append(float(labels[index]) - float(jt_value))
        deltas_scaled.append((float(maml_value) - float(jt_value)) / s_train)
        residuals_scaled.append((float(labels[index]) - float(jt_value)) / s_train)
    mean_d_squared_raw = float(np.mean(np.square(deltas_raw))) if deltas_raw else 0.0
    mean_d_squared_scaled = (
        float(np.mean(np.square(deltas_scaled))) if deltas_scaled else 0.0
    )
    return {
        "task_id": task.task_id,
        "scale": s_train,
        "requested_support_k": int(labels.size),
        "effective_support_k": int(len(deltas_scaled)),
        "failed_points": list(loo["failed_points"]),
        "jt_points": jt_points,
        "maml_points": maml_points,
        "truth": truth,
        "deltas_raw": deltas_raw,
        "residuals_raw": residuals_raw,
        "deltas_scaled": deltas_scaled,
        "residuals_scaled": residuals_scaled,
        "mean_d_squared_raw": mean_d_squared_raw,
        "mean_d_squared_scaled": mean_d_squared_scaled,
        "risk_jt": _risk(jt_points, truth),
        "risk_maml": _risk(maml_points, truth),
        "loo_spearman_jt": _spearman(jt_points, truth),
        "frozen_initialisation": loo["frozen_initialisation"],
    }


def weight_for_lambda(
    points: Mapping[str, Any],
    *,
    w0: float,
    lambda_base: float = contract.LAMBDA_BASE_DEFAULT,
    policy: RejectionPolicy = DEFAULT_POLICY,
) -> Dict[str, Any]:
    """Apply the CMTE-v2 weight rule (and the rejection gate) to one LOO block.

    Everything the weight depends on except lambda lives in ``points``, so the
    lambda grid is a pure re-solve on identical residuals.  A rejected record
    still carries a weight in {0, 1} so the applied mixture and the reported
    fallback can never disagree.
    """
    effective_k = int(points["effective_support_k"])
    deltas_scaled = points["deltas_scaled"]
    residuals_scaled = points["residuals_scaled"]
    mean_d_squared_raw = float(points["mean_d_squared_raw"])
    mean_d_squared_scaled = float(points["mean_d_squared_scaled"])
    w0_value = float(min(1.0, max(0.0, float(w0))))
    lambda_k = (
        calib1.shrinkage_lambda(max(1, effective_k), base=lambda_base)
        if effective_k
        else float("nan")
    )
    lambda_ratio_raw = (
        float(lambda_k) / mean_d_squared_raw if mean_d_squared_raw > 0.0 else float("inf")
    )
    lambda_ratio_scaled = (
        float(lambda_k) / mean_d_squared_scaled
        if mean_d_squared_scaled > 0.0
        else float("inf")
    )
    weight = 0.0
    reason = REASON_TOO_FEW_POINTS if effective_k < policy.min_loo_points else REASON_ACCEPTED
    if reason == REASON_ACCEPTED:
        if mean_d_squared_scaled <= policy.min_mean_d_squared:
            reason = REASON_EXPERTS_IDENTICAL
            weight = 0.0
        else:
            weight = calib1.closed_form_weight(
                deltas_scaled, residuals_scaled, w0_value, float(lambda_k)
            )
    jt_points = list(points["jt_points"])
    maml_points = list(points["maml_points"])
    truth = list(points["truth"])
    risk_jt = float(points["risk_jt"])
    risk_maml = float(points["risk_maml"])
    risk_fused = _risk(
        [weight * maml_value + (1.0 - weight) * jt_value
         for jt_value, maml_value in zip(jt_points, maml_points)],
        truth,
    )
    risk_ratio = risk_ratio_vs_best_single(risk_jt, risk_maml, risk_fused)
    if reason == REASON_ACCEPTED:
        verdict = rejection_verdict(risk_jt, risk_maml, risk_fused, policy=policy)
        if not verdict["accepted"]:
            reason = verdict["rejection_reason"]
            weight = float(verdict["weight"])
        risk_ratio = float(verdict["risk_ratio"])
    elif not all(math.isfinite(value) for value in (risk_jt, risk_maml, risk_fused)):
        reason = REASON_NONFINITE
        weight = 0.0
    accepted = reason == REASON_ACCEPTED
    fallback_to = None if accepted else ("MAML" if weight >= 1.0 else "JT")
    # The reported fused risk must describe the mixture that is actually used,
    # so it is recomputed after a rejection has overridden the weight.
    applied = float(min(1.0, max(0.0, weight)))
    risk_fused = _risk(
        [applied * maml_value + (1.0 - applied) * jt_value
         for jt_value, maml_value in zip(jt_points, maml_points)],
        truth,
    )
    return {
        "lambda_base": float(lambda_base),
        "lambda_k": float(lambda_k) if math.isfinite(lambda_k) else None,
        "w0": w0_value,
        "weight": applied,
        "accepted": bool(accepted),
        "fallback_to": fallback_to,
        "rejection_reason": reason,
        "mean_d_squared_raw": mean_d_squared_raw,
        "mean_d_squared_scaled": mean_d_squared_scaled,
        "lambda_ratio_raw": float(lambda_ratio_raw),
        "lambda_ratio_scaled": float(lambda_ratio_scaled),
        "loo_risk_jt": risk_jt,
        "loo_risk_maml": risk_maml,
        "loo_risk_fused": risk_fused,
        "loo_risk_ratio_fused_over_best_single": risk_ratio,
        "loo_spearman_fused": _spearman(
            [applied * maml_value + (1.0 - applied) * jt_value
             for jt_value, maml_value in zip(jt_points, maml_points)],
            truth,
        ),
    }


def scaled_calibration(
    fold_model: "crossfit_mod.FoldModel",
    task: "task_mod.CMTETask",
    support_designs: Sequence[Mapping[str, float]],
    support_labels: Sequence[float],
    *,
    w0: float,
    scale: float,
    lambda_base: float = contract.LAMBDA_BASE_DEFAULT,
    policy: RejectionPolicy = DEFAULT_POLICY,
) -> Dict[str, Any]:
    """Scale-consistent leave-one-out calibration plus the rejection verdict.

    Every number the contract asks to be recorded is in the returned dict: the
    raw and scaled mean(d^2), the lambda-to-data ratio on both scales (the two
    numbers that diagnose the CMTE#1 defect), w0 and w*, the three LOO risks,
    the rank correlation change, and the rejection reason.
    """
    points = calibration_points(
        fold_model, task, support_designs, support_labels, scale=scale
    )
    block = weight_for_lambda(
        points, w0=w0, lambda_base=lambda_base, policy=policy
    )
    record = {
        "schema": SCHEMA,
        "fusion_version": FUSION_VERSION,
        "task_id": points["task_id"],
        "scale": points["scale"],
        "effective_support_k": points["effective_support_k"],
        "requested_support_k": points["requested_support_k"],
        "failed_points": points["failed_points"],
        "loo_spearman_jt": points["loo_spearman_jt"],
        "frozen_initialisation": points["frozen_initialisation"],
    }
    record.update(block)
    return record

def predicted_weight(record: Mapping[str, Any]) -> float:
    """The mixture weight the record says was applied.

    A rejected record still carries a weight: rejection chooses a fallback, it
    does not leave the weight undefined.  A record that fell back to JT reports
    0.0 and one that fell back to MAML reports 1.0; the fallback_to field says
    which, so a reader never has to infer it from the number alone.
    """
    return float(min(1.0, max(0.0, float(record.get("weight") or 0.0))))


def fuse(prediction_jt: Any, prediction_maml: Any, weight: float) -> np.ndarray:
    """prediction = w*MAML + (1-w)*JT (a rejected fusion simply carries w=0/1)."""
    jt = np.asarray(prediction_jt, dtype=float)
    maml = np.asarray(prediction_maml, dtype=float)
    if jt.shape != maml.shape:
        raise FusionError("expert predictions must share a shape")
    w = float(min(1.0, max(0.0, float(weight))))
    return w * maml + (1.0 - w) * jt
