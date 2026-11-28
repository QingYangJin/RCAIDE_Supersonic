"""CMTE1 R stage: pre-registered repair, replication and gap-fill batches.

R is a capped reserve, not a target.  Every withdrawal carries a written
reason and an independent review note, and any allowance that is not spent
is reported as unused instead of being quietly burned to look complete.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from . import arms as arms_mod
from . import contract
from . import r_stage as r_stage_mod
from . import route_a
from . import tasks as task_mod

SCHEMA = "cmte1.r_plan.v1"
R_PLAN_VERSION = "1.0.0"
STAGE = "R"

# Purpose keys registered in r_stage.R_PURPOSES; repeated here so that the plan
# module never has to reach into the withdrawal book internals.
PURPOSE_FAILED_ATTEMPT_REPLACEMENT = "FAILED_ATTEMPT_REPLACEMENT"
PURPOSE_MECHANISM_DEVELOPMENT = "MECHANISM_DEVELOPMENT"
PURPOSE_NUMERIC_REPAIR_REVERIFICATION = "NUMERIC_REPAIR_REVERIFICATION"
PURPOSE_P1_GAP_FILL = "P1_GAP_FILL"

for _purpose in (
    PURPOSE_FAILED_ATTEMPT_REPLACEMENT,
    PURPOSE_MECHANISM_DEVELOPMENT,
    PURPOSE_NUMERIC_REPAIR_REVERIFICATION,
    PURPOSE_P1_GAP_FILL,
):
    if _purpose not in r_stage_mod.R_PURPOSES:
        raise RuntimeError("R purpose %r is not registered in r_stage" % (_purpose,))

# Third lattice used only for the numeric-repair re-verification batch.
THIRD_LATTICE = (24, 12)

# Replication of the CMTE-vs-COND_JT tie at seeds outside the frozen five.
REPLICATION_SEEDS = (131, 137)
REPLICATION_BUDGET = 32
REPLICATION_TASKS = 8
REPLICATION_ARMS = (contract.ARM_COND_JT, contract.ARM_CMTE)

# Gap-fill lattice around the best P1 designs of each source task.
GAP_FILL_PER_TASK = 25
GAP_FILL_RADIUS = 0.05
GAP_FILL_TOP = 5


class RPlanError(RuntimeError):
    """Raised when an R batch is built or run out of order."""


def third_lattice_requests(
    p7_summary_path: str, split: Mapping[str, Sequence[Any]]
) -> List[Dict[str, Any]]:
    """One re-verification request per (test task, arm-best configuration)."""
    if not os.path.exists(p7_summary_path):
        raise RPlanError("P7 summary missing: %s" % p7_summary_path)
    with open(p7_summary_path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    arm_best = payload.get("arm_best")
    if not isinstance(arm_best, dict) or not arm_best:
        raise RPlanError("P7 summary carries no arm_best map")
    requests: List[Dict[str, Any]] = []
    for task in split["test"]:
        entries = arm_best.get(task.task_id)
        if not entries:
            raise RPlanError("P7 summary has no arm set for %s" % task.task_id)
        for entry in entries:
            requests.append(
                {
                    "tag": "%s|%s" % (task.task_id, entry.get("arm")),
                    "task_id": task.task_id,
                    "design": dict(entry["design"]),
                    "alpha_deg": float(task.alpha_deg),
                    "fixed_spanwise_twist_deg": float(task.fixed_spanwise_twist_deg),
                }
            )
    return requests


def replication_cells(
    split: Mapping[str, Sequence[Any]],
    *,
    seeds: Sequence[int] = REPLICATION_SEEDS,
    arms: Sequence[str] = REPLICATION_ARMS,
    budget: int = REPLICATION_BUDGET,
    n_tasks: int = REPLICATION_TASKS,
) -> List[Dict[str, Any]]:
    """Frozen list of (task, arm, seed) replication cells."""
    tasks = list(split["test"])[: int(n_tasks)]
    if len(tasks) != int(n_tasks):
        raise RPlanError("replication needs %d test tasks, got %d" % (n_tasks, len(tasks)))
    cells = []
    for task in tasks:
        for arm in arms:
            for seed in seeds:
                cells.append(
                    {
                        "task": task,
                        "arm": str(arm),
                        "seed": int(seed),
                        "budget": int(budget),
                    }
                )
    return cells


def gap_fill_designs(
    task: Any,
    designs: Sequence[Mapping[str, float]],
    labels: Sequence[float],
    *,
    count: int = GAP_FILL_PER_TASK,
    seed: int = 20261129,
) -> List[Dict[str, float]]:
    """Deterministic designs clustered around the best observed P1 designs."""
    values = np.asarray(list(labels), dtype=float).reshape(-1)
    features = np.asarray([task_mod.design_feature(d) for d in designs], dtype=float)
    if values.size != features.shape[0]:
        raise RPlanError("gap fill needs one label per design")
    order = np.argsort(-values)[: min(GAP_FILL_TOP, values.size)]
    if order.size == 0:
        raise RPlanError("gap fill needs at least one labelled design")
    tag = int(task_mod.task_fingerprint(task)[:6], 16) % 100000
    rng = np.random.default_rng(int(seed) + tag)
    seen = set()
    out: List[Dict[str, float]] = [];
    guard = 0
    while len(out) < int(count) and guard < 50 * int(count):
        guard += 1
        centre = features[int(order[len(out) % order.size])]
        candidate = np.clip(centre + rng.uniform(-GAP_FILL_RADIUS, GAP_FILL_RADIUS, size=4), 0.0, 1.0)
        key = tuple(round(float(v), 9) for v in candidate)
        if key in seen:
            continue
        seen.add(key)
        out.append(task_mod.design_from_feature(candidate))
    if len(out) != int(count):
        raise RPlanError("gap fill could not build %d unique designs" % count)
    return out


def _bind(evaluator: Any, ledger: Any, task: Any, purpose: str):
    """Bind a task condition onto the fixed-alpha evaluator."""

    def _call(design: Mapping[str, float]) -> Dict[str, Any]:
        return evaluator.evaluate(
            design,
            alpha_deg=float(task.alpha_deg),
            fixed_spanwise_twist_deg=float(task.fixed_spanwise_twist_deg),
            task_id=task.task_id,
            purpose=purpose,
            ledger=ledger,
            stage=STAGE,
            use_cache=True,
        )

    return _call


def _bind_three_arg(evaluator: Any, ledger: Any, task_id: str):
    """Adapter for r_stage.run_repair_batch, which passes alpha and twist."""

    def _call(design, alpha_deg, twist_deg) -> Dict[str, Any]:
        return evaluator.evaluate(
            design,
            alpha_deg=float(alpha_deg),
            fixed_spanwise_twist_deg=float(twist_deg),
            task_id=task_id,
            purpose="r_repair",
            ledger=ledger,
            stage=STAGE,
            use_cache=False,
        )

    return _call


def _write_json(path: str, payload: Any) -> str:
    import hashlib

    os.makedirs(os.path.dirname(path), exist_ok=True)
    body = json.dumps(payload, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256(body.encode("utf-8")).hexdigest()

def run_third_lattice_batch(
    evaluator: Any,
    ledger: Any,
    requests: Sequence[Mapping[str, Any]],
    *,
    root_dir: str,
) -> List[Dict[str, Any]]:
    """Re-solve every arm-best configuration on the third lattice.

    No ledger withdrawal happens here: the caller must have booked the
    batch through r_stage.WithdrawalBook first so that the spend is
    authorised before any solver time is spent.
    """
    rows: List[Dict[str, Any]] = []
    for index, request in enumerate(requests):
        record = evaluator.evaluate(
            dict(request["design"]),
            alpha_deg=float(request["alpha_deg"]),
            fixed_spanwise_twist_deg=float(request["fixed_spanwise_twist_deg"]),
            task_id=str(request.get("task_id") or "unset"),
            purpose="r_third_lattice",
            ledger=ledger,
            stage=STAGE,
            use_cache=False,
        )
        row = {
            "schema": r_stage_mod.ROW_SCHEMA,
            "purpose": PURPOSE_NUMERIC_REPAIR_REVERIFICATION,
            "tag": str(request.get("tag") or ""),
            "task_id": str(request.get("task_id") or "unset"),
            "design": dict(request["design"]),
            "alpha_deg": float(request["alpha_deg"]),
            "fixed_spanwise_twist_deg": float(request["fixed_spanwise_twist_deg"]),
            "status": record.get("status"),
            "cl": record.get("cl"),
            "record": record,
        }
        path = os.path.join(root_dir, "rows", "third_lattice_%03d.json" % index)
        _write_json(path, row)
        row["path"] = path
        rows.append(row)
    return rows


def run_replication(
    cells: Sequence[Mapping[str, Any]],
    bundle: Any,
    evaluator: Any,
    ledger: Any,
    *,
    root_dir: str,
    progress: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Re-run the CMTE-versus-JT contrast at seeds outside the frozen five."""
    out: List[Dict[str, Any]] = []
    for index, cell in enumerate(cells):
        task = cell["task"]
        arm = str(cell["arm"])
        seed = int(cell["seed"])
        budget = int(cell["budget"])
        predictor = arms_mod.build_predictor(arm, bundle)
        trajectory = route_a.run_trajectory(
            arm,
            task,
            _bind(evaluator, ledger, task, "r_replication"),
            predictor=predictor,
            seed=seed,
            budget=budget,
        )
        if len(trajectory.history) != budget:
            raise RPlanError(
                "replication cell %s/%s/%d spent %d, frozen %d"
                % (task.task_id, arm, seed, len(trajectory.history), budget)
            )
        payload = trajectory.to_dict()
        payload["schema"] = SCHEMA
        payload["r_plan_version"] = R_PLAN_VERSION
        payload["stage"] = STAGE
        payload["purpose"] = PURPOSE_MECHANISM_DEVELOPMENT
        path = os.path.join(
            root_dir, "replication", "%s__%s__%d.json" % (task.task_id, arm, seed)
        )
        _write_json(path, payload)
        out.append(
            {
                "task_id": task.task_id,
                "arm": arm,
                "seed": seed,
                "budget": budget,
                "best_cl": trajectory.best_cl(),
                "anytime": trajectory.anytime(),
                "n_valid": sum(1 for row in trajectory.history if row.get("status") == "VALID"),
                "n_failed": sum(1 for row in trajectory.history if row.get("status") != "VALID"),
                "path": path,
            }
        )
        if progress is not None:
            progress(
                {
                    "stage": STAGE,
                    "batch": "replication",
                    "done": index + 1,
                    "total": len(cells),
                    "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
                }
            )
    return out


