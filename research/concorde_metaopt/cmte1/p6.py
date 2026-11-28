"""CMTE1 route B / P6: sequential acquisition policy on the real solver.

Contract (issue #17, sections 4 and 8):

* 12 pre-selected test tasks x 6 pre-registered groups x 2 repeats x 96 = 13,824;
* the policy decides from its OWN history, the task conditions and the remaining
  budget - it never sees an unevaluated truth;
* the policy is trained on the 32 source tasks through an offline lookup of the
  P1 design bank (a pure lookup, no new aerodynamic evaluations), then adapted
  on the prefix of its own on-policy trajectory;
* the final evaluation runs the real solver in the loop and never reads the
  sealed P2 query lattice;
* prefix decisions are the only legal gradient source - the suffix measures the
  held-out return and is never used for a policy update.

A/B attribution.  B0 groups keep the plain sequential acquisition.  B1 groups
use the budget-weighted meta reward.  A0 groups score candidates with a frozen
task-independent constant bonus; A1 groups score them with the fitted CMTE
fusion model adapted on the observed prefix, so the difference between A0 and A1
is exactly whether the task-conditioned model shapes acquisition.

"""

from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import arms as arms_mod
from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import route_b
from research.concorde_metaopt.cmte1 import tasks as task_mod

SCHEMA = "cmte1.p6.v1"
P6_VERSION = "1.0.0"
STAGE = "P6"
BUDGET = int(contract.ROUTE_B_BUDGET)
REPEATS = 2
N_TASKS = 12
WARMUP_STEPS = 6
SUPPORT_WINDOW = 8
BONUS_SCALE = 0.02
TRAIN_EPOCHS = 2


class P6Error(RuntimeError):
    """Raised when a P6 cell would break the frozen protocol or the budget."""


def uses_model_bonus(group: str) -> bool:
    """The A factor: A1 groups let the fitted CMTE model shape acquisition.

    A0 groups score candidates with the frozen, task-independent constant only,
    so A1 minus A0 isolates the contribution of the learned fusion model rather
    than of the sequential-acquisition machinery.
    """
    if group not in route_b.GROUP_CONFIGS:
        raise P6Error("unknown route-B group %r" % (group,))
    return str(group).startswith("A1")


def p6_task_ids(split: Mapping[str, Sequence[Any]]) -> List[str]:
    """The 12 pre-selected test tasks (the first twelve by frozen task id).

    The subset is a fixed function of the sealed split and of nothing else: it
    is not chosen after seeing any CMTE result.
    """
    return [task.task_id for task in list(split["test"])[:N_TASKS]]


def cell_lattice(task: Any, seed: int, *, size: int = BUDGET) -> np.ndarray:
    """The pre-registered candidate lattice of one (task, repeat) cell.

    It is a deterministic function of the task fingerprint and the repeat seed,
    so every group walks the same candidate set and only the acquisition order
    can differ.
    """
    base = 20261129 + int(seed) * 7919
    lattice_seed = base + int(task_mod.task_fingerprint(task)[:6], 16) % 100000
    designs = task_mod.sample_designs(int(size), seed=lattice_seed, method="sobol")
    lattice = np.asarray(
        [task_mod.design_feature(design) for design in designs], dtype=float
    )
    if lattice.shape != (int(size), 4):
        raise P6Error("lattice has shape %r, expected (%d, 4)" % (lattice.shape, int(size)))
    return lattice


def class_constant_bonus(lattice: np.ndarray, *, scale: float = BONUS_SCALE) -> np.ndarray:
    """The task-independent acquisition prior used before any label exists.

    It only says that mid-range designs are a safer bet; it carries no task
    information, so it cannot smuggle the A factor into an A0 group.
    """
    values = np.asarray(lattice, dtype=float)
    centre = np.full(values.shape[1], 0.5)
    distance = np.sum((values - centre) ** 2, axis=1)
    largest = float(np.max(distance))
    if largest <= 0.0:
        return np.zeros(values.shape[0], dtype=float)
    return float(scale) * (-distance / largest)


def _zscore(values: np.ndarray, *, scale: float = BONUS_SCALE) -> np.ndarray:
    flat = np.asarray(values, dtype=float).reshape(-1)
    if flat.size == 0:
        return flat
    spread = float(np.std(flat))
    if not np.isfinite(spread) or spread <= 1e-12:
        return np.zeros(flat.size, dtype=float)
    centred = (flat - float(np.mean(flat))) / spread
    return float(scale) * centred


