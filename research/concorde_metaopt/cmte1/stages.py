"""Stage runners for P2 (sealed test queries), P3 (val selection), P4 (main).

Each runner charges the ledger through the *evaluator* only; the number of
charged attempts is asserted against the frozen stage cap from contract.py so a
runner cannot quietly overspend or underspend its stage.

P2  : 24 test tasks x 128 sealed query designs            = 3,072
P3  : 8 val tasks x 7 arms x 2 seeds x 32 evaluations      = 3,584
P4  : 24 test tasks x 7 arms x 5 seeds x 64 evaluations    = 53,760
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import arms as arms_mod
from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import p1_data
from research.concorde_metaopt.cmte1 import route_a
from research.concorde_metaopt.cmte1 import tasks as task_mod

SCHEMA = "cmte1.stages.v1"
STAGES_VERSION = "1.0.0"
P2_QUERIES_PER_TASK = contract.TEST_QUERIES_PER_TASK
P3_SEEDS: Tuple[int, ...] = (int(contract.MODEL_SEEDS[0]), int(contract.MODEL_SEEDS[1]))
P3_BUDGET = 32
P4_BUDGET = int(contract.ROUTE_A_BUDGET)


class StageError(RuntimeError):
    """Raised when a stage runner is about to break its frozen budget."""


def task_evaluate_fn(
    evaluator: Any, ledger: Any, stage: str, task: Any, *, use_cache: bool = True
) -> Callable[[Mapping[str, float]], Dict[str, Any]]:
    """Bind one task condition to the fixed-alpha evaluator and the ledger stage."""

    def _evaluate(design: Mapping[str, float]) -> Dict[str, Any]:
        return evaluator.evaluate(
            design,
            alpha_deg=float(task.alpha_deg),
            fixed_spanwise_twist_deg=float(task.fixed_spanwise_twist_deg),
            task_id=task.task_id,
            purpose="search",
            ledger=ledger,
            stage=stage,
            use_cache=bool(use_cache),
        )

    return _evaluate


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


def sealed_query_designs(
    task: Any, *, count: int = P2_QUERIES_PER_TASK, base_seed: int = 20261129
) -> List[Dict[str, float]]:
    """The pre-registered test query lattice of one test task.

    The seed derives from the task fingerprint, so the lattice is a deterministic
    function of the frozen task identity and cannot be re-drawn after seeing a
    score.  It is deliberately disjoint from the P1 lattice: those designs belong
    to source/val tasks, and no test design is ever part of a training set.
    """
    seed = base_seed + int(task_mod.task_fingerprint(task)[:6], 16) % 100000
    return task_mod.sample_designs(int(count), seed=seed, method="lhs")


def run_p2(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    *,
    count: int = P2_QUERIES_PER_TASK,
    require_full_cap: bool = True,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Evaluate and seal the 128 query designs of every test task."""
    stage = "P2"
    cap = int(contract.STAGE_BUDGETS[stage])
    expected = len(split["test"]) * int(count)
    if expected > cap:
        raise StageError("P2 would charge %d, frozen cap is %d" % (expected, cap))
    if require_full_cap and expected != cap:
        raise StageError("P2 would charge %d, frozen cap is %d" % (expected, cap))
    os.makedirs(root_dir, exist_ok=True)
    tasks_out: List[Dict[str, Any]] = []
    rows_total = 0
    for task in split["test"]:
        designs = sealed_query_designs(task, count=count)
        evaluate = task_evaluate_fn(evaluator, ledger, stage, task)
        rows: List[Dict[str, Any]] = []
        for index, design in enumerate(designs):
            record = evaluate(design)
            rows.append(
                {
                    "task_id": task.task_id,
                    "query_index": index,
                    "design": dict(record.get("design") or design),
                    "feature": list(task_mod.design_feature(design)),
                    "alpha_deg": float(task.alpha_deg),
                    "fixed_spanwise_twist_deg": float(task.fixed_spanwise_twist_deg),
                    "cl": record.get("cl"),
                    "objective": record.get("objective"),
                    "status": record.get("status"),
                    "design_key": record.get("design_key"),
                }
            )
        path = os.path.join(root_dir, "tasks", "%s.json" % task.task_id)
        digest = _write_json(
            path,
            {
                "schema": SCHEMA,
                "stage": stage,
                "task_id": task.task_id,
                "task_fingerprint": task_mod.task_fingerprint(task),
                "stratum": task.stratum,
                "count": len(rows),
                "rows": rows,
            },
        )
        valid = sum(1 for row in rows if row["status"] == "VALID")
        rows_total += len(rows)
        tasks_out.append(
            {
                "task_id": task.task_id,
                "stratum": task.stratum,
                "rows": len(rows),
                "valid": valid,
                "sha256": digest,
            }
        )
        if progress is not None:
            progress(
                {
                    "stage": stage,
                    "task_id": task.task_id,
                    "rows_total": rows_total,
                    "valid": valid,
                    "cap": cap,
                }
            )
    summary = {
        "schema": SCHEMA,
        "stage": stage,
        "tasks": tasks_out,
        "rows_total": rows_total,
        "n_tasks": len(tasks_out),
        "charged": int(ledger.per_stage_charged.get(stage, 0)),
    }
    summary["summary_sha256"] = _write_json(
        os.path.join(root_dir, "p2_summary.json"), summary
    )
    if require_full_cap and rows_total != cap:
        raise StageError("P2 wrote %d rows, cap is %d" % (rows_total, cap))
    return summary