def run_gap_fill(
    corpus: Any,
    evaluator: Any,
    ledger: Any,
    *,
    root_dir: str,
    task_ids: Optional[Sequence[str]] = None,
    progress: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Buy a local refinement around each source-task best P1 design."""
    ids = list(task_ids) if task_ids is not None else list(corpus.task_designs)
    rows: List[Dict[str, Any]] = []
    for index, task_id in enumerate(ids):
        task = corpus.tasks[task_id]
        designs = gap_fill_designs(
            task, corpus.task_designs[task_id], corpus.task_labels[task_id]
        )
        for design in designs:
            record = evaluator.evaluate(
                design,
                alpha_deg=float(task.alpha_deg),
                fixed_spanwise_twist_deg=float(task.fixed_spanwise_twist_deg),
                task_id=task_id,
                purpose="r_gap_fill",
                ledger=ledger,
                stage=STAGE,
                use_cache=False,
            )
            rows.append(
                {
                    "schema": r_stage_mod.ROW_SCHEMA,
                    "purpose": PURPOSE_P1_GAP_FILL,
                    "tag": task_id,
                    "task_id": task_id,
                    "design": dict(design),
                    "alpha_deg": float(task.alpha_deg),
                    "fixed_spanwise_twist_deg": float(task.fixed_spanwise_twist_deg),
                    "status": record.get("status"),
                    "cl": record.get("cl"),
                    "record": record,
                }
            )
        if progress is not None:
            progress(
                {
                    "stage": STAGE,
                    "batch": "gap_fill",
                    "done": index + 1,
                    "total": len(ids),
                    "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
                }
            )
    path = os.path.join(root_dir, "gap_fill_rows.json")
    _write_json(path, rows)
    return rows


def summarise_replication(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Arm-level summaries of the replicated cells."""
    if not rows:
        return {"schema": SCHEMA, "n_rows": 0, "by_arm": {}}
    buckets: Dict[str, List[float]] = {}
    for row in rows:
        buckets.setdefault(str(row["arm"]), []).append(float(row["best_cl"]))
    summary: Dict[str, Any] = {"schema": SCHEMA, "n_rows": len(rows), "by_arm": {}}
    for arm, values in buckets.items():
        array = np.asarray(values, dtype=float)
        summary["by_arm"][arm] = {
            "n_cells": int(array.size),
            "mean_best_cl": float(array.mean()),
            "min_best_cl": float(array.min()),
            "max_best_cl": float(array.max()),
        }
    return summary


def summarise_gap_fill(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    if not rows:
        return {"schema": SCHEMA, "n_rows": 0, "n_valid": 0, "best_cl": None}
    cl = [float(row["cl"]) for row in rows if row.get("cl") is not None]
    return {
        "schema": SCHEMA,
        "n_rows": len(rows),
        "n_valid": len(cl),
        "best_cl": float(max(cl)) if cl else None,
    }


def write_plan(
    path: str,
    *,
    third_lattice_requests: Sequence[Mapping[str, Any]],
    replication_cells: Sequence[Mapping[str, Any]],
    gap_fill_tasks: Sequence[str],
) -> str:
    """Freeze the R plan before any R budget is spent."""
    replication_evaluations = 0
    if replication_cells:
        replication_evaluations = len(replication_cells) * int(replication_cells[0]["budget"])
    payload = {
        "schema": SCHEMA,
        "r_plan_version": R_PLAN_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "issue_number": contract.ISSUE_NUMBER,
        "base_commit": contract.BASE_SHA,
        "third_lattice": list(THIRD_LATTICE),
        "batches": [
            {
                "purpose": PURPOSE_NUMERIC_REPAIR_REVERIFICATION,
                "count": len(third_lattice_requests),
                "description": "arm-best configurations re-solved on a third lattice",
            },
            {
                "purpose": PURPOSE_MECHANISM_DEVELOPMENT,
                "count": replication_evaluations,
                "description": "CMTE-versus-JT replication at seeds outside the frozen five",
                "seeds": list(REPLICATION_SEEDS),
            },
            {
                "purpose": PURPOSE_P1_GAP_FILL,
                "count": len(gap_fill_tasks) * GAP_FILL_PER_TASK,
                "description": "local refinement around each source-task best P1 design",
                "tasks": list(gap_fill_tasks),
            },
        ],
    }
    return _write_json(path, payload)