class PrefixScorer:
    """Scores the lattice from the fitted CMTE model, adapted on own history.

    The model is re-conditioned on the most recent observed prefix points, so
    the acquisition signal only ever uses labels this policy already paid for.
    """

    def __init__(
        self,
        bundle: Any,
        task: Any,
        lattice: np.ndarray,
        *,
        predict_task: Any = None,
        window: int = SUPPORT_WINDOW,
        scale: float = BONUS_SCALE,
    ) -> None:
        self.bundle = bundle
        self.task = task
        self.lattice = np.asarray(lattice, dtype=float)
        self.predict_task = predict_task if predict_task is not None else task
        self.window = int(window)
        self.scale = float(scale)

    def __call__(self, step: int, history: Sequence[Mapping[str, Any]]) -> np.ndarray:
        observed = [row for row in history if row.get("cl") is not None]
        if len(observed) < int(WARMUP_STEPS):
            return class_constant_bonus(self.lattice, scale=self.scale)
        window = observed[-self.window :]
        support = np.asarray([row["design_unit"] for row in window], dtype=float)
        labels = np.asarray([float(row["cl"]) for row in window], dtype=float)
        predictor = arms_mod.build_predictor(contract.ARM_CMTE, self.bundle)
        predictor.condition(self.task, support, labels)
        prediction = np.asarray(
            predictor.predict(self.predict_task, self.lattice), dtype=float
        ).reshape(-1)
        return _zscore(prediction, scale=self.scale)


def source_bank_lookup(corpus: Any, task_id: str) -> Callable[[Mapping[str, float]], Dict[str, Any]]:
    """Nearest-neighbour lookup into the frozen P1 design bank of one source task.

    This is a pure table read: it triggers no solver call and therefore no new
    aerodynamic evaluation, exactly as the protocol allows for policy training.
    """
    if task_id not in corpus.task_designs:
        raise P6Error("task %r is not in the frozen P1 corpus" % (task_id,))
    designs = list(corpus.task_designs[task_id])
    labels = list(corpus.task_labels[task_id])
    if len(designs) != len(labels):
        raise P6Error(
            "task %r has %d designs but %d labels" % (task_id, len(designs), len(labels))
        )
    features = np.asarray([task_mod.design_feature(design) for design in designs], dtype=float)
    values = np.asarray([float(value) for value in labels], dtype=float)

    def _lookup(design: Mapping[str, float]) -> Dict[str, Any]:
        query = np.asarray(task_mod.design_feature(design), dtype=float)
        index = int(np.argmin(np.linalg.norm(features - query, axis=1)))
        return {
            "status": contract.STATUS_VALID,
            "cl": float(values[index]),
            "design": dict(designs[index]),
            "bank_index": index,
        }

    return _lookup


def task_scale(corpus: Any, task_id: str) -> float:
    """A per-task reward scale read off the frozen bank, never off test labels."""
    labels = list(corpus.task_labels.get(task_id) or [])
    if not labels:
        return route_b.BASELINE_SCALE_FLOOR
    value = float(np.max(np.abs(np.asarray(labels, dtype=float))))
    return max(value, route_b.BASELINE_SCALE_FLOOR)


def train_policy(
    group: str,
    corpus: Any,
    *,
    task_order: Sequence[Any],
    bundle: Any = None,
    epochs: int = TRAIN_EPOCHS,
    budget: int = BUDGET,
    scale_by_task: Optional[Mapping[str, float]] = None,
) -> Tuple[route_b.AcquisitionPolicy, Dict[str, Any]]:
    """Train one route-B policy on the source tasks through the frozen bank.

    B1 groups take real policy-gradient steps on their own prefix decisions.
    The supervised group clones the best observed prefix design instead.  A1
    groups also see the acquisition bonus during training, so the policy that
    reaches test time has actually learned to use the model signal.
    """
    if group not in route_b.GROUP_CONFIGS:
        raise P6Error("unknown route-B group %r" % (group,))
    config = route_b.GROUP_CONFIGS[group]
    policy = route_b.AcquisitionPolicy()
    scales = dict(scale_by_task or {})
    trainable = [task for task in task_order if task.task_id in corpus.task_designs]
    if not trainable:
        raise P6Error("no source task available to train the route-B policy")
    rollouts = 0
    returns: List[float] = []
    for _ in range(max(1, int(epochs))):
        for task in trainable:
            lookup = source_bank_lookup(corpus, task.task_id)
            source_scale = float(scales.get(task.task_id, 1.0))
            # One frozen training lattice per source task, shared by the policy
            # and the model bonus. Passing the lattice explicitly keeps the
            # bonus aligned with the candidates the rollout can actually pick.
            lattice = cell_lattice(task, 7, size=int(budget))
            bonus_fn = None
            if uses_model_bonus(group) and bundle is not None and not config.supervised_training:
                bonus_fn = PrefixScorer(bundle, task, lattice)
            if config.supervised_training:
                route_b.supervised_fit(
                    policy,
                    task,
                    lookup,
                    budget=budget,
                    source_scale=source_scale,
                    rounds=1,
                    lattice=lattice,
                )
            else:
                result = route_b.run_rollout(
                    group,
                    task,
                    lookup,
                    policy=policy,
                    budget=budget,
                    source_scale=source_scale,
                    allow_adaptation=bool(config.adaptation_in_training),
                    lattice=lattice,
                    bonus_fn=bonus_fn,
                )
                returns.append(float(result.prefix_return))
            rollouts += 1
    report = {
        "group": group,
        "episodes": int(rollouts),
        "epochs": int(max(1, int(epochs))),
        "n_train_tasks": int(len(trainable)),
        "mean_prefix_return": float(np.mean(returns)) if returns else None,
        "policy": policy.snapshot(),
        "config": config.to_dict(),
    }
    return policy, report


