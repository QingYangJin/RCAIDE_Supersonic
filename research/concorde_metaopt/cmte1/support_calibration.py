r"""CMTE1 support-set leave-one-out calibration and shrinkage gate weight.

Contract (§2.2):

    w0 = sigmoid(g_psi(z_task))                       (gate prior)
    w* = clip((mean(d_i*b_i) + lambda_K*w0)
              / (mean(d_i*d_i) + lambda_K), 0, 1)
    d_i = p_M^(-i) - p_JT^(-i)
    b_i = y_i - p_JT^(-i)

with the equivalent penalised least-squares reading

    argmin_w  mean[(b_i - w*d_i)^2] + lambda_K*(w - w0)^2 .

Rules this module enforces mechanically, because they are the ones that silently
rot when there is no code guard:

1. **Leave-one-out restarts from the frozen initialisation.**  For support point
   i, both experts are re-adapted on S\{i} starting from their frozen weights.
   They never warm-start from the full-S adapted parameters.  A warm start would
   make p^(-i) depend on y_i and the "held-out" point would leak.
2. **The calibration sees only support labels.**  There is no argument through
   which a query or test label could arrive here.
3. **Degenerate paths return a deterministic fallback**, they do not raise into
   the arm loop: K < 3 (fewer than 3 leave-one-out points) uses the prior w0;
   identical experts (mean d^2 under epsilon) use the prior w0; a failed LOO
   refit drops that point and the effective K shrinks.

lambda_K is frozen as  LAMBDA_BASE * (SUPPORT_K_MAIN / K): small K pulls the
solution towards the prior, large K lets the support labels decide.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract, crossfit as crossfit_mod, experts as expert_mod, tasks as task_mod

SCHEMA = "cmte1.support_calibration.v1"
LAMBDA_BASE = 1.0
MIN_LOO_POINTS = 3
DEGENERATE_D_FLOOR = 1e-12
WEIGHT_EPS = 1e-9


class CalibrationError(RuntimeError):
    """Raised only on programming errors; data pathologies are flagged, not raised."""


def shrinkage_lambda(k: int, *, base: float = LAMBDA_BASE, reference_k: int = contract.SUPPORT_K_MAIN) -> float:
    """lambda_K = base * (reference_k / K): small K shrinks harder towards the prior."""
    if int(k) <= 0:
        raise CalibrationError("support size must be positive, got %r" % (k,))
    return float(base) * float(reference_k) / float(int(k))


def closed_form_weight(
    deltas: Sequence[float],
    residuals: Sequence[float],
    w0: float,
    lambda_k: float,
) -> float:
    """w* = clip((mean(d*b) + lambda*w0) / (mean(d*d) + lambda), 0, 1)."""
    d = np.asarray(list(deltas), dtype=float).reshape(-1)
    b = np.asarray(list(residuals), dtype=float).reshape(-1)
    if d.size != b.size:
        raise CalibrationError("deltas/residuals length mismatch")
    if d.size == 0:
        return float(min(1.0, max(0.0, float(w0))))
    denominator = float(np.mean(d * d)) + float(lambda_k)
    if denominator <= 0.0:
        return float(min(1.0, max(0.0, float(w0))))
    numerator = float(np.mean(d * b)) + float(lambda_k) * float(w0)
    return float(min(1.0, max(0.0, numerator / denominator)))


def loo_predictions(
    fold_model: "crossfit_mod.FoldModel",
    task: "task_mod.CMTETask",
    support_designs: Sequence[Mapping[str, float]],
    support_labels: Sequence[float],
) -> Dict[str, Any]:
    r"""Both experts, each re-adapted from frozen init on S\{i}, predicting point i.

    Returns a dict with per-point predictions, the frozen-initialisation
    fingerprints used, and the number of successful refits.  A failed refit is
    reported as a dropped point (never silently replaced by the full-S fit).
    """
    designs = list(support_designs)
    labels = np.asarray(list(support_labels), dtype=float).reshape(-1)
    if len(designs) != labels.size:
        raise CalibrationError("support designs/labels length mismatch")
    k = labels.size
    normalizer = fold_model.normalizer
    z_labels = normalizer.transform(labels)
    jt_points: List[Optional[float]] = []
    maml_points: List[Optional[float]] = []
    failed: List[int] = []
    frozen_jt = fold_model.jt.frozen_initial_tensors()
    frozen_maml = fold_model.maml.frozen_initial_parameters()
    for index in range(k):
        keep = [j for j in range(k) if j != index]
        held_design = [designs[index]]
        if not keep:
            jt_points.append(None)
            maml_points.append(None)
            failed.append(index)
            continue
        train_x = task_mod.stack_features([designs[j] for j in keep], task)
        train_z = z_labels[keep].reshape(-1, 1)
        query_x = task_mod.stack_features(held_design, task)
        try:
            jt_tensors = fold_model.jt.adapt(train_x, train_z, initial=frozen_jt)
            jt_value = float(
                normalizer.inverse(fold_model.jt.predict_with(query_x, jt_tensors))[0]
            )
            maml_parameters = fold_model.maml.adapt(train_x, train_z, initial=frozen_maml)
            maml_value = float(
                normalizer.inverse(fold_model.maml.predict(query_x, parameters=maml_parameters))[0]
            )
        except Exception as exc:  # a solver-free failure must not kill the arm
            jt_points.append(None)
            maml_points.append(None)
            failed.append(index)
            continue
        if not (math.isfinite(jt_value) and math.isfinite(maml_value)):
            jt_points.append(None)
            maml_points.append(None)
            failed.append(index)
            continue
        jt_points.append(jt_value)
        maml_points.append(maml_value)
    return {
        "jt_points": jt_points,
        "maml_points": maml_points,
        "labels": [float(v) for v in labels],
        "failed_points": failed,
        "n_requested": int(k),
        "frozen_initialisation": {
            "jt_fingerprint": _tensor_fingerprint(frozen_jt),
            "maml_fingerprint": _parameter_fingerprint(frozen_maml),
        },
    }


def _tensor_fingerprint(tensors: Sequence[np.ndarray]) -> str:
    import hashlib

    digest = hashlib.sha256()
    for array in tensors:
        digest.update(np.asarray(array, dtype=float).tobytes())
    return digest.hexdigest()[:16]


def _parameter_fingerprint(parameters: Any) -> str:
    """Fingerprint a frozen initialisation, whatever shape the expert hands back.

    A MAML expert returns a ParameterSet while a plain tensor list is what the
    JT experts produce, and the two-JT control arm feeds the second JT through
    this same calibration path.  Both must hash identically when the numbers are
    identical, so the accessor is duck-typed rather than a hard attribute read.
    """
    tensors = getattr(parameters, "tensors", parameters)
    return _tensor_fingerprint(list(tensors))


def calibrate(
    fold_model: "crossfit_mod.FoldModel",
    task: "task_mod.CMTETask",
    support_designs: Sequence[Mapping[str, float]],
    support_labels: Sequence[float],
    *,
    w0: float,
    lambda_base: float = LAMBDA_BASE,
) -> Dict[str, Any]:
    """Full leave-one-out calibration for one task instance."""
    w0_value = float(min(1.0, max(0.0, float(w0))))
    loo = loo_predictions(fold_model, task, support_designs, support_labels)
    labels = np.asarray(loo["labels"], dtype=float)
    valid: List[int] = []
    deltas: List[float] = []
    residuals: List[float] = []
    for index in range(len(labels)):
        jt_value = loo["jt_points"][index]
        maml_value = loo["maml_points"][index]
        if jt_value is None or maml_value is None:
            continue
        valid.append(index)
        deltas.append(float(maml_value) - float(jt_value))
        residuals.append(float(labels[index]) - float(jt_value))
    effective_k = len(valid)
    lambda_k = shrinkage_lambda(max(1, effective_k), base=lambda_base) if effective_k else float("nan")
    weight = w0_value
    reason = "PRIOR_ONLY"
    if effective_k >= MIN_LOO_POINTS:
        d = np.asarray(deltas, dtype=float)
        if float(np.mean(d * d)) <= DEGENERATE_D_FLOOR:
            weight = w0_value
            reason = "DEGENERATE_EXPERTS_IDENTICAL"
        else:
            weight = closed_form_weight(deltas, residuals, w0_value, lambda_k)
            reason = "LOO_SHRINKAGE"
    elif effective_k > 0:
        reason = "PRIOR_ONLY_TOO_FEW_POINTS"
    else:
        reason = "PRIOR_ONLY_NO_VALID_POINTS"
    return {
        "schema": SCHEMA,
        "task_id": task.task_id,
        "weight": float(min(1.0, max(0.0, weight))),
        "w0": w0_value,
        "lambda_k": float(lambda_k) if math.isfinite(lambda_k) else None,
        "effective_support_k": int(effective_k),
        "requested_support_k": int(len(labels)),
        "deltas": deltas,
        "residuals": residuals,
        "failed_points": list(loo["failed_points"]),
        "fallback_reason": reason,
        "mean_delta_squared": float(np.mean(np.square(deltas))) if deltas else 0.0,
        "frozen_initialisation": loo["frozen_initialisation"],
    }


def fuse(prediction_jt: Any, prediction_maml: Any, weight: float) -> np.ndarray:
    """prediction = w*MAML + (1-w)*JT."""
    w = float(min(1.0, max(0.0, float(weight))))
    jt = np.asarray(prediction_jt, dtype=float)
    maml = np.asarray(prediction_maml, dtype=float)
    if jt.shape != maml.shape:
        raise CalibrationError("expert predictions must share a shape")
    return w * maml + (1.0 - w) * jt
