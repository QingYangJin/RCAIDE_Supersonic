"""P5: DE and PSO backends seeded by three different initialisers.

The pilot asks one question: does a learned warm start survive being handed to
a *different* optimiser?  Budget (128 evaluations, population 16) is identical
in every cell; only the initial population changes.

Initial populations (the same 16-point skeleton in every learning cell)
  5 shared support designs + 8 guided designs + 3 shared exploration designs
  SOBOL   guided points come from the non-learning lattice order
  COND_JT guided points are ranked by the pooled conditional JT expert
  CMTE    guided points are ranked by the gated JT+MAML fusion

Accounting.  The paper protocol says shared support may be solved once but every
arm is still charged for it on equal terms.  Each cell therefore charges exactly
128 attempts; the repeats of the shared support inside one task are served from
the evaluator cache and land in the cache_hits counter while still consuming the
cell budget.  6 tasks x 2 backends x 3 methods x 2 repeats x 128 = 9,216.
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

import numpy as np

from research.concorde_metaopt.cmte1 import arms as arms_mod
from research.concorde_metaopt.cmte1 import contract, route_a, stages
from research.concorde_metaopt.cmte1 import tasks as task_mod

SCHEMA = "cmte1.p5_backends.v1"
P5_VERSION = "1.0.0"
POPULATION = 16
REPEATS = 2
BUDGET = int(contract.DE_PSO_BUDGET)
N_TASKS = 6
STAGE = "P5"
ANYTIME_MARKS = (5, 8, 16, 32, 64, 128)
MAX_STAGNATION_RESTARTS = 16
MIN_POPULATION = 4

METHOD_TO_ARM = {
    "SOBOL": contract.ARM_SOBOL,
    "COND_JT": contract.ARM_COND_JT,
    "CMTE": contract.ARM_CMTE,
}


class P5Error(RuntimeError):
    """Raised when a P5 cell would break the frozen budget or protocol."""


def p5_task_ids(split: Mapping[str, Sequence[Any]]) -> List[str]:
    """The pre-registered six test tasks of P5 (first six in frozen order)."""
    ids = [task.task_id for task in split["test"]]
    if len(ids) < N_TASKS:
        raise P5Error("P5 needs %d test tasks, the split has %d" % (N_TASKS, len(ids)))
    return ids[:N_TASKS]


def _key(unit: Sequence[float]) -> tuple:
    return tuple(round(float(value), 9) for value in unit)


def initial_population(
    task: Any,
    method: str,
    *,
    predictor: Optional[Any] = None,
    support_labels: Optional[Sequence[float]] = None,
    seed: int = 20261129,
) -> np.ndarray:
    """The 16 paid starting points handed to DE/PSO for one cell."""
    arm = METHOD_TO_ARM.get(str(method))
    if arm is None:
        raise P5Error("unknown P5 method %r" % (method,))
    initial = route_a.build_initial_set(
        task,
        arm,
        predictor=None if method == "SOBOL" else predictor,
        support_labels=None if method == "SOBOL" else support_labels,
        seed=int(seed),
    )
    matrix = np.asarray(list(initial.designs), dtype=float)
    if matrix.shape != (POPULATION, len(contract.ACTIVE_DESIGN_VARIABLES)):
        raise P5Error("initial population has shape %r" % (matrix.shape,))
    if len({_key(row) for row in matrix}) != POPULATION:
        raise P5Error("initial population contains duplicated designs")
    return matrix


def protocol_record(record: Mapping[str, Any]) -> Dict[str, Any]:
    """Adapt an evaluator record to the DE/PSO evaluator protocol.

    Feasibility is one explicit constraint so DE and PSO read the same signal:
    g = 0 when the fixed-alpha solve returned a finite CL, g = 1 when it did not.
    """
    valid = record.get("status") == "VALID" and record.get("cl") is not None
    out: Dict[str, Any] = {
        "status": "VALID" if valid else str(record.get("status") or "EVALUATION_FAILED"),
        "valid": bool(valid),
        "feasible": bool(valid),
        "constraints_g_le_zero": {"g_solver_failure": 0.0 if valid else 1.0},
        "analysis_calls": 1,
        "diagnostics": record.get("diagnostics"),
        "raw_status": record.get("status"),
        "task_id": record.get("task_id"),
        "cl": record.get("cl"),
        "cached": bool(record.get("cached", False)),
    }
    if valid:
        out["objective"] = float(record["objective"])
    else:
        out["error"] = str(record.get("diagnostics") or record.get("status") or "unknown")
    return out


def _anytime_from_trace(
    trace: Sequence[Mapping[str, Any]], budget: int
) -> Dict[str, Optional[float]]:
    """Best feasible CL after each frozen checkpoint of the trajectory."""
    out: Dict[str, Optional[float]] = {}
    best: Optional[float] = None
    index = 0
    for point in ANYTIME_MARKS:
        if point > int(budget):
            continue
        stop = min(int(point), len(trace))
        while index < stop:
            row = trace[index]
            objective = row.get("objective")
            if row.get("feasible") and objective is not None:
                cl = -float(objective)
                best = cl if best is None else max(best, cl)
            index += 1
        out[str(point)] = best
    return out


def _make_optimizer(backend: str, budget: int, seed: int, population: np.ndarray) -> Any:
    dimension = len(contract.ACTIVE_DESIGN_VARIABLES)
    if backend == "DE":
        from research.concorde_metaopt.optimization.baseline_de import (
            DifferentialEvolutionBaseline,
        )

        return DifferentialEvolutionBaseline(
            dimension,
            int(budget),
            seed=int(seed) % 100000,
            population_size=int(population.shape[0]),
            initial_population=population,
            # Zero threshold: the frozen initial population must never be
            # topped up with LHS points, otherwise the three methods stop
            # sharing a skeleton and the contrast is no longer the ranking.
            concentration_threshold=0.0,
        )
    if backend == "PSO":
        from research.concorde_metaopt.optimization.baseline_pso import (
            ParticleSwarmBaseline,
        )

        return ParticleSwarmBaseline(
            dimension,
            int(budget),
            seed=int(seed) % 100000,
            swarm_size=int(population.shape[0]),
            initial_positions=population,
        )
    raise P5Error("unknown P5 backend %r" % (backend,))


def _final_population(result: Mapping[str, Any]) -> np.ndarray:
    rows = result.get("final_population") or result.get("final_swarm") or []
    vectors = []
    for row in rows:
        vector = row.get("unit_vector") or row.get("position")
        if vector is None:
            raise P5Error("optimiser result row carries no unit vector")
        vectors.append([float(value) for value in vector])
    if not vectors:
        raise P5Error("optimiser returned no final population")
    return np.asarray(vectors, dtype=float)


def run_cell(
    task: Any,
    backend: str,
    method: str,
    evaluate_fn: Callable[[Mapping[str, float]], Mapping[str, Any]],
    *,
    predictor: Optional[Any] = None,
    support_labels: Optional[Sequence[float]] = None,
    seed: int = 20261129,
    budget: int = BUDGET,
) -> Dict[str, Any]:
    """Run one (task, backend, method, repeat) cell and charge exactly budget."""
    if backend not in contract.P5_BACKENDS:
        raise P5Error("unknown P5 backend %r" % (backend,))
    population = initial_population(
        task, method, predictor=predictor, support_labels=support_labels, seed=seed
    )
    initial = route_a.build_initial_set(
        task,
        METHOD_TO_ARM[str(method)],
        predictor=None if method == "SOBOL" else predictor,
        support_labels=None if method == "SOBOL" else support_labels,
        seed=int(seed),
    )
    remaining = int(budget)
    restarts = 0
    trace: List[Dict[str, Any]] = []
    segments: List[Dict[str, Any]] = []
    population_now = population
    last: Dict[str, Any] = {}
    while remaining > 0:
        if remaining < MIN_POPULATION:
            raise P5Error(
                "%s/%s has %d evaluations left, below the smallest population"
                % (backend, method, remaining)
            )
        keep = min(int(population_now.shape[0]), int(remaining))
        if keep < MIN_POPULATION:
            raise P5Error("%s/%s cannot rebuild a population of %d" % (backend, method, keep))
        optimizer = _make_optimizer(
            backend, remaining, seed + 17 * restarts, population_now[:keep]
        )

        def _evaluate(unit_design: Sequence[float]) -> Dict[str, Any]:
            unit = np.asarray(unit_design, dtype=float)
            return protocol_record(evaluate_fn(task_mod.design_from_feature(unit)))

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
        # The library stops a DE generation early when nothing improves.  Rather
        # than shrink the paid budget, restart from the surviving population with
        # the remaining budget and record the restart count in the cell record.
        restarts += 1
        if restarts > MAX_STAGNATION_RESTARTS:
            raise P5Error(
                "%s/%s stalled %d times, %d evaluations still unpaid"
                % (backend, method, restarts, remaining)
            )
        population_now = _final_population(last)

    if len(trace) != int(budget):
        raise P5Error(
            "%s/%s spent %d evaluations, frozen budget is %d"
            % (backend, method, len(trace), int(budget)),
        )
    feasible_rows = [
        row for row in trace if row.get("feasible") and row.get("objective") is not None
    ]
    best = min(feasible_rows, key=lambda row: float(row["objective"])) if feasible_rows else None
    return {
        "schema": SCHEMA,
        "p5_version": P5_VERSION,
        "stage": STAGE,
        "task_id": task.task_id,
        "backend": backend,
        "method": method,
        "seed": int(seed),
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
        "anytime_best_cl": _anytime_from_trace(trace, int(budget)),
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


def support_labels_from_cell(
    cell: Mapping[str, Any], support_designs: Sequence[Sequence[float]]
) -> List[float]:
    """Recover the five paid support labels from the first (SOBOL) cell trace.

    The shared support designs are part of every initial population, so the
    SOBOL cell pays for them first and its trace is the only legal source of the
    labels the learning cells adapt on.  A failed support point stays missing:
    the arm then records SUPPORT_INCOMPLETE_FALLBACK instead of buying a
    replacement for free.
    """
    wanted = {_key(row): position for position, row in enumerate(support_designs)}
    found: Dict[int, float] = {}
    for row in cell.get("trace") or []:
        vector = row.get("unit_vector")
        if vector is None:
            continue
        position = wanted.get(_key(vector))
        if position is None or position in found:
            continue
        if row.get("feasible") and row.get("objective") is not None:
            found[position] = -float(row["objective"])
    return [found[position] for position in sorted(found)]


def run_p5(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    bundle: Any,
    *,
    repeats: int = REPEATS,
    budget: int = BUDGET,
    require_full_cap: bool = True,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Run the frozen P5 matrix and assert its exact charge."""
    cap = int(contract.STAGE_BUDGETS[STAGE])
    task_ids = p5_task_ids(split)
    expected = (
        len(task_ids)
        * len(contract.P5_BACKENDS)
        * len(contract.P5_METHODS)
        * int(repeats)
        * int(budget)
    )
    if expected > cap:
        raise P5Error("P5 would charge %d, frozen cap is %d" % (expected, cap))
    if require_full_cap and expected != cap:
        raise P5Error("P5 would charge %d, frozen cap is %d" % (expected, cap))
    seeds = [int(value) for value in contract.MODEL_SEEDS[: int(repeats)]]
    if len(seeds) != int(repeats):
        raise P5Error("P5 needs %d model seeds" % (int(repeats),))
    by_id = {task.task_id: task for task in split["test"]}
    cells_dir = os.path.join(root_dir, "cells")
    os.makedirs(cells_dir, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    for task_id in task_ids:
        task = by_id[task_id]
        evaluate = stages.task_evaluate_fn(evaluator, ledger, STAGE, task)
        for seed in seeds:
            support, _explore = route_a.build_support_and_explore(task, int(seed))
            labels: Optional[List[float]] = None
            for backend in contract.P5_BACKENDS:
                for method in contract.P5_METHODS:
                    predictor = (
                        None
                        if method == "SOBOL"
                        else arms_mod.build_predictor(METHOD_TO_ARM[method], bundle)
                    )
                    payload = run_cell(
                        task,
                        backend,
                        method,
                        evaluate,
                        predictor=predictor,
                        support_labels=labels,
                        seed=int(seed),
                        budget=int(budget),
                    )
                    if method == "SOBOL" and labels is None:
                        labels = support_labels_from_cell(payload, support)
                    path = os.path.join(
                        cells_dir,
                        "%s__%s__%s__%d.json" % (task_id, backend, method, int(seed)),
                    )
                    _write_json(path, payload)
                    row = {
                        key: payload[key]
                        for key in (
                            "task_id",
                            "backend",
                            "method",
                            "seed",
                            "budget",
                            "status",
                            "evaluations",
                            "stagnation_restarts",
                            "valid",
                            "cache_hits",
                            "best_cl",
                            "anytime_best_cl",
                            "initial_population_kind",
                        )
                    }
                    row["cell_file"] = os.path.basename(path)
                    rows.append(row)
                    if progress is not None:
                        progress(
                            {
                                "stage": STAGE,
                                "cells_done": len(rows),
                                "cells_total": expected // int(budget),
                                "task_id": task_id,
                                "backend": backend,
                                "method": method,
                                "seed": int(seed),
                                "best_cl": row["best_cl"],
                                "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
                            }
                        )
    summary = {
        "schema": SCHEMA,
        "p5_version": P5_VERSION,
        "stage": STAGE,
        "tasks": task_ids,
        "backends": list(contract.P5_BACKENDS),
        "methods": list(contract.P5_METHODS),
        "repeats": int(repeats),
        "seeds": seeds,
        "budget": int(budget),
        "population": POPULATION,
        "expected_evaluations": expected,
        "rows": rows,
        "n_cells": len(rows),
        "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
    }
    _write_json(os.path.join(root_dir, "p5_summary.json"), summary)
    if summary["charged"] != cap:
        raise P5Error("P5 charged %d, frozen cap is %d" % (summary["charged"], cap))
    return summary