def _bind(evaluator: Any, ledger: Any, task: Any) -> Callable[[Mapping[str, float]], Dict[str, Any]]:
    """Bind one test task condition to the fixed-alpha evaluator and P6 ledger."""

    def _evaluate(design: Mapping[str, float]) -> Dict[str, Any]:
        return evaluator.evaluate(
            design,
            alpha_deg=float(task.alpha_deg),
            fixed_spanwise_twist_deg=float(task.fixed_spanwise_twist_deg),
            task_id=task.task_id,
            purpose="search",
            ledger=ledger,
            stage=STAGE,
            use_cache=True,
        )

    return _evaluate


def evaluate_cell(
    task: Any,
    group: str,
    policy: route_b.AcquisitionPolicy,
    evaluate_fn: Callable[[Mapping[str, float]], Mapping[str, Any]],
    *,
    seed: int,
    budget: int = BUDGET,
    source_scale: float = 1.0,
    bonus_fn: Optional[Callable[[int, Sequence[Mapping[str, Any]]], np.ndarray]] = None,
) -> Dict[str, Any]:
    """One P6 cell: a real-solver rollout of one group on one test task.

    Every lattice design is bought from the solver at most once per cell, so the
    cell charges exactly its frozen budget and never reads the sealed P2 query
    lattice.
    """
    lattice = cell_lattice(task, seed, size=int(budget))
    seen: List[int] = []

    def _lookup(design: Mapping[str, float]) -> Dict[str, Any]:
        query = np.asarray(task_mod.design_feature(design), dtype=float)
        index = int(np.argmin(np.linalg.norm(lattice - query, axis=1)))
        if index in seen:
            raise P6Error("cell repeated lattice index %d" % (index,))
        seen.append(index)
        return evaluate_fn(design)

    result = route_b.run_rollout(
        group,
        task,
        _lookup,
        policy=policy,
        budget=int(budget),
        source_scale=source_scale,
        lattice=lattice,
        bonus_fn=bonus_fn,
    )
    if len(result.history) != int(budget):
        raise P6Error(
            "cell spent %d evaluations, frozen budget is %d"
            % (len(result.history), int(budget))
        )
    payload = result.to_dict()
    payload["schema"] = SCHEMA
    payload["p6_version"] = P6_VERSION
    payload["stage"] = STAGE
    payload["seed"] = int(seed)
    payload["lattice_size"] = int(budget)
    payload["bonus"] = "MODEL" if bonus_fn is not None else "NONE"
    payload["n_valid"] = sum(1 for row in result.history if row.get("cl") is not None)
    payload["n_failed"] = int(budget) - int(payload["n_valid"])
    return payload


