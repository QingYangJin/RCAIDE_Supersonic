"""CMTE1 gate: low-capacity prior w0 = sigmoid(g_psi(z_task)) + rank-aware outer loss.

The gate is the only place where the two experts are combined, so it is also the
place where a leak would be most valuable and least visible.  Two rules are
therefore hard-coded:

* **Feature whitelist.**  Gate features may only contain information available
  at deployment time: the task condition, the distance from the source
  condition box, the support design coverage, the leave-one-out error, the
  expert disagreement and the effective support count.  There is no argument
  that accepts a query or test label.
* **Frozen resolution.**  Pairs whose true CL difference is below the frozen
  numerical resolution are excluded from the ranking term instead of being
  treated as a hard ordering; ties in that band are not evidence.

Loss (contract §2.2):

    L = mean_i (pred_i - y_i)^2
        + rank_weight * mean_pairs log(1 + exp(-sign(y_i - y_j) * (pred_i - pred_j) / T))

The prior is deliberately low capacity (a single hidden layer) and is *not*
forced to be monotone in the offset distance: the contract explicitly forbids
hard-coding "further away => trust MAML more", and forbids forcing MAML to keep
a positive weight.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract, tasks as task_mod

SCHEMA = "cmte1.gate.v1"
GATE_VERSION = "1.0.0"
CL_RESOLUTION = 1e-4          # frozen numeric resolution for the ranking term
RANK_TEMPERATURE = 0.05
RANK_WEIGHT = 0.25
L2_PENALTY = 1e-4


class GateError(RuntimeError):
    """Raised on an illegal gate feature request or a degenerate gate fit."""


GATE_FEATURE_NAMES: Tuple[str, ...] = (
    "alpha_normalised",
    "twist_normalised",
    "distance_to_source_box",
    "support_coverage_mean",
    "support_coverage_max",
    "loo_error_jt",
    "loo_error_maml",
    "expert_disagreement",
    "effective_support_k",
)


def gate_features(
    task: "task_mod.CMTETask",
    support_design_features: Sequence[Sequence[float]],
    *,
    loo_error_jt: float,
    loo_error_maml: float,
    expert_disagreement: float,
    effective_support_k: int,
) -> np.ndarray:
    """Build the whitelisted gate feature vector for one task instance."""
    feature = np.asarray(task.feature, dtype=float).reshape(-1)
    if feature.size != 2:
        raise GateError("task feature must be 2D")
    support = np.asarray([list(row) for row in support_design_features], dtype=float)
    if support.ndim != 2 or support.shape[1] != task_mod.DESIGN_DIM:
        raise GateError("support design features must be (n, %d)" % (task_mod.DESIGN_DIM,))
    if isinstance(effective_support_k, bool) or int(effective_support_k) != float(effective_support_k):
        raise GateError("effective_support_k must be an integer, got %r" % (effective_support_k,))
    if int(effective_support_k) < 0:
        raise GateError("effective_support_k must be non-negative, got %d" % (int(effective_support_k),))
    if support.size:
        coverage_mean = float(np.mean(np.clip(support, 0.0, 1.0)))
        coverage_max = float(np.max(np.clip(support, 0.0, 1.0)))
    else:
        coverage_mean = 0.0
        coverage_max = 0.0
    distance = _distance_to_source_box(task.alpha_deg, task.fixed_spanwise_twist_deg)
    values = np.asarray(
        [
            feature[0],
            feature[1],
            float(distance),
            coverage_mean,
            coverage_max,
            float(loo_error_jt),
            float(loo_error_maml),
            float(expert_disagreement),
            float(effective_support_k) / float(contract.SUPPORT_K_MAIN * 4.0),
        ],
        dtype=float,
    )
    if values.size != len(GATE_FEATURE_NAMES):
        raise GateError("gate feature width drifted from the frozen name list")
    if not np.all(np.isfinite(values)):
        raise GateError("gate features contain non-finite values")
    return values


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


@dataclass(frozen=True)
class GateConfig:
    """Frozen gate hyper-parameters (source/val selected, never test)."""

    hidden_dim: int = 8
    steps: int = 800
    lr: float = 5e-3
    weight_decay: float = L2_PENALTY
    rank_weight: float = RANK_WEIGHT
    rank_temperature: float = RANK_TEMPERATURE
    resolution: float = CL_RESOLUTION
    seed: int = 7

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema": SCHEMA,
            "gate_version": GATE_VERSION,
            "hidden_dim": self.hidden_dim,
            "steps": self.steps,
            "lr": self.lr,
            "weight_decay": self.weight_decay,
            "rank_weight": self.rank_weight,
            "rank_temperature": self.rank_temperature,
            "resolution": self.resolution,
            "seed": self.seed,
            "feature_names": list(GATE_FEATURE_NAMES),
        }


class GatePrior:
    """sigmoid(g_psi(z_task)) with a single tanh hidden layer (numpy, float64)."""

    def __init__(self, config: GateConfig):
        self.config = config
        self.weights: Optional[Dict[str, np.ndarray]] = None
        self.history: List[float] = []

    @property
    def fitted(self) -> bool:
        return self.weights is not None

    def _init(self, input_dim: int) -> Dict[str, np.ndarray]:
        rng = np.random.default_rng(self.config.seed)
        limit = math.sqrt(6.0 / (input_dim + self.config.hidden_dim))
        return {
            "w1": rng.uniform(-limit, limit, size=(input_dim, self.config.hidden_dim)),
            "b1": np.zeros(self.config.hidden_dim, dtype=float),
            "w2": rng.uniform(-limit, limit, size=(self.config.hidden_dim, 1)),
            "b2": np.zeros(1, dtype=float),
        }

    def _forward(self, weights: Mapping[str, np.ndarray], features: np.ndarray) -> np.ndarray:
        hidden = np.tanh(features @ weights["w1"] + weights["b1"])
        logits = hidden @ weights["w2"] + weights["b2"]
        return logits.reshape(-1)

    def prior(self, features: np.ndarray) -> np.ndarray:
        if self.weights is None:
            raise GateError("GatePrior.prior before fit()")
        logits = self._forward(self.weights, np.asarray(features, dtype=float))
        return 1.0 / (1.0 + np.exp(-logits))

    def fit(
        self,
        features: np.ndarray,
        predictions_jt: np.ndarray,
        predictions_maml: np.ndarray,
        targets: np.ndarray,
        *,
        groups: Optional[Sequence[str]] = None,
    ) -> "GatePrior":
        """Train the prior so that w0-weighted fusion fits the source query labels.

        Gradients are analytic (the network is 9 -> 8 -> 1, so a numeric library
        would be more code than the maths).  The ranking term is computed on the
        *fused* prediction, therefore the gate cannot simply fit one expert.
        """
        x = np.asarray(features, dtype=float)
        jt = np.asarray(predictions_jt, dtype=float).reshape(-1)
        maml = np.asarray(predictions_maml, dtype=float).reshape(-1)
        y = np.asarray(targets, dtype=float).reshape(-1)
        if not (x.shape[0] == jt.size == maml.size == y.size):
            raise GateError("gate fit inputs must share a row count")
        if x.shape[0] < 2:
            raise GateError("gate fit needs at least two rows")
        pair_i, pair_j, pair_sign = _ranking_pairs(y, groups, self.config.resolution)
        weights = self._init(x.shape[1])
        history: List[float] = []
        lr = float(self.config.lr)
        for step in range(int(self.config.steps)):
            logits = self._forward(weights, x)
            w = 1.0 / (1.0 + np.exp(-logits))
            fused = w * maml + (1.0 - w) * jt
            residual = fused - y
            regression = float(np.mean(residual * residual))
            rank_loss = 0.0
            rank_grad_w = np.zeros_like(w)
            if pair_i.size:
                delta = fused[pair_i] - fused[pair_j]
                margin = pair_sign * delta / float(self.config.rank_temperature)
                # log(1 + exp(-margin)), computed stably
                rank_loss = float(np.mean(np.log1p(np.exp(-np.clip(margin, -60.0, 60.0)))))
            total = regression + self.config.rank_weight * rank_loss + self.config.weight_decay * _l2(weights)
            history.append(float(total))
            # dL/dw
            grad_w = 2.0 * residual * (maml - jt) / float(y.size)
            if pair_i.size:
                sig = 1.0 / (1.0 + np.exp(np.clip(margin, -60.0, 60.0)))
                d_margin = -sig * pair_sign / float(self.config.rank_temperature)
                contrib = np.zeros_like(w)
                np.add.at(contrib, pair_i, d_margin)
                np.add.at(contrib, pair_j, -d_margin)
                # d f / d w is the expert gap, so the pair contribution must be
                # carried through (MAML - JT) before it can act on the logits.
                grad_w = grad_w + self.config.rank_weight * contrib * (maml - jt) / float(pair_i.size)
            # backprop through sigmoid
            grad_logit = grad_w * w * (1.0 - w)
            hidden = np.tanh(x @ weights["w1"] + weights["b1"])
            grad_w2 = hidden.T @ grad_logit.reshape(-1, 1) + 2.0 * self.config.weight_decay * weights["w2"]
            grad_b2 = np.asarray([float(np.sum(grad_logit))])
            grad_hidden = grad_logit.reshape(-1, 1) @ weights["w2"].T
            grad_pre = grad_hidden * (1.0 - hidden * hidden)
            grad_w1 = x.T @ grad_pre + 2.0 * self.config.weight_decay * weights["w1"]
            grad_b1 = grad_pre.sum(axis=0)
            weights = {
                "w1": weights["w1"] - lr * grad_w1,
                "b1": weights["b1"] - lr * grad_b1,
                "w2": weights["w2"] - lr * grad_w2,
                "b2": weights["b2"] - lr * grad_b2,
            }
            if not math.isfinite(history[-1]):
                raise GateError("gate loss became non-finite at step %d" % (step,))
        self.weights = weights
        self.history = history
        return self

    def save(self) -> Dict[str, Any]:
        return {
            "config": self.config.to_dict(),
            "weights": None
            if self.weights is None
            else {key: value.tolist() for key, value in self.weights.items()},
            "final_loss": self.history[-1] if self.history else None,
        }


def _l2(weights: Mapping[str, np.ndarray]) -> float:
    return float(sum(np.sum(np.square(array)) for array in weights.values()))


def _ranking_pairs(
    targets: np.ndarray,
    groups: Optional[Sequence[str]],
    resolution: float,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Same-group pairs whose true difference exceeds the frozen resolution."""
    n = targets.size
    if groups is None:
        buckets = {0: np.arange(n)}
    else:
        if len(groups) != n:
            raise GateError("groups length must match rows")
        buckets = {}
        for index, key in enumerate(groups):
            buckets.setdefault(str(key), []).append(index)
    left: List[int] = []
    right: List[int] = []
    sign: List[float] = []
    for indices in buckets.values():
        members = list(indices)
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                i = members[a]
                j = members[b]
                difference = float(targets[i]) - float(targets[j])
                if abs(difference) < float(resolution):
                    continue
                left.append(i)
                right.append(j)
                sign.append(1.0 if difference > 0 else -1.0)
    return np.asarray(left, dtype=int), np.asarray(right, dtype=int), np.asarray(sign, dtype=float)


def gate_fingerprint(config: GateConfig, prior: Optional[GatePrior] = None) -> str:
    digest = hashlib.sha256()
    digest.update(str(sorted(config.to_dict().items())).encode("utf-8"))
    if prior is not None and prior.weights is not None:
        for key in sorted(prior.weights):
            digest.update(np.asarray(prior.weights[key], dtype=float).tobytes())
    return digest.hexdigest()[:16]
