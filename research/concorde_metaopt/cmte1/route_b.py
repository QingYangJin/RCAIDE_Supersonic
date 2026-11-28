"""CMTE1 route B: sequential acquisition policy, six pre-registered groups.

Contract (issue #17, section 4):

* the policy decides the next design from its OWN history, the task conditions
  and the remaining budget - it never sees an unevaluated truth;
* the prefix half of a trajectory feeds adaptation and the suffix half is the
  held-out return, so no suffix label can leak into a prefix decision;
* the reward is r_t = (B - t + 1) * (best_t - best_{t-1}) / source_scale
  - kappa * I_invalid, i.e. a budget-weighted improvement minus a failure fine;
* a shared random support set is NOT an on-policy trajectory, so it is never
  used for a policy gradient: every gradient step here comes from a decision
  this policy actually took on this task.

The episode truth comes from an offline source-task design bank, which is a pure
lookup and therefore costs no new aerodynamic evaluations. The final evaluation
still runs the real solver in the loop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract, tasks as task_mod

SCHEMA = "cmte1.route_b.v1"
ROUTE_B_VERSION = "1.0.0"

FEATURE_DIM = 11
FEATURE_NAMES = (
    "design_0",
    "design_1",
    "design_2",
    "design_3",
    "alpha_normalised",
    "twist_normalised",
    "best_so_far_scaled",
    "mean_scaled",
    "last_scaled",
    "budget_fraction_remaining",
    "min_distance_to_history",
)
INVALID_PENALTY = 0.05
PREFIX_FRACTION = 0.5
CANDIDATE_LATTICE = 256
LEARNING_RATE = 0.05
BASELINE_SCALE_FLOOR = 1e-6


class RouteBError(RuntimeError):
    """Raised when a rollout would break prefix/suffix isolation or the budget."""


def candidate_lattice(task: "task_mod.CMTETask", seed: int = 20261129) -> np.ndarray:
    """The fixed offline candidate lattice (a lookup, never a paid evaluation)."""
    designs = task_mod.sample_designs(CANDIDATE_LATTICE, seed=seed, method="sobol")
    return np.asarray([task_mod.design_feature(design) for design in designs], dtype=float)


def policy_features(
    candidate: np.ndarray,
    task: "task_mod.CMTETask",
    history: Sequence[Mapping[str, Any]],
    remaining_budget: int,
    total_budget: int,
    source_scale: float,
) -> np.ndarray:
    """Features the policy may see: own history plus the task conditions."""
    history = list(history)
    scale = max(float(source_scale), BASELINE_SCALE_FLOOR)
    values = [float(row["cl"]) / scale for row in history if row.get("cl") is not None]
    best = max(values) if values else 0.0
    mean = float(np.mean(values)) if values else 0.0
    last = values[-1] if values else 0.0
    if history:
        previous = np.asarray([np.asarray(row["design_unit"]) for row in history], dtype=float)
        distance = float(np.min(np.linalg.norm(previous - candidate, axis=1)))
    else:
        distance = 1.0
    alpha_norm, twist_norm = task.feature
    return np.asarray(
        [
            *[float(value) for value in candidate],
            float(alpha_norm),
            float(twist_norm),
            float(best),
            float(mean),
            float(last),
            float(remaining_budget) / float(max(1, total_budget)),
            float(distance),
        ],
        dtype=float,
    )


@dataclass
class AcquisitionPolicy:
    """Low-capacity linear scorer with an explicit policy-gradient update.

    A linear scorer keeps the policy readable and the ablations honest: the
    differences between groups come from the objective and the adaptation
    switch, not from an accidental capacity gap.
    """

    weights: np.ndarray = field(default_factory=lambda: np.zeros(FEATURE_DIM, dtype=float))
    bias: float = 0.0
    gradient_steps: int = 0
    history: List[float] = field(default_factory=list)

    def score(self, features: np.ndarray) -> np.ndarray:
        values = np.asarray(features, dtype=float)
        if values.ndim == 1:
            values = values[None, :]
        return values @ self.weights + float(self.bias)

    def select(self, features: np.ndarray) -> int:
        return int(np.argmax(self.score(features)))

    def update(
        self,
        features: np.ndarray,
        chosen: int,
        advantage: float,
        *,
        learning_rate: float = LEARNING_RATE,
    ) -> None:
        """REINFORCE on the full candidate row (softmax over candidates)."""
        rows = np.asarray(features, dtype=float)
        if rows.ndim == 1:
            rows = rows[None, :]
        scores = rows @ self.weights + float(self.bias)
        scores = scores - float(np.max(scores))
        probabilities = np.exp(scores)
        total = float(np.sum(probabilities))
        if not np.isfinite(total) or total <= 0.0:
            raise RouteBError("policy softmax is degenerate")
        probabilities /= total
        gradient = -probabilities
        gradient[int(chosen)] += 1.0
        self.weights = self.weights + float(learning_rate) * float(advantage) * (rows.T @ gradient)
        self.bias = float(self.bias) + float(learning_rate) * float(advantage) * float(np.sum(gradient))
        self.gradient_steps += 1
        self.history.append(float(advantage))

    def snapshot(self) -> Dict[str, Any]:
        return {
            "weights": [float(value) for value in self.weights],
            "bias": float(self.bias),
            "gradient_steps": int(self.gradient_steps),
        }


@dataclass(frozen=True)
class GroupConfig:
    """One pre-registered route-B group.

    meta_objective: use the budget-weighted reward as the learning signal.
    adaptation_in_training: the meta-training episodes run test-time adaptation.
    target_adaptation: inference-time adaptation on the current task prefix.
    supervised_training: fit the scorer by regression instead of policy gradient.
    """

    name: str
    meta_objective: bool
    adaptation_in_training: bool
    target_adaptation: bool
    supervised_training: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "meta_objective": bool(self.meta_objective),
            "adaptation_in_training": bool(self.adaptation_in_training),
            "target_adaptation": bool(self.target_adaptation),
            "supervised_training": bool(self.supervised_training),
        }


def _group(name, meta, adapt_train, adapt_eval, supervised=False):
    return GroupConfig(name, meta, adapt_train, adapt_eval, supervised)


GROUP_CONFIGS: Dict[str, GroupConfig] = {
    contract.ROUTE_B_GROUPS[0]: _group(contract.ROUTE_B_GROUPS[0], False, False, False),
    contract.ROUTE_B_GROUPS[1]: _group(contract.ROUTE_B_GROUPS[1], True, False, False),
    contract.ROUTE_B_GROUPS[2]: _group(contract.ROUTE_B_GROUPS[2], False, True, True),
    contract.ROUTE_B_GROUPS[3]: _group(contract.ROUTE_B_GROUPS[3], True, True, True),
    contract.ROUTE_B_GROUPS[4]: _group(contract.ROUTE_B_GROUPS[4], True, True, False),
    contract.ROUTE_B_GROUPS[5]: _group(contract.ROUTE_B_GROUPS[5], True, True, True, True),
}


def route_b_reward(
    previous_best: Optional[float],
    current_best: Optional[float],
    step: int,
    budget: int,
    source_scale: float,
    valid: bool,
    *,
    invalid_penalty: float = INVALID_PENALTY,
) -> float:
    """r_t = (B - t + 1) * (best_t - best_{t-1}) / source_scale - kappa * I_invalid."""
    scale = max(float(source_scale), BASELINE_SCALE_FLOOR)
    previous = previous_best if previous_best is not None else 0.0
    current = current_best if current_best is not None else previous
    gain = (float(current) - float(previous)) / scale
    reward = float(int(budget) - int(step) + 1) * gain
    if not valid:
        reward -= float(invalid_penalty)
    return float(reward)


def immediate_reward(
    previous_best: Optional[float],
    current_best: Optional[float],
    source_scale: float,
    valid: bool,
    *,
    invalid_penalty: float = INVALID_PENALTY,
) -> float:
    """The same improvement signal without the budget weight (supervised view)."""
    scale = max(float(source_scale), BASELINE_SCALE_FLOOR)
    previous = previous_best if previous_best is not None else 0.0
    current = current_best if current_best is not None else previous
    reward = (float(current) - float(previous)) / scale
    if not valid:
        reward -= float(invalid_penalty)
    return float(reward)


@dataclass
class RolloutResult:
    task_id: str
    group: str
    budget: int
    history: List[Dict[str, Any]] = field(default_factory=list)
    prefix_steps: int = 0
    prefix_return: float = 0.0
    suffix_return: float = 0.0
    adapted_steps: int = 0

    def best_cl(self, upto: Optional[int] = None) -> Optional[float]:
        window = self.history if upto is None else self.history[: int(upto)]
        values = [row["cl"] for row in window if row["cl"] is not None]
        return float(max(values)) if values else None

    def anytime(self) -> Dict[str, Optional[float]]:
        return {
            str(point): self.best_cl(point)
            for point in contract.ROUTE_A_CHECKPOINTS
            if point <= self.budget
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "group": self.group,
            "budget": self.budget,
            "prefix_steps": self.prefix_steps,
            "prefix_return": self.prefix_return,
            "suffix_return": self.suffix_return,
            "adapted_steps": self.adapted_steps,
            "anytime_best_cl": self.anytime(),
            "best_cl": self.best_cl(),
            "history": self.history,
        }


def run_rollout(
    group: str,
    task: "task_mod.CMTETask",
    lookup: Callable[[Mapping[str, float]], Mapping[str, Any]],
    *,
    policy: AcquisitionPolicy,
    budget: int = contract.ROUTE_B_BUDGET,
    source_scale: float = 1.0,
    lattice_seed: int = 20261129,
    prefix_fraction: float = PREFIX_FRACTION,
    allow_adaptation: Optional[bool] = None,
    lattice: Optional[np.ndarray] = None,
    bonus: Optional[np.ndarray] = None,
    bonus_fn: Optional[
        Callable[[int, Sequence[Mapping[str, Any]]], Optional[np.ndarray]]
    ] = None,
) -> RolloutResult:
    """One route-B episode: prefix adapts the policy, suffix measures return.

    lookup maps a physical design dict to a cached bank record; it must not
    trigger a fresh solver call, and the policy only ever sees decisions and
    labels produced before the current step.
    """
    if group not in GROUP_CONFIGS:
        raise RouteBError("unknown route-B group %r" % (group,))
    config = GROUP_CONFIGS[group]
    adapt = config.target_adaptation if allow_adaptation is None else bool(allow_adaptation)
    if int(budget) < 4:
        raise RouteBError("route-B budget %d is too small for a prefix/suffix split" % (budget,))

    lattice = candidate_lattice(task, lattice_seed) if lattice is None else np.asarray(lattice, dtype=float)
    if lattice.ndim != 2 or lattice.shape[1] != 4:
        raise RouteBError("candidate lattice must be (n, 4), got %r" % (lattice.shape,))
    if bonus is not None:
        bonus = np.asarray(bonus, dtype=float).reshape(-1)
        if bonus.size != lattice.shape[0]:
            raise RouteBError("bonus must have one entry per lattice candidate")
    if bonus_fn is not None and bonus is not None:
        raise RouteBError("pass either a fixed bonus or a bonus_fn, not both")
    prefix_steps = max(1, int(round(float(budget) * float(prefix_fraction))))
    if prefix_steps >= int(budget):
        raise RouteBError("prefix of %d steps leaves no suffix to measure" % (prefix_steps,))

    result = RolloutResult(
        task_id=task.task_id, group=group, budget=int(budget), prefix_steps=prefix_steps
    )
    chosen_so_far: List[int] = []
    best: Optional[float] = None

    for step in range(1, int(budget) + 1):
        available = [index for index in range(lattice.shape[0]) if index not in set(chosen_so_far)]
        if not available:
            break
        remaining = int(budget) - step + 1
        visible = list(result.history)
        rows = np.asarray(
            [
                policy_features(
                    lattice[index], task, visible, remaining, budget, source_scale
                )
                for index in available
            ],
            dtype=float,
        )
        step_bonus = None
        if bonus is not None:
            step_bonus = bonus
        elif bonus_fn is not None:
            step_bonus = bonus_fn(step, visible)
        if step_bonus is None:
            local = policy.select(rows)
        else:
            values = np.asarray(step_bonus, dtype=float).reshape(-1)
            if values.size != lattice.shape[0]:
                raise RouteBError("bonus must have one entry per lattice candidate")
            scores = policy.score(rows) + values[np.asarray(available, dtype=int)]
            local = int(np.argmax(scores))
        chosen = int(available[local])
        record = lookup(task_mod.design_from_feature(lattice[chosen]))
        valid = record.get("status") == contract.STATUS_VALID and record.get("cl") is not None
        cl = float(record["cl"]) if valid else None
        previous_best = best
        if cl is not None:
            best = cl if best is None else max(float(best), cl)
        meta_reward = route_b_reward(previous_best, best, step, budget, source_scale, valid)
        plain_reward = immediate_reward(previous_best, best, source_scale, valid)
        learning_reward = meta_reward if config.meta_objective else plain_reward
        result.history.append(
            {
                "step": step,
                "design_unit": [float(value) for value in lattice[chosen]],
                "design": dict(record.get("design") or task_mod.design_from_feature(lattice[chosen])),
                "status": record.get("status"),
                "cl": cl,
                "meta_reward": float(meta_reward),
                "plain_reward": float(plain_reward),
                "best_cl": best,
                "phase": "PREFIX" if step <= prefix_steps else "SUFFIX",
            }
        )
        chosen_so_far.append(chosen)
        if step <= prefix_steps:
            result.prefix_return += float(meta_reward)
            # The only legal gradient source: a decision this policy made, on the
            # prefix, using labels already observed. The suffix is never touched.
            if adapt and not config.supervised_training:
                policy.update(rows, local, learning_reward)
                result.adapted_steps += 1
        else:
            result.suffix_return += float(meta_reward)
    return result


def supervised_fit(
    policy: AcquisitionPolicy,
    task: "task_mod.CMTETask",
    lookup: Callable[[Mapping[str, float]], Mapping[str, Any]],
    *,
    budget: int = contract.ROUTE_B_BUDGET,
    source_scale: float = 1.0,
    lattice_seed: int = 20261129,
    rounds: int = 2,
    lattice: Optional[np.ndarray] = None,
) -> int:
    """Behaviour-cloning flavoured fit: regress the best prefix design.

    This is the honest stand-in for the pre-registered supervised policy: it
    learns from the best evaluated design each round, not from a meta objective.
    """
    steps = 0
    for _ in range(max(1, int(rounds))):
        rollout = run_rollout(
            contract.ROUTE_B_GROUPS[0],
            task,
            lookup,
            policy=policy,
            budget=budget,
            source_scale=source_scale,
            lattice_seed=lattice_seed,
            allow_adaptation=False,
            lattice=lattice,
        )
        evaluated = [row for row in rollout.history if row.get("cl") is not None]
        if not evaluated:
            continue
        best_row = max(evaluated, key=lambda row: float(row["cl"]))
        target = np.asarray(best_row["design_unit"], dtype=float)
        features = policy_features(
            target, task, [], budget, budget, source_scale
        )
        # one ridge step towards the feature direction that scores the best design
        policy.weights = 0.9 * policy.weights + 0.1 * features
        steps += 1
    return steps


def summarise_rollouts(rollouts: Sequence[RolloutResult]) -> Dict[str, Any]:
    """Group-level summary; the task stays the unit of replication."""
    by_group: Dict[str, Dict[str, Any]] = {}
    for item in rollouts:
        bucket = by_group.setdefault(
            item.group, {"n_rollouts": 0, "suffix": [], "best": [], "anytime": {}}
        )
        bucket["n_rollouts"] += 1
        bucket["suffix"].append(float(item.suffix_return))
        best = item.best_cl()
        if best is not None:
            bucket["best"].append(float(best))
        for point, value in item.anytime().items():
            if value is not None:
                bucket["anytime"].setdefault(point, []).append(float(value))
    out: Dict[str, Any] = {"schema": SCHEMA, "groups": {}}
    for group, bucket in by_group.items():
        out["groups"][group] = {
            "n_rollouts": bucket["n_rollouts"],
            "mean_suffix_return": float(np.mean(bucket["suffix"])) if bucket["suffix"] else None,
            "mean_best_cl": float(np.mean(bucket["best"])) if bucket["best"] else None,
            "anytime_mean": {
                point: float(np.mean(values)) for point, values in bucket["anytime"].items()
            },
        }
    return out