def _write_json(path: str, payload: Mapping[str, Any]) -> str:
    import hashlib

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    text = json.dumps(dict(payload), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256((text + "\n").encode("utf-8")).hexdigest()


def run_p6(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    corpus: Any,
    bundle: Any,
    *,
    repeats: int = REPEATS,
    budget: int = BUDGET,
    require_full_cap: bool = True,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Run the frozen P6 matrix: 12 test x 6 groups x 2 repeats x 96."""
    stage = STAGE
    cap = int(contract.STAGE_BUDGETS[stage])
    wanted = set(p6_task_ids(split))
    tasks = [task for task in split["test"] if task.task_id in wanted]
    expected = len(tasks) * len(contract.ROUTE_B_GROUPS) * int(repeats) * int(budget)
    if expected > cap:
        raise P6Error("P6 would charge %d, frozen cap is %d" % (expected, cap))
    if require_full_cap and expected != cap:
        raise P6Error("P6 would charge %d, frozen cap is %d" % (expected, cap))
    seeds = [int(value) for value in contract.MODEL_SEEDS[: int(repeats)]]
    if len(seeds) != int(repeats):
        raise P6Error("repeats=%d but only %d frozen model seeds" % (int(repeats), len(seeds)))
    os.makedirs(root_dir, exist_ok=True)
    source_tasks = [task for task in split["source"] if task.task_id in corpus.task_designs]
    scale_by_task = {task.task_id: task_scale(corpus, task.task_id) for task in source_tasks}
    if not scale_by_task:
        raise P6Error("no source task available to calibrate the route-B reward scale")
    # One global reward scale read off the frozen source banks; no test label
    # ever enters it.
    global_scale = float(np.median(list(scale_by_task.values())))
    scales = {task.task_id: global_scale for task in tasks}
    cells: List[Dict[str, Any]] = []
    done = 0
    total = len(tasks) * len(contract.ROUTE_B_GROUPS) * len(seeds)
    training: Dict[str, Any] = {}
    for seed in seeds:
        for group in contract.ROUTE_B_GROUPS:
            config = route_b.GROUP_CONFIGS[group]
            policy, report = train_policy(
                group,
                corpus,
                task_order=source_tasks,
                bundle=bundle if uses_model_bonus(group) else None,
                budget=int(budget),
                scale_by_task=scale_by_task,
            )
            training["%s|%d" % (group, int(seed))] = report
            for task in tasks:
                bonus_fn = None
                if uses_model_bonus(group) and bundle is not None:
                    bonus_fn = PrefixScorer(bundle, task, cell_lattice(task, seed, size=int(budget)))
                payload = evaluate_cell(
                    task,
                    group,
                    policy,
                    _bind(evaluator, ledger, task),
                    seed=seed,
                    budget=int(budget),
                    source_scale=scales.get(task.task_id, 1.0),
                    bonus_fn=bonus_fn,
                )
                path = os.path.join(
                    root_dir, "cells", "%s__%s__%d.json" % (task.task_id, group, int(seed))
                )
                payload["cell_sha256"] = _write_json(path, payload)
                cells.append(
                    {
                        "task_id": task.task_id,
                        "group": group,
                        "seed": int(seed),
                        "best_cl": payload.get("best_cl"),
                        "n_valid": payload.get("n_valid"),
                        "n_failed": payload.get("n_failed"),
                        "prefix_return": payload.get("prefix_return"),
                        "suffix_return": payload.get("suffix_return"),
                        "path": path,
                    }
                )
                done += 1
                if progress is not None:
                    progress(
                        {
                            "stage": stage,
                            "done": done,
                            "total": total,
                            "task_id": task.task_id,
                            "group": group,
                            "seed": int(seed),
                            "best_cl": payload.get("best_cl"),
                            "charged": int(ledger.per_stage_charged.get(stage, 0)),
                        }
                    )
    charged = int(ledger.per_stage_charged.get(stage, 0))
    if charged > cap:
        raise P6Error("P6 charged %d, frozen cap is %d" % (charged, cap))
    if require_full_cap and charged != cap:
        raise P6Error("P6 charged %d, frozen cap is %d" % (charged, cap))
    return {
        "schema": SCHEMA,
        "p6_version": P6_VERSION,
        "stage": stage,
        "charged": charged,
        "n_tasks": len(tasks),
        "task_ids": [task.task_id for task in tasks],
        "n_groups": len(contract.ROUTE_B_GROUPS),
        "groups": list(contract.ROUTE_B_GROUPS),
        "seeds": seeds,
        "budget": int(budget),
        "cells": cells,
        "training": training,
        "summary": summarise_cells(cells),
    }


def summarise_cells(cells: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Group-level P6 summary; the task stays the unit of replication."""
    by_group: Dict[str, Dict[str, Any]] = {}
    for cell in cells:
        bucket = by_group.setdefault(cell["group"], {"best": [], "suffix": [], "failed": 0})
        value = cell.get("best_cl")
        if value is not None:
            bucket["best"].append(float(value))
        suffix = cell.get("suffix_return")
        if suffix is not None:
            bucket["suffix"].append(float(suffix))
        bucket["failed"] += int(cell.get("n_failed") or 0)
    out: Dict[str, Any] = {"schema": SCHEMA, "groups": {}}
    for group, bucket in by_group.items():
        out["groups"][group] = {
            "n_cells": len(bucket["best"]),
            "mean_best_cl": float(np.mean(bucket["best"])) if bucket["best"] else None,
            "mean_suffix_return": float(np.mean(bucket["suffix"])) if bucket["suffix"] else None,
            "n_failed": int(bucket["failed"]),
        }
    return out
