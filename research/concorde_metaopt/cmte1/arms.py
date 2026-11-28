"""Route-A predictors: the seven arms expressed as live support-conditional models.

Every arm exposes the same route_a.ArmPredictor protocol.  The only thing that
differs is *which experts* it fuses and *how* the fusion weight is chosen:

  SOBOL                     no model at all (non-learning reference)
  COND_JT                   supervised JT adapted on the support set
  COND_MAML                 FULL MAML adapted on the support set
  EQUAL_JT_MAML             fixed 0.5 / 0.5 average
  PAPER_INSPIRED_STACKING   gradient-boosted stacker over both experts
  TWO_JT_GATED_RANK         two JT nets + gate + LOO shrinkage + rank loss
  CMTE                      JT + MAML + calibrated gate + rank loss

The last two share one calibration path, which is the point of the two-JT arm:
it isolates how much of the CMTE gain is the meta-learner rather than the
gating machinery, because the second network has the same capacity and the
same training budget.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import crossfit as crossfit_mod
from research.concorde_metaopt.cmte1 import tasks as task_mod

SCHEMA = "cmte1.arms.v1"
ARMS_VERSION = "1.0.0"
DEFAULT_STACKER = "GB"
STACKING_FEATURES = (
    "jt_prediction",
    "maml_prediction",
    "alpha_normalised",
    "twist_normalised",
    "distance_to_source_box",
)


class ArmsError(RuntimeError):
    """Raised when an arm predictor cannot be built or queried."""


@dataclass
class ArmsBundle:
    """Everything one route-A predictor needs, all fitted before any test task.

    One bundle serves the six learning arms: they are different *readouts* of the
    same two trained experts (plus, for the two-JT control, a second JT net with
    identical capacity).  Handing each arm its own copy of the experts would make
    the arms incomparable for reasons that have nothing to do with the gate.
    """

    model: Any
    gate_prior: Any = None
    second_jt: Any = None
    stacker: Any = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        normalizer = None
        if self.model is not None and getattr(self.model, "normalizer", None) is not None:
            normalizer = self.model.normalizer.to_dict()
        return {
            "schema": SCHEMA,
            "arms_version": ARMS_VERSION,
            "fold": getattr(self.model, "fold", None),
            "normalizer": normalizer,
            "jt": None if self.model is None else self.model.jt.save(),
            "maml": None if self.model is None else self.model.maml.save(),
            "gate_prior": None if self.gate_prior is None else self.gate_prior.save(),
            "second_jt": None if self.second_jt is None else self.second_jt.save(),
            "stacker": None if self.stacker is None else str(type(self.stacker).__name__),
            "metadata": self.metadata,
        }


def designs_from_features(rows: Sequence[Sequence[float]]) -> List[Dict[str, float]]:
    """Unit-box design rows to the physical four-variable dicts."""
    return [task_mod.design_from_feature(row) for row in rows]


def stack_feature_rows(task: Any, rows: Sequence[Sequence[float]]) -> np.ndarray:
    """Unit-box design rows plus the task condition, in the experts' 6-D layout."""
    return task_mod.stack_features(designs_from_features(rows), task)


def flat(values: Any) -> np.ndarray:
    return np.asarray(values, dtype=float).reshape(-1)


def _distance_to_source_box(alpha_deg: float, twist_deg: float) -> float:
    sa_lo, sa_hi = contract.SOURCE_ALPHA_RANGE
    st_lo, st_hi = contract.SOURCE_TWIST_RANGE
    fa_lo, fa_hi = contract.FULL_ALPHA_RANGE
    ft_lo, ft_hi = contract.FULL_TWIST_RANGE
    a = float(alpha_deg)
    t = float(twist_deg)
    outside_alpha = max(0.0, sa_lo - a, a - sa_hi) / max(1e-9, fa_hi - fa_lo)
    outside_twist = max(0.0, st_lo - t, t - st_hi) / max(1e-9, ft_hi - ft_lo)
    return float(outside_alpha + outside_twist)


class _JtAsMaml:
    """Adapter so a second JT net can reuse the leave-one-out calibration path.

    The calibration module only needs the frozen initialisation, a refit from a
    given start, and a query call, which a JT expert already provides under JT
    naming.  Wrapping it keeps one calibration implementation instead of two.
    """

    kind = "JT_SECOND"

    def __init__(self, expert: Any):
        self._expert = expert

    def frozen_initial_parameters(self) -> Any:
        return self._expert.frozen_initial_tensors()

    def adapt(self, features: np.ndarray, targets: np.ndarray, *, initial: Any = None) -> Any:
        return self._expert.adapt(features, targets, initial=initial)

    def predict(self, features: np.ndarray, *, parameters: Any = None) -> np.ndarray:
        return self._expert.predict_with(features, parameters)


