"""Four-arm predictors for CMTE#2 route A.

The route-A matrix of this round has exactly four arms: the non-learning
Sobol reference plus the three learning arms of the scientific question --
conditional JT, conditional Full MAML, and the scale-consistent CMTE-v2
fusion.  CMTE#1 additionally carried an equal-weight arm, a stacking arm and
a two-JT arm; issue #18 forbids those extra ensembles in this round, so this
module deliberately exposes only the three learning predictors.

The CMTE-v2 weight comes from research/concorde_metaopt/cmte2/fusion.py, i.e.
the leave-one-out refits are expressed in units of the fold training-target
scale s_train, and a leave-one-out risk gate is allowed to reject the fusion
outright.  The gate prior w0 is produced by the CMTE#1 gate network refit on
the source-task out-of-fold predictions of this round, so the prior is a
deployable function of task condition and support diagnostics only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import arms as arms1
from research.concorde_metaopt.cmte1 import contract as contract1
from research.concorde_metaopt.cmte1 import gate as gate_mod
from research.concorde_metaopt.cmte1 import tasks as task_mod

from . import contract, fusion

SCHEMA = "cmte2.arms_v2.v1"
ARMS_V2_VERSION = "1.0.0"


class ArmsV2Error(RuntimeError):
    """Raised when an arm is asked for a prediction it cannot make."""


def designs_from_features(rows: Sequence[Sequence[float]]) -> List[Dict[str, float]]:
    """Unit-box design rows to the physical four-variable dicts."""
    return [task_mod.design_from_feature(row) for row in rows]


def stack_feature_rows(task: Any, rows: Sequence[Sequence[float]]) -> np.ndarray:
    """Unit-box design rows plus the task condition, in the experts 6-D layout."""
    return task_mod.stack_features(designs_from_features(rows), task)


def flat(values: Any) -> np.ndarray:
    return np.asarray(values, dtype=float).reshape(-1)


@dataclass(frozen=True)
class ArmsBundleV2:
    """Everything a route-A predictor needs and nothing it does not.

    ``model`` is a fold-model shaped object (``jt``, ``maml``, ``normalizer``).
    ``scale`` is the fold training-target scale that makes the leave-one-out
    residuals dimensionless; it must be the same scale the experts were
    trained under, otherwise the fusion rule silently changes meaning.
    """

    model: Any
    gate_prior: Any
    scale: float
    lambda_base: float
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        scale = float(self.scale)
        if not np.isfinite(scale) or scale <= 0.0:
            raise ArmsV2Error("bundle scale must be a positive finite number")
        lambda_base = float(self.lambda_base)
        if not np.isfinite(lambda_base) or lambda_base < 0.0:
            raise ArmsV2Error("bundle lambda_base must be a non-negative number")
        if self.metadata is None:
            object.__setattr__(self, "metadata", {})

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": SCHEMA,
            "arms_v2_version": ARMS_V2_VERSION,
            "scale": float(self.scale),
            "lambda_base": float(self.lambda_base),
            "normalizer": self.model.normalizer.to_dict(),
            "jt": self.model.jt.save(),
            "maml": self.model.maml.save(),
            "gate_prior": (self.gate_prior.save() if self.gate_prior is not None else None),
            "metadata": dict(self.metadata),
        }


class ArmPredictorBaseV2:
    """Shared plumbing: adapt both experts on the support set, then predict."""

    kind = "BASE"

    def __init__(self, bundle: ArmsBundleV2):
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
            raise ArmsV2Error("support designs and labels must have the same length")
        if not len(support_designs):
            raise ArmsV2Error("the arm needs at least one paid support point")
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
            raise ArmsV2Error("arm predictor was asked to predict before conditioning")
        model = self.bundle.model
        x = stack_feature_rows(task, rows)
        jt = model.normalizer.inverse(model.jt.predict_with(x, self._jt_tensors))
        maml = model.normalizer.inverse(model.maml.predict(x, parameters=self._maml_parameters))
        return flat(jt), flat(maml)

    def condition(
        self,
        task: Any,
        support_designs: Sequence[Sequence[float]],
        support_labels: Sequence[float],
    ) -> None:
        self._adapt_on_support(task, support_designs, support_labels)

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        raise ArmsV2Error("arm predictor has no predict implementation")

    def info(self) -> Dict[str, Any]:
        payload = {"kind": self.kind, "schema": SCHEMA, "arms_v2_version": ARMS_V2_VERSION}
        payload.update(self.diagnostics)
        return payload


class JTPredictorV2(ArmPredictorBaseV2):
    kind = contract.ARM_COND_JT

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        jt, _maml = self._expert_pair(task, designs)
        return jt


class MAMLPredictorV2(ArmPredictorBaseV2):
    kind = contract.ARM_COND_MAML

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        _jt, maml = self._expert_pair(task, designs)
        return maml


class CMTEV2Predictor(ArmPredictorBaseV2):
    """Conditional weight from the scale-consistent rule with a LOO risk gate.

    Two passes share the same leave-one-out refits: the first reads the raw
    residuals to build the gate features that produce w0, the second reads the
    scaled residuals to solve for the weight at the frozen lambda.
    """

    kind = contract.ARM_CMTE

    def __init__(self, bundle: ArmsBundleV2):
        super().__init__(bundle)
        self.weight: Optional[float] = None
        self.w0: Optional[float] = None
        self.calibration: Dict[str, Any] = {}

    def _gate_weight(self, task: Any, points: Dict[str, Any]) -> float:
        prior = self.bundle.gate_prior
        if prior is None:
            return 0.5
        residuals = flat(points["residuals_raw"])
        deltas = flat(points["deltas_raw"])
        if residuals.size == 0:
            return 0.5
        loo_error_jt = float(np.mean(residuals * residuals))
        loo_error_maml = float(np.mean((residuals - deltas) ** 2))
        disagreement = float(np.mean(np.abs(deltas)))
        effective_k = int(points.get("effective_support_k") or 0)
        features = gate_mod.gate_features(
            task,
            [np.asarray(row, dtype=float) for row in self._support],
            loo_error_jt=loo_error_jt,
            loo_error_maml=loo_error_maml,
            expert_disagreement=disagreement,
            effective_support_k=effective_k,
        )
        value = float(prior.prior(features.reshape(1, -1))[0])
        self.diagnostics.update(
            {
                "loo_error_jt": loo_error_jt,
                "loo_error_maml": loo_error_maml,
                "expert_disagreement": disagreement,
                "effective_support_k": effective_k,
                "gate_features": [float(v) for v in features],
                "gate_feature_names": list(gate_mod.GATE_FEATURE_NAMES),
            }
        )
        return value

    def condition(
        self,
        task: Any,
        support_designs: Sequence[Sequence[float]],
        support_labels: Sequence[float],
    ) -> None:
        self._adapt_on_support(task, support_designs, support_labels)
        designs = designs_from_features(self._support)
        points = fusion.calibration_points(
            self.bundle.model, task, designs, self._labels, scale=float(self.bundle.scale)
        )
        w0 = self._gate_weight(task, points)
        record = fusion.weight_for_lambda(
            points, w0=w0, lambda_base=float(self.bundle.lambda_base)
        )
        self.w0 = float(w0)
        self.weight = fusion.predicted_weight(record)
        self.calibration = dict(record)
        self.calibration["w0"] = float(w0)
        self.calibration["mean_d_squared_scaled"] = float(points["mean_d_squared_scaled"])
        self.calibration["mean_d_squared_raw"] = float(points["mean_d_squared_raw"])
        self.diagnostics.update(
            {
                "weight": float(self.weight),
                "w0": float(w0),
                "accepted": bool(record.get("accepted")),
                "rejection_reason": record.get("rejection_reason"),
                "fallback_to": record.get("fallback_to"),
                "lambda_base": float(self.bundle.lambda_base),
            }
        )

    def predict(self, task: Any, designs: Sequence[Sequence[float]]) -> np.ndarray:
        if self.weight is None:
            raise ArmsV2Error("CMTE arm was asked to predict before conditioning")
        jt, maml = self._expert_pair(task, designs)
        return fusion.fuse(jt, maml, float(self.weight))


PREDICTOR_TYPES = {
    contract.ARM_COND_JT: JTPredictorV2,
    contract.ARM_COND_MAML: MAMLPredictorV2,
    contract.ARM_CMTE: CMTEV2Predictor,
}


def build_predictor(arm: str, bundle: Optional[ArmsBundleV2]):
    """Return the predictor for a learning arm, or None for the Sobol arm."""
    if arm == contract.ARM_SOBOL:
        return None
    if arm not in PREDICTOR_TYPES:
        raise ArmsV2Error("unknown route-A arm %r for this campaign" % (arm,))
    if bundle is None:
        raise ArmsV2Error("learning arm %r needs a bundle" % (arm,))
    return PREDICTOR_TYPES[arm](bundle)


def validate_arms(arms: Sequence[str] = contract.ROUTE_A_ARMS) -> List[str]:
    """Refuse any arm set that drifts from the four arms issue #18 allows."""
    listed = list(arms)
    expected = list(contract.ROUTE_A_ARMS)
    if listed != expected:
        raise ArmsV2Error(
            "route-A arms must be exactly %r, got %r" % (expected, listed)
        )
    return listed

