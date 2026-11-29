"""S5: DE and PSO backends on the six pre-registered test tasks.

The stage is a backend robustness replication, not a second primary experiment:
six frozen test tasks x two backends (DE, PSO) x four route-A arms x two model
seeds x 128 paid evaluations == 12,288, exactly the frozen S5 cap.

Protocol notes that differ from the CMTE#1 P5 pilot
  * four arms instead of three (COND_MAML_BO joins the matrix);
  * one common optimisation seed (S5_OPT_SEED) drives the candidate pool, the
    five support designs, the three exploration designs, the DE/PSO random
    stream and the stagnation restarts, so a paired repeat differs from its
    twin only in the frozen model bundle;
  * the DE/PSO machinery itself (population 16, stagnation restart cap 16,
    budget 128, concentration_threshold 0.0) is the audited CMTE#1 code path.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

import numpy as np

from research.concorde_metaopt.cmte1 import p5_backends as p5
from research.concorde_metaopt.cmte1 import route_a as route_a1
from research.concorde_metaopt.cmte1 import tasks as task_mod

from . import arms_v2, contract, route_a as route_a_mod

SCHEMA = "cmte2.s5.v1"
S5_VERSION = "1.0.0"
STAGE = "S5"
TASK_SPLIT = "test"
TASK_IDS: tuple = ("tst2_06", "tst2_02", "tst2_05", "tst2_07", "tst2_12", "tst2_13")
BACKENDS: tuple = ("DE", "PSO")
ARMS: tuple = tuple(contract.ROUTE_A_ARMS)
REPEAT_SEEDS: tuple = tuple(int(value) for value in contract.MODEL_SEEDS[:2])
BUDGET = int(contract.DE_PSO_BUDGET)
S5_OPT_SEED = int(contract.CMTE1_SPLIT_SEED)
POPULATION = int(p5.POPULATION)
ANYTIME_MARKS = tuple(int(point) for point in p5.ANYTIME_MARKS)
MAX_STAGNATION_RESTARTS = int(p5.MAX_STAGNATION_RESTARTS)
MIN_POPULATION = int(p5.MIN_POPULATION)


class S5Error(RuntimeError):
    """Raised when the S5 matrix would break the frozen budget or protocol."""


def requested_budget(
    *,
    tasks: Sequence[str] = TASK_IDS,
    backends: Sequence[str] = BACKENDS,
    arms: Sequence[str] = ARMS,
    seeds: Sequence[int] = REPEAT_SEEDS,
    budget: int = BUDGET,
) -> int:
    return len(tuple(tasks)) * len(tuple(backends)) * len(tuple(arms)) * len(tuple(seeds)) * int(budget)


def _write_json(path: str, payload: Mapping[str, Any]) -> str:
    text = json.dumps(dict(payload), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frozen_tasks(split: Mapping[str, Sequence[Any]], *, task_ids: Sequence[str] = TASK_IDS) -> List[Any]:
    """The six pre-registered test tasks, in frozen order, refusing anything else."""
    by_id = {str(task.task_id): task for task in split[TASK_SPLIT]}
    missing = [task_id for task_id in task_ids if task_id not in by_id]
    if missing:
        raise S5Error("S5 task(s) %s are not in the test split" % (missing,))
    leaked = [task_id for task_id in task_ids if not str(task_id).startswith("tst2_")]
    if leaked:
        raise S5Error("S5 runs on the sealed test split only; non-test task(s) %s" % (leaked,))
    return [by_id[task_id] for task_id in task_ids]


def initial_population(
    task: Any,
    arm: str,
    *,
    predictor: Optional[Any] = None,
    support_labels: Optional[Sequence[float]] = None,
    optimisation_seed: int = S5_OPT_SEED,
) -> Any:
    """The 16 paid starting points handed to DE/PSO for one cell."""
    if arm not in ARMS:
        raise S5Error("unknown S5 arm %r" % (arm,))
    initial = route_a1.build_initial_set(
        task,
        route_a_mod.cmte1_arm(arm),
        predictor=None if arm == contract.ARM_SOBOL else predictor,
        support_labels=None if arm == contract.ARM_SOBOL else support_labels,
        seed=int(optimisation_seed),
    )
    matrix = np.asarray(list(initial.designs), dtype=float)
    expected = (POPULATION, len(contract.ACTIVE_DESIGN_VARIABLES))
    if matrix.shape != expected:
        raise S5Error("initial population has shape %r" % (matrix.shape,))
    keys = {tuple(round(float(value), 9) for value in row) for row in matrix}
    if len(keys) != POPULATION:
        raise S5Error("initial population contains duplicated designs")
    return initial


def run_cell(
    task: Any,
    backend: str,
    arm: str,
    evaluate_fn: Callable[[Mapping[str, float]], Mapping[str, Any]],
    *,
    predictor: Optional[Any] = None,
    support_labels: Optional[Sequence[float]] = None,
    optimisation_seed: int = S5_OPT_SEED,
    budget: int = BUDGET,
) -> Dict[str, Any]:
    """Run one (task, backend, arm, repeat) cell and charge exactly budget."""
    if backend not in BACKENDS:
        raise S5Error("unknown S5 backend %r" % (backend,))
    initial = initial_population(
        task,
        arm,
        predictor=predictor,
        support_labels=support_labels,
        optimisation_seed=optimisation_seed,
    )
    population = np.asarray(list(initial.designs), dtype=float)
    remaining = int(budget)
    restarts = 0
    trace: List[Dict[str, Any]] = []
    segments: List[Dict[str, Any]] = []
    population_now = population
    last: Dict[str, Any] = {}
    while remaining > 0:
        if remaining < MIN_POPULATION:
            raise S5Error(
                "%s/%s has %d evaluations left, below the smallest population"
                % (backend, arm, remaining)
            )
        keep = min(int(population_now.shape[0]), int(remaining))
        if keep < MIN_POPULATION:
            raise S5Error("%s/%s cannot rebuild a population of %d" % (backend, arm, keep))
        optimizer = p5._make_optimizer(
            backend, remaining, int(optimisation_seed) + 17 * restarts, population_now[:keep]
        )

        def _evaluate(unit_design: Sequence[float]) -> Dict[str, Any]:
            unit = np.asarray(unit_design, dtype=float)
            return p5.protocol_record(evaluate_fn(task_mod.design_from_feature(unit)))

        result = optimizer.run(_evaluate)
        segment = result.get("trace") or []
        trace.extend(segment)
        segments.append(
            {
                "restart": restarts,
                "budget": int(remaining),
                "evaluations": len(segment),
                "termination_reason": result.get("termination_reason"),
            }
        )
        last = result
        remaining = int(budget) - len(trace)
        if remaining <= 0:
            break
        restarts += 1
        if restarts > MAX_STAGNATION_RESTARTS:
            raise S5Error(
                "%s/%s stalled %d times, %d evaluations still unpaid"
                % (backend, arm, restarts, remaining)
            )
        population_now = p5._final_population(last)

    if len(trace) != int(budget):
        raise S5Error(
            "%s/%s spent %d evaluations, frozen budget is %d"
            % (backend, arm, len(trace), int(budget)),
        )
    feasible_rows = [
        row for row in trace if row.get("feasible") and row.get("objective") is not None
    ]
    best = min(feasible_rows, key=lambda row: float(row["objective"])) if feasible_rows else None
    return {
        "schema": SCHEMA,
        "s5_version": S5_VERSION,
        "stage": STAGE,
        "task_id": task.task_id,
        "backend": backend,
        "arm": arm,
        "seed": int(optimisation_seed),
        "optimisation_seed": int(optimisation_seed),
        "budget": int(budget),
        "population": int(population.shape[0]),
        "initial_population": population.tolist(),
        "initial_population_kind": initial.guided_kind,
        "status": last.get("status"),
        "termination_reason": segments[-1]["termination_reason"] if segments else None,
        "evaluations": len(trace),
        "stagnation_restarts": int(restarts),
        "segments": segments,
        "valid": sum(1 for row in trace if row.get("feasible")),
        "cache_hits": sum(1 for row in trace if row.get("cached")),
        "best_cl": None if best is None else -float(best["objective"]),
        "best_unit_vector": (
            None if best is None else list(best.get("unit_vector") or best.get("position") or [])
        ),
        "anytime_best_cl": p5._anytime_from_trace(trace, int(budget)),
        "trace": [
            {
                "iteration": row.get("iteration"),
                "status": row.get("status"),
                "valid": bool(row.get("valid")),
                "feasible": bool(row.get("feasible")),
                "cached": bool(row.get("cached")),
                "objective": row.get("objective"),
                "cl": None if row.get("objective") is None else -float(row["objective"]),
                "unit_vector": row.get("unit_vector") or row.get("position"),
            }
            for row in trace
        ],
    }


def make_progress():
    def _progress(state: Mapping[str, Any]) -> None:
        print("[S5] " + json.dumps(dict(state), sort_keys=True), flush=True)

    return _progress



def support_labels_from_cell(
    cell: Mapping[str, Any], support_designs: Sequence[Sequence[float]]
) -> List[float]:
    """Recover the five paid support labels from the first (SOBOL) cell trace.

    Same rule as the audited CMTE#1 helper: a failed support point stays missing,
    the arm then records SUPPORT_INCOMPLETE_FALLBACK instead of buying a free
    replacement for K.
    """
    wanted = {
        tuple(round(float(value), 9) for value in row): position
        for position, row in enumerate(support_designs)
    }
    found: Dict[int, float] = {}
    for row in cell.get("trace") or []:
        vector = row.get("unit_vector")
        if vector is None:
            continue
        key = tuple(round(float(value), 9) for value in vector)
        position = wanted.get(key)
        if position is None or position in found:
            continue
        if row.get("feasible") and row.get("objective") is not None:
            found[position] = -float(row["objective"])
    return [found[position] for position in sorted(found)]


def _cell_row(payload: Mapping[str, Any], *, model_seed: int) -> Dict[str, Any]:
    return {
        "task_id": payload["task_id"],
        "backend": payload["backend"],
        "arm": payload["arm"],
        "model_seed": int(model_seed),
        "optimisation_seed": int(payload["optimisation_seed"]),
        "budget": int(payload["budget"]),
        "status": payload["status"],
        "evaluations": int(payload["evaluations"]),
        "stagnation_restarts": int(payload["stagnation_restarts"]),
        "valid": int(payload["valid"]),
        "cache_hits": int(payload["cache_hits"]),
        "best_cl": payload["best_cl"],
        "anytime_best_cl": payload["anytime_best_cl"],
        "initial_population_kind": payload["initial_population_kind"],
    }


def run_s5(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    bundles: Mapping[int, "arms_v2.ArmsBundleV2"],
    *,
    seeds: Sequence[int] = REPEAT_SEEDS,
    budget: int = BUDGET,
    task_ids: Sequence[str] = TASK_IDS,
    backends: Sequence[str] = BACKENDS,
    arms: Sequence[str] = ARMS,
    optimisation_seed: int = S5_OPT_SEED,
    require_full_cap: bool = True,
    resume: bool = True,
    progress=None,
    evaluate_fn_factory: Optional[Callable[[Any], Callable[[Mapping[str, float]], Mapping[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Run the frozen S5 DE/PSO matrix and assert its exact charge."""
    arms_v2.validate_arms(arms)
    for backend in backends:
        if backend not in BACKENDS:
            raise S5Error("unknown S5 backend %r" % (backend,))
    cap = int(contract.STAGE_BUDGETS[STAGE])
    expected = requested_budget(
        tasks=task_ids, backends=backends, arms=arms, seeds=seeds, budget=int(budget)
    )
    if expected > cap:
        raise S5Error("%s would charge %d, frozen cap is %d" % (STAGE, expected, cap))
    if require_full_cap and expected != cap:
        raise S5Error("%s would charge %d, frozen cap is %d" % (STAGE, expected, cap))
    missing = [int(seed) for seed in seeds if int(seed) not in bundles]
    if missing:
        raise S5Error("no frozen route-A bundle for model seed(s) %s" % (missing,))
    tasks = frozen_tasks(split, task_ids=task_ids)
    os.makedirs(os.path.join(root_dir, "cells"), exist_ok=True)
    rows: List[Dict[str, Any]] = []
    total = len(tasks) * len(backends) * len(arms) * len(seeds)
    done = 0
    for task in tasks:
        if evaluate_fn_factory is None:
            from .s4 import task_evaluate_fn

            evaluate = task_evaluate_fn(evaluator, ledger, task, stage=STAGE)
        else:
            evaluate = evaluate_fn_factory(task)
        support_sets = {
            int(seed): route_a1.build_support_and_explore(task, int(optimisation_seed))
            for seed in seeds
        }
        for seed in seeds:
            support, _explore = support_sets[int(seed)]
            labels: Optional[List[float]] = None
            for backend in backends:
                for arm in arms:
                    path = os.path.join(
                        root_dir, "cells", "%s__%s__%s__%d.json" % (task.task_id, backend, arm, int(seed))
                    )
                    if resume and os.path.exists(path):
                        with open(path, "r", encoding="utf-8") as handle:
                            cell = json.load(handle)
                        if arm == contract.ARM_SOBOL and labels is None:
                            labels = support_labels_from_cell(cell, support)
                        rows.append(_cell_row(cell, model_seed=int(seed)))
                        done += 1
                        continue
                    predictor = None
                    if arm != contract.ARM_SOBOL:
                        if labels is None:
                            raise S5Error(
                                "the SOBOL cell of %s seed %d must be paid before the learned cells"
                                % (task.task_id, int(seed))
                            )
                        predictor = arms_v2.build_predictor(arm, bundles[int(seed)])
                    cell = run_cell(
                        task,
                        backend,
                        arm,
                        evaluate,
                        predictor=predictor,
                        support_labels=labels,
                        optimisation_seed=int(optimisation_seed),
                        budget=int(budget),
                    )
                    if arm == contract.ARM_SOBOL and labels is None:
                        labels = support_labels_from_cell(cell, support)
                        if len(labels) > int(route_a1.INIT_SUPPORT):
                            raise S5Error(
                                "the SOBOL cell of %s seed %d exposed %d support labels, more than %d"
                                % (task.task_id, int(seed), len(labels), int(route_a1.INIT_SUPPORT))
                            )
                        if len(labels) < int(route_a1.INIT_SUPPORT):
                            print(
                                "[S5] %s seed %d exposed only %d of %d support labels; learned arms record SUPPORT_INCOMPLETE_FALLBACK"
                                % (task.task_id, int(seed), len(labels), int(route_a1.INIT_SUPPORT)),
                                flush=True,
                            )
                    _write_json(path, cell)
                    row = _cell_row(cell, model_seed=int(seed))
                    row["cell_file"] = os.path.basename(path)
                    rows.append(row)
                    done += 1
                    if progress is not None:
                        progress(
                            {
                                "stage": STAGE,
                                "done": done,
                                "total": total,
                                "task_id": task.task_id,
                                "backend": backend,
                                "arm": arm,
                                "model_seed": int(seed),
                                "best_cl": cell["best_cl"],
                                "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
                            }
                        )
    summary = {
        "schema": SCHEMA,
        "s5_version": S5_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "stage": STAGE,
        "split": TASK_SPLIT,
        "tasks": [str(task.task_id) for task in tasks],
        "backends": list(backends),
        "arms": list(arms),
        "seeds": [int(value) for value in seeds],
        "optimisation_seed": int(optimisation_seed),
        "budget": int(budget),
        "population": POPULATION,
        "anytime_marks": list(ANYTIME_MARKS),
        "max_stagnation_restarts": MAX_STAGNATION_RESTARTS,
        "expected_evaluations": expected,
        "rows": rows,
        "n_cells": len(rows),
        "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
        "ledger_consistency": ledger.assert_consistent(),
    }
    summary["summary_sha256"] = _write_json(os.path.join(root_dir, "s5_summary.json"), summary)
    charged = int(ledger.per_stage_charged.get(STAGE, 0))
    if require_full_cap and charged != cap:
        raise S5Error("%s charged %d, frozen cap is %d" % (STAGE, charged, cap))
    return summary
