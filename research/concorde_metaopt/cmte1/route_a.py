"""CMTE1 route A: optimiser-agnostic warm start, seven arms, identical BO handover.

Contract (issue #17, sections 3 and 5):

* every arm spends the same 16 paid designs: 5 shared support designs (including
  the task real baseline), 8 model-guided candidates that obey one common
  diversity rule, and 3 shared exploration candidates;
* the Sobol arm gets the same 5 supports plus 11 non-learning candidates;
* after point 16 every arm hands the identical BO backend the same budget, and
  the GP only ever sees that arm own paid observations - CMTE never keeps
  steering the acquisition and never hands the GP a free prior;
* support failures stay charged: an arm cannot buy extra K for free;
* B = 64 per trajectory with the anytime curve recorded at B = 5/8/16/32/64.

Arm models are injected, so this module can be exercised without torch and
without source data while the P1 experts are still being trained.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract, tasks as task_mod

SCHEMA = "cmte1.route_a.v1"
ROUTE_A_VERSION = "1.0.0"

INIT_SUPPORT = 5
INIT_GUIDED = 8
INIT_EXPLORE = 3
INIT_TOTAL = INIT_SUPPORT + INIT_GUIDED + INIT_EXPLORE
POOL_SIZE = 2048
MIN_DIVERSITY = 0.10
DIVERSITY_RELAXATIONS = (1.0, 0.5, 0.25, 0.0)

LEARNING_ARMS = (
    contract.ARM_COND_JT,
    contract.ARM_COND_MAML,
    contract.ARM_EQUAL_JT_MAML,
    contract.ARM_PAPER_INSPIRED_STACKING,
    contract.ARM_TWO_JT_GATED_RANK,
    contract.ARM_CMTE,
)
NON_LEARNING_ARMS = (contract.ARM_SOBOL,)


class RouteAError(RuntimeError):
    """Raised on an illegal arm request or a broken budget/trajectory invariant."""


def baseline_design_feature() -> np.ndarray:
    """The task real baseline in unit coordinates (never the lower corner)."""
    out = np.zeros(len(contract.ACTIVE_DESIGN_VARIABLES), dtype=float)
    for index, name in enumerate(contract.ACTIVE_DESIGN_VARIABLES):
        lower, upper, baseline = contract.DESIGN_BOUNDS[name]
        out[index] = (float(baseline) - float(lower)) / (float(upper) - float(lower))
    return out


def _task_pool_seed(task: "task_mod.CMTETask", seed: int) -> int:
    digest = task_mod.task_fingerprint(task)
    return int(seed) + int(digest[:6], 16) % 100000


def _pool(task: "task_mod.CMTETask", seed: int) -> np.ndarray:
    """The shared 2,048-point coordinate pool of one (task, repeat)."""
    designs = task_mod.sample_designs(POOL_SIZE, seed=seed, method="sobol")
    return np.asarray([task_mod.design_feature(design) for design in designs], dtype=float)


def _min_distance(candidate: np.ndarray, taken: Sequence[np.ndarray]) -> float:
    if not taken:
        return float("inf")
    return float(min(float(np.linalg.norm(candidate - other)) for other in taken))


def _diverse_pick(
    pool: np.ndarray,
    order: Sequence[int],
    count: int,
    taken: Sequence[np.ndarray],
    exclude: Sequence[int],
    *,
    min_distance: float = MIN_DIVERSITY,
) -> List[int]:
    """Greedy diversity filter: the rule is shared, only the ordering differs."""
    chosen: List[int] = []
    banned = set(int(item) for item in exclude)
    selected = [np.asarray(item, dtype=float) for item in taken]
    for relaxation in DIVERSITY_RELAXATIONS:
        threshold = float(min_distance) * float(relaxation)
        for index in order:
            if len(chosen) >= count:
                return chosen
            index = int(index)
            if index in banned or index in chosen:
                continue
            candidate = pool[index]
            if threshold > 0.0 and _min_distance(candidate, selected + [pool[i] for i in chosen]) < threshold:
                continue
            chosen.append(index)
        if len(chosen) >= count:
            return chosen
    if len(chosen) < count:
        for index in order:
            if len(chosen) >= count:
                break
            index = int(index)
            if index in banned or index in chosen:
                continue
            chosen.append(index)
    return chosen[:count]


def _unique_rows(rows: Sequence[np.ndarray]) -> int:
    return len({tuple(round(float(value), 12) for value in row) for row in rows})


@dataclass(frozen=True)
class InitialSet:
    """The 16 paid starting designs of one arm on one task."""

    task_id: str
    arm: str
    support: Tuple[np.ndarray, ...]
    guided: Tuple[np.ndarray, ...]
    explore: Tuple[np.ndarray, ...]
    learning: bool
    guided_kind: str

    @property
    def designs(self) -> List[np.ndarray]:
        return [*self.support, *self.guided, *self.explore]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "arm": self.arm,
            "learning": self.learning,
            "guided_kind": self.guided_kind,
            "support": [list(map(float, item)) for item in self.support],
            "guided": [list(map(float, item)) for item in self.guided],
            "explore": [list(map(float, item)) for item in self.explore],
            "designs": [list(map(float, item)) for item in self.designs],
        }


def build_support_and_explore_indexed(
    task: "task_mod.CMTETask", seed: int = 20261129
) -> Tuple[List[np.ndarray], List[np.ndarray], List[int], List[int]]:
    """The 5 shared supports (baseline + 4) and 3 shared exploration points.

    Returns the points plus their pool indices, so the caller can ban exactly
    those coordinates instead of re-deriving them by distance.
    """
    pool = _pool(task, _task_pool_seed(task, seed))
    baseline = baseline_design_feature()
    support_index = _diverse_pick(pool, range(pool.shape[0]), INIT_SUPPORT - 1, [baseline], [])
    support = [baseline] + [pool[index] for index in support_index]
    explore_index = _diverse_pick(
        pool, range(pool.shape[0]), INIT_EXPLORE, support, support_index
    )
    explore = [pool[index] for index in explore_index]
    return support, explore, support_index, explore_index


def build_support_and_explore(
    task: "task_mod.CMTETask", seed: int = 20261129
) -> Tuple[List[np.ndarray], List[np.ndarray]]:
    """The 5 shared supports (baseline + 4) and the 3 shared exploration points."""
    support, explore, _, _ = build_support_and_explore_indexed(task, seed)
    return support, explore


class ArmPredictor:
    """Protocol: a fitted arm model that conditions on live support labels."""

    kind = "BASE"

    def condition(
        self,
        task: "task_mod.CMTETask",
        support_designs: Sequence[np.ndarray],
        support_labels: Sequence[float],
    ) -> None:  # pragma: no cover - protocol
        raise RouteAError("ArmPredictor.condition is abstract")

    def predict(
        self, task: "task_mod.CMTETask", designs: Sequence[np.ndarray]
    ) -> np.ndarray:  # pragma: no cover - protocol
        raise RouteAError("ArmPredictor.predict is abstract")

    def info(self) -> Dict[str, Any]:
        return {"kind": self.kind}


def build_initial_set(
    task: "task_mod.CMTETask",
    arm: str,
    *,
    predictor: Optional[ArmPredictor] = None,
    support_labels: Optional[Sequence[float]] = None,
    seed: int = 20261129,
) -> InitialSet:
    """Assemble the 16 starting designs for one arm.

    Learning arms need the five support labels first: they condition the arm
    model, score the shared pool, and take the eight best diverse candidates.
    """
    if arm not in contract.ROUTE_A_ARMS:
        raise RouteAError("unknown route-A arm %r" % (arm,))
    support, explore, support_index, explore_index = build_support_and_explore_indexed(task, seed)
    pool = _pool(task, _task_pool_seed(task, seed))
    pool_index = list(range(pool.shape[0]))
    used = list(support_index) + list(explore_index)
    taken = [np.asarray(item, dtype=float) for item in support] + [
        np.asarray(item, dtype=float) for item in explore
    ]

    if arm in NON_LEARNING_ARMS:
        guided_index = _diverse_pick(pool, pool_index, INIT_GUIDED, taken, used)
        guided_kind = "NON_LEARNING_POOL"
        learning = False
    elif predictor is None or support_labels is None or len(support_labels) < INIT_SUPPORT:
        # A failed support stays charged: the arm cannot buy a replacement K for
        # free, so an incomplete support set falls back to the shared pool order
        # and says so in the record instead of silently topping the set up.
        guided_index = _diverse_pick(pool, pool_index, INIT_GUIDED, taken, used)
        guided_kind = "SUPPORT_INCOMPLETE_FALLBACK"
        learning = False
    else:
        predictor.condition(task, support, support_labels)
        prediction = np.asarray(
            predictor.predict(task, [pool[i] for i in pool_index]), dtype=float
        ).reshape(-1)
        if prediction.size != pool.shape[0]:
            raise RouteAError(
                "arm predictor returned %d scores for %d pool points"
                % (prediction.size, pool.shape[0])
            )
        score = np.where(np.isfinite(prediction), prediction, -np.inf)
        order = sorted(pool_index, key=lambda index: (-float(score[index]), index))
        guided_index = _diverse_pick(pool, order, INIT_GUIDED, taken, used)
        guided_kind = "MODEL_GUIDED_DIVERSE"
        learning = True

    initial = InitialSet(
        task_id=task.task_id,
        arm=arm,
        support=tuple(np.asarray(item, dtype=float) for item in support),
        guided=tuple(pool[index] for index in guided_index),
        explore=tuple(np.asarray(item, dtype=float) for item in explore),
        learning=learning,
        guided_kind=guided_kind,
    )
    if len(initial.designs) != INIT_TOTAL:
        raise RouteAError("initial set carries %d designs, expected %d" % (len(initial.designs), INIT_TOTAL))
    if _unique_rows(initial.designs) != INIT_TOTAL:
        raise RouteAError("initial set contains duplicated designs")
    return initial


@dataclass
class ArmTrajectory:
    """Full recorded trajectory of one (task, arm, seed) repeat."""

    task_id: str
    arm: str
    seed: int
    budget: int
    history: List[Dict[str, Any]] = field(default_factory=list)
    initial: Optional[Dict[str, Any]] = None
    search_result: Optional[Dict[str, Any]] = None
    wall_seconds: float = 0.0

    def best_cl(self, upto: Optional[int] = None) -> Optional[float]:
        window = self.history if upto is None else self.history[: int(upto)]
        values = [
            row["cl"] for row in window if row["status"] == "VALID" and row["cl"] is not None
        ]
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
            "arm": self.arm,
            "seed": self.seed,
            "budget": self.budget,
            "initial": self.initial,
            "history": self.history,
            "anytime_best_cl": self.anytime(),
            "best_cl": self.best_cl(),
            "search_status": (self.search_result or {}).get("status"),
            "termination_reason": (self.search_result or {}).get("termination_reason"),
            "wall_seconds": self.wall_seconds,
        }


def objective_record(record: Mapping[str, Any]) -> Dict[str, Any]:
    """Adapt a FixedAlphaEvaluator record to the maml-opt evaluator protocol."""
    valid = record.get("status") == "VALID" and record.get("objective") is not None
    out: Dict[str, Any] = {
        "status": "VALID" if valid else str(record.get("status") or "EVALUATION_FAILED"),
        "valid": bool(valid),
        "constraints_g_le_zero": {},
        "analysis_calls": 1,
        "diagnostics": record.get("diagnostics"),
        "raw_status": record.get("status"),
    }
    if valid:
        out["objective"] = float(record["objective"])
        out["cl"] = float(record["cl"])
    else:
        out["error"] = str(record.get("diagnostics") or "evaluation failed")
    return out


def run_trajectory(
    arm: str,
    task: "task_mod.CMTETask",
    evaluate_fn: Callable[[Mapping[str, float]], Mapping[str, Any]],
    *,
    predictor: Optional[ArmPredictor] = None,
    seed: int = 20261129,
    budget: int = contract.ROUTE_A_BUDGET,
    on_initial_set: Optional[Callable[[InitialSet], None]] = None,
) -> ArmTrajectory:
    """Run one arm on one task: 16 paid starts, then the identical BO backend.

    evaluate_fn maps a physical 4-D design dict to an evaluator record; the
    ledger reservation lives there, so this module never fabricates a call.
    """
    if arm not in contract.ROUTE_A_ARMS:
        raise RouteAError("unknown route-A arm %r" % (arm,))
    if int(budget) < INIT_TOTAL:
        raise RouteAError("budget %d is below the %d-point initialisation" % (budget, INIT_TOTAL))
    from maml_opt.bayesian import ConstrainedBayesianOptimizer, run_search

    started = time.perf_counter()
    trajectory = ArmTrajectory(task_id=task.task_id, arm=arm, seed=int(seed), budget=int(budget))
    labels: List[float] = []
    valid_supports = 0

    def _call(unit_design: np.ndarray) -> Dict[str, Any]:
        physical = task_mod.design_from_feature(unit_design)
        record = evaluate_fn(physical)
        trajectory.history.append(
            {
                "index": len(trajectory.history),
                "design": dict(record.get("design") or physical),
                "design_key": record.get("design_key"),
                "status": record.get("status"),
                "cl": record.get("cl"),
                "objective": record.get("objective"),
                "alpha_deg": record.get("alpha_deg"),
                "fixed_spanwise_twist_deg": record.get("fixed_spanwise_twist_deg"),
                "cached": record.get("cached", False),
            }
        )
        return objective_record(record)

    support, explore = build_support_and_explore(task, seed)
    optimizer = ConstrainedBayesianOptimizer(
        np.zeros(len(contract.ACTIVE_DESIGN_VARIABLES)),
        np.ones(len(contract.ACTIVE_DESIGN_VARIABLES)),
        seed=int(seed) % 100000,
    )
    for unit in support:
        result = _call(np.asarray(unit, dtype=float))
        if result["valid"]:
            labels.append(float(result["cl"]))
            valid_supports += 1
        optimizer.tell(np.asarray(unit, dtype=float), result, {"selection_method": "INITIAL_SUPPORT"})

    initial = build_initial_set(
        task,
        arm,
        predictor=predictor,
        support_labels=labels if valid_supports == INIT_SUPPORT else None,
        seed=seed,
    )
    trajectory.initial = initial.to_dict()
    if on_initial_set is not None:
        on_initial_set(initial)

    remaining = [np.asarray(item, dtype=float) for item in list(initial.guided) + list(initial.explore)]
    remaining = [row for row in remaining]

    def _evaluator(unit_design: np.ndarray) -> Dict[str, Any]:
        return _call(np.asarray(unit_design, dtype=float))

    result = run_search(
        optimizer,
        _evaluator,
        np.asarray(remaining, dtype=float),
        int(budget) - INIT_SUPPORT,
        strategy="bayesian",
    )
    trajectory.search_result = {
        "status": result.get("status"),
        "termination_reason": result.get("termination_reason"),
        "design_evaluations": result.get("design_evaluations"),
        "valid_evaluations": result.get("valid_evaluations"),
        "best_feasible": result.get("best_feasible"),
    }
    trajectory.wall_seconds = time.perf_counter() - started
    if len(trajectory.history) != int(budget):
        raise RouteAError(
            "arm %s on %s spent %d evaluations, expected %d"
            % (arm, task.task_id, len(trajectory.history), int(budget))
        )
    return trajectory


def summarise_trajectory(trajectory: ArmTrajectory) -> Dict[str, Any]:
    """Compact per-(task, arm, seed) summary used by the paired statistics."""
    return {
        "task_id": trajectory.task_id,
        "arm": trajectory.arm,
        "seed": trajectory.seed,
        "budget": trajectory.budget,
        "best_cl": trajectory.best_cl(),
        "anytime_best_cl": trajectory.anytime(),
        "n_valid": sum(1 for row in trajectory.history if row["status"] == "VALID"),
        "n_failed": sum(1 for row in trajectory.history if row["status"] != "VALID"),
        "wall_seconds": trajectory.wall_seconds,
    }