@dataclass(frozen=True)
class DualExpertModel:
    """The minimal surface support_calibration.calibrate needs."""

    jt: Any
    maml: Any
    normalizer: Any


class ArmPredictorBase:
    """Shared plumbing: adapt both experts on the support set, then predict."""

    kind = "BASE"

    def __init__(self, bundle: Any):
        self.bundle = bundle
        self._jt_tensors: Any = None
        self._maml_parameters: Any = None
        self._support: List[np.ndarray] = []
        self._labels: np.ndarray = np.zeros(0)
        self._task: Any = None
        self.diagnostics: Dict[str, Any] = {}

    def _adapt_on_support(
        self,
        task: Any,
        support_designs: Sequence[Sequence[float]],
        support_labels: Sequence[float],
    ) -> None:
        model = self.bundle.model
        if len(support_designs) != len(support_labels):
            raise ArmsError("support designs and labels must have the same length")
        x = stack_feature_rows(task, support_designs)
        z = model.normalizer.transform(flat(support_labels)).reshape(-1, 1)
        self._jt_tensors = model.jt.adapt(x, z)
        self._maml_parameters = model.maml.adapt(x, z)
        self._support = [np.asarray(row, dtype=float).reshape(-1) for row in support_designs]
        self._labels = flat(support_labels)
        self._task = task
        self.diagnostics = {"support_size": int(len(self._support))}

    def _expert_pair(self, task: Any, rows: Sequence[Sequence[float]]) -> Tuple[np.ndarray, np.ndarray]:
        if self._jt_tensors is None or self._maml_parameters is None:
            raise ArmsError("arm predictor was asked to predict before conditioning")
        model = self.bundle.model
        x = stack_feature_rows(task, rows)
        jt = model.normalizer.inverse(model.jt.predict_with(x, self._jt_tensors))
        maml = model.normalizer.inverse(
            model.maml.predict(x, parameters=self._maml_parameters)
        )
        return flat(jt), flat(maml)

    def _calibrate(self, task: Any, *, w0: float) -> Dict[str, Any]:
        from research.concorde_metaopt.cmte1 import support_calibration as calib_mod

        if self._support is None or not len(self._support):
            raise ArmsError("arm predictor was asked to calibrate before conditioning")
        designs = designs_from_features(self._support)
        return calib_mod.calibrate(
            self.bundle.model, task, designs, self._labels, w0=float(w0)
        )

    def condition(
        self,
        task: Any,
        support_designs: Sequence[Sequence[float]],
        support_labels: Sequence[float],
    ) -> None:  # pragma: no cover - subclasses narrow this
        self._adapt_on_support(task, support_designs, support_labels)

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        raise ArmsError("arm predictor has no predict implementation")

    def info(self) -> Dict[str, Any]:
        payload = {"kind": self.kind, "schema": SCHEMA, "arms_version": ARMS_VERSION}
        payload.update(self.diagnostics)
        return payload


class JTPredictor(ArmPredictorBase):
    kind = contract.ARM_COND_JT

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        jt, _maml = self._expert_pair(task, designs)
        return jt


class MAMLPredictor(ArmPredictorBase):
    kind = contract.ARM_COND_MAML

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        _jt, maml = self._expert_pair(task, designs)
        return maml


class EqualAveragePredictor(ArmPredictorBase):
    kind = contract.ARM_EQUAL_JT_MAML

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        jt, maml = self._expert_pair(task, designs)
        return 0.5 * (jt + maml)