def _trajectory_rows(result: Mapping[str, Any]) -> Dict[str, Any]:
    history = result.get("history") or []
    n_valid = sum(1 for row in history if row.get("status") == "VALID")
    return {
        "task_id": result["task_id"],
        "arm": result["arm"],
        "seed": result["seed"],
        "budget": result["budget"],
        "best_cl": result["best_cl"],
        "anytime_best_cl": result["anytime_best_cl"],
        "n_valid": int(n_valid),
        "n_failed": int(len(history) - n_valid),
        "wall_seconds": result["wall_seconds"],
        "initial_guided_kind": ((result.get("initial") or {}).get("guided_kind")),
        "termination_reason": result.get("termination_reason"),
    }


def run_arm_matrix(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    bundle: Any,
    *,
    stage: str,
    split_name: str,
    seeds: Sequence[int],
    budget: int,
    arms: Sequence[str] = contract.ROUTE_A_ARMS,
    require_full_cap: bool = True,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Run the full (task x arm x seed) trajectory matrix of one stage."""
    cap = int(contract.STAGE_BUDGETS[stage])
    expected = len(split[split_name]) * len(arms) * len(seeds) * int(budget)
    if expected > cap:
        raise StageError(
            "%s would charge %d, frozen cap is %d" % (stage, expected, cap)
        )
    if require_full_cap and expected != cap:
        raise StageError(
            "%s would charge %d, frozen cap is %d" % (stage, expected, cap)
        )
    os.makedirs(root_dir, exist_ok=True)
    rows: List[Dict[str, Any]] = []
    trajectory_dir = os.path.join(root_dir, "trajectories")
    os.makedirs(trajectory_dir, exist_ok=True)
    done = 0
    for task in split[split_name]:
        evaluate = task_evaluate_fn(evaluator, ledger, stage, task)
        for arm in arms:
            for seed in seeds:
                predictor = arms_mod.build_predictor(arm, bundle)
                trajectory = route_a.run_trajectory(
                    arm,
                    task,
                    evaluate,
                    predictor=predictor,
                    seed=int(seed),
                    budget=int(budget),
                )
                payload = trajectory.to_dict()
                payload["schema"] = SCHEMA
                payload["stage"] = stage
                payload["split"] = split_name
                payload["predictor"] = None if predictor is None else predictor.info()
                path = os.path.join(
                    trajectory_dir, "%s__%s__%d.json" % (task.task_id, arm, int(seed))
                )
                _write_json(path, payload)
                rows.append(_trajectory_rows(trajectory.to_dict()))
                done += 1
                if progress is not None:
                    progress(
                        {
                            "stage": stage,
                            "done": done,
                            "total": len(split[split_name]) * len(arms) * len(seeds),
                            "task_id": task.task_id,
                            "arm": arm,
                            "seed": int(seed),
                            "best_cl": trajectory.best_cl(),
                            "charged": int(ledger.per_stage_charged.get(stage, 0)),
                        }
                    )
    summary = {
        "schema": SCHEMA,
        "stage": stage,
        "split": split_name,
        "budget": int(budget),
        "seeds": [int(value) for value in seeds],
        "arms": list(arms),
        "rows": rows,
        "n_trajectories": len(rows),
        "charged": int(ledger.per_stage_charged.get(stage, 0)),
    }
    summary["summary_sha256"] = _write_json(
        os.path.join(root_dir, "%s_summary.json" % stage.lower()), summary
    )
    charged = int(ledger.per_stage_charged.get(stage, 0))
    if require_full_cap and charged != cap:
        raise StageError("%s charged %d, frozen cap is %d" % (stage, charged, cap))
    return summary


def make_stage_progress(stage: str):
    """Small stdout reporter used by the CLI scripts."""

    def _report(payload: Mapping[str, Any]) -> None:
        print("[%s] %s" % (stage, json.dumps(dict(payload), sort_keys=True)), flush=True)

    return _report