class _GatedBase(ArmPredictorBase):
    """Two experts, gate prior, leave-one-out shrinkage, then a convex fusion."""

    def _weight_from_calibration(self, calibration: Mapping[str, Any], w0: float) -> float:
        from research.concorde_metaopt.cmte1 import support_calibration as calib_mod

        reason = str(calibration.get("fallback_reason") or "")
        prior = float(min(1.0, max(0.0, w0)))
        if reason.startswith("PRIOR_ONLY") or reason == "DEGENERATE_EXPERTS_IDENTICAL":
            return prior
        deltas = calibration.get("deltas") or []
        residuals = calibration.get("residuals") or []
        if not deltas or not residuals:
            return prior
        lambda_k = calibration.get("lambda_k")
        if lambda_k is None:
            return prior
        return float(
            calib_mod.closed_form_weight(
                list(map(float, deltas)),
                list(map(float, residuals)),
                prior,
                float(lambda_k),
            )
        )

    def _gated_weight(self, task: Any) -> Tuple[float, Dict[str, Any]]:
        from research.concorde_metaopt.cmte1 import gate as gate_mod

        calibration = self._calibrate(task, w0=0.5)
        deltas = flat(calibration.get("deltas") or [])
        residuals = flat(calibration.get("residuals") or [])
        if deltas.size:
            loo_error_jt = float(np.mean(residuals * residuals)) if residuals.size else 0.0
            loo_error_maml = float(np.mean((residuals - deltas) ** 2))
            disagreement = float(np.mean(np.abs(deltas)))
        else:
            loo_error_jt = 0.0
            loo_error_maml = 0.0
            disagreement = 0.0
        features = gate_mod.gate_features(
            task,
            self._support,
            loo_error_jt=loo_error_jt,
            loo_error_maml=loo_error_maml,
            expert_disagreement=disagreement,
            effective_support_k=int(calibration.get("effective_support_k") or 0),
        )
        prior = self.bundle.gate_prior
        w0 = 0.5 if prior is None else float(prior.prior(features.reshape(1, -1))[0])
        weight = self._weight_from_calibration(calibration, w0)
        record = {
            "w0": float(w0),
            "weight": float(weight),
            "gate_features": [float(value) for value in features],
            "gate_feature_names": list(gate_mod.GATE_FEATURE_NAMES),
            "calibration": {
                "fallback_reason": calibration.get("fallback_reason"),
                "effective_support_k": calibration.get("effective_support_k"),
                "lambda_k": calibration.get("lambda_k"),
                "mean_delta_squared": calibration.get("mean_delta_squared"),
                "failed_points": calibration.get("failed_points"),
            },
            "expert_disagreement": float(disagreement),
            "loo_error_jt": float(loo_error_jt),
            "loo_error_maml": float(loo_error_maml),
        }
        return float(weight), record


class CMTEPredictor(_GatedBase):
    """JT + MAML, gate prior, leave-one-out shrinkage, ranking-trained gate."""

    kind = contract.ARM_CMTE

    def condition(
        self,
        task: Any,
        support_designs: Sequence[Sequence[float]],
        support_labels: Sequence[float],
    ) -> None:
        self._adapt_on_support(task, support_designs, support_labels)
        weight, record = self._gated_weight(task)
        self._weight = float(weight)
        self.diagnostics = {"kind": self.kind, "support_size": len(self._support)}
        self.diagnostics.update(record)

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        jt, maml = self._expert_pair(task, designs)
        weight = float(getattr(self, "_weight", 0.5))
        return weight * maml + (1.0 - weight) * jt


class TwoJTGatedPredictor(_GatedBase):
    """Two same-capacity JT nets, identical gate/shrinkage machinery as CMTE."""

    kind = contract.ARM_TWO_JT_GATED_RANK

    def _adapt_on_support(
        self,
        task: Any,
        support_designs: Sequence[Sequence[float]],
        support_labels: Sequence[float],
    ) -> None:
        ArmPredictorBase._adapt_on_support(self, task, support_designs, support_labels)
        x = stack_feature_rows(task, support_designs)
        z = self.bundle.model.normalizer.transform(flat(support_labels)).reshape(-1, 1)
        self._second_tensors = self.bundle.second_jt.adapt(x, z)
        self.diagnostics = {"support_size": int(len(self._support))}

    def _calibrate(self, task: Any, *, w0: float) -> Dict[str, Any]:
        from research.concorde_metaopt.cmte1 import support_calibration as calib_mod

        shim = DualExpertModel(
            jt=self.bundle.model.jt,
            maml=_JtAsMaml(self.bundle.second_jt),
            normalizer=self.bundle.model.normalizer,
        )
        # Both nets live in the primary fold normaliser's z-space, so one shim
        # carries the second JT through the same leave-one-out calibration path.
        designs = designs_from_features(self._support)
        return calib_mod.calibrate(shim, task, designs, self._labels, w0=float(w0))

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        model = self.bundle.model
        x = stack_feature_rows(task, designs)
        first = flat(model.normalizer.inverse(model.jt.predict_with(x, self._jt_tensors)))
        second = flat(
            model.normalizer.inverse(
                self.bundle.second_jt.predict_with(x, self._second_tensors)
            )
        )
        weight = float(getattr(self, "_weight", 0.5))
        return weight * second + (1.0 - weight) * first


class StackingPredictor(ArmPredictorBase):
    """Gradient-boosted stacker over both experts (the paper-inspired control)."""

    kind = contract.ARM_PAPER_INSPIRED_STACKING

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        stacker = self.bundle.stacker
        if stacker is None:
            raise ArmsError("stacking arm has no fitted stacker")
        jt, maml = self._expert_pair(task, designs)
        features = np.column_stack(
            [
                jt,
                maml,
                np.full(jt.size, float(task.feature[0])),
                np.full(jt.size, float(task.feature[1])),
                np.full(
                    jt.size,
                    _distance_to_source_box(task.alpha_deg, task.fixed_spanwise_twist_deg),
                ),
            ]
        )
        return flat(stacker.predict(features))


PREDICTOR_TYPES = {
    contract.ARM_COND_JT: JTPredictor,
    contract.ARM_COND_MAML: MAMLPredictor,
    contract.ARM_EQUAL_JT_MAML: EqualAveragePredictor,
    contract.ARM_PAPER_INSPIRED_STACKING: StackingPredictor,
    contract.ARM_TWO_JT_GATED_RANK: TwoJTGatedPredictor,
    contract.ARM_CMTE: CMTEPredictor,
}


def build_predictor(arm: str, bundle: Any) -> Optional[ArmPredictorBase]:
    """The arm model for one route-A arm, or None for the non-learning arms."""
    if arm == contract.ARM_SOBOL:
        return None
    cls = PREDICTOR_TYPES.get(str(arm))
    if cls is None:
        raise ArmsError("unknown route-A arm %r" % (arm,))
    return cls(bundle)


def stacking_training_matrix(
    predictions: Sequence[Any], tasks: Mapping[str, Any]
) -> Tuple[np.ndarray, np.ndarray]:
    """(features, targets) for the stacker from out-of-fold predictions."""
    rows: List[List[float]] = []
    targets: List[float] = []
    for row in predictions:
        task = tasks[row.task_id]
        rows.append(
            [
                float(row.jt_prediction),
                float(row.maml_prediction),
                float(task.feature[0]),
                float(task.feature[1]),
                _distance_to_source_box(task.alpha_deg, task.fixed_spanwise_twist_deg),
            ]
        )
        targets.append(float(row.target))
    return np.asarray(rows, dtype=float), np.asarray(targets, dtype=float)


def fit_stacker(
    predictions: Sequence[Any],
    tasks: Mapping[str, Any],
    *,
    kind: str = DEFAULT_STACKER,
    seed: int = 7,
) -> Any:
    """Fit the paper-inspired stacker on source-task out-of-fold predictions."""
    features, targets = stacking_training_matrix(predictions, tasks)
    if features.shape[0] < 8:
        raise ArmsError("stacker needs at least eight out-of-fold rows")
    kind = str(kind).upper()
    if kind == "GB":
        from sklearn.ensemble import GradientBoostingRegressor

        model = GradientBoostingRegressor(
            n_estimators=120,
            max_depth=2,
            learning_rate=0.05,
            random_state=int(seed),
        )
    elif kind == "RF":
        from sklearn.ensemble import RandomForestRegressor

        model = RandomForestRegressor(
            n_estimators=200,
            max_depth=4,
            random_state=int(seed),
        )
    else:
        raise ArmsError("unknown stacker %r (expected GB or RF)" % (kind,))
    model.fit(features, targets)
    return model


def stacking_validation_error(
    predictions: Sequence[Any], tasks: Mapping[str, Any], *, kind: str = DEFAULT_STACKER, seed: int = 7
) -> Dict[str, Any]:
    """Leave-one-task-out error of the stacker, used to pick GB versus RF."""
    task_ids = sorted({row.task_id for row in predictions})
    if len(task_ids) < 3:
        return {"kind": kind, "tasks": len(task_ids), "mae": None, "skipped": "too few tasks"}
    errors: List[float] = []
    for held in task_ids:
        train = [row for row in predictions if row.task_id != held]
        test = [row for row in predictions if row.task_id == held]
        try:
            model = fit_stacker(train, tasks, kind=kind, seed=seed)
        except ArmsError:
            continue
        features, targets = stacking_training_matrix(test, tasks)
        errors.append(float(np.mean(np.abs(flat(model.predict(features)) - targets))))
    return {
        "kind": kind,
        "tasks": len(task_ids),
        "folds_scored": len(errors),
        "mae": float(np.mean(errors)) if errors else None,
    }