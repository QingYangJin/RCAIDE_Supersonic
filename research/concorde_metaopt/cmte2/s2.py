"""S2: seal the 128 query designs of every new CMTE#2 test task.

Issue #18 §1 requires 24 *new* physical condition pairs (8 in-domain, 8 near
offset, 8 far offset) and 128 new sealed query designs per task.  The CMTE#1
test set is already unblinded, so it must never be reused here: this module
only ever touches the ``tst2_*`` tasks produced by :mod:`cmte2.split`.

S2 is the first stage of the campaign that spends aerodynamic budget.  Its
frozen cap is 3,072 = 24 tasks x 128 queries and the runner refuses to run if
the split or the count would charge a different number.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from research.concorde_metaopt.cmte1 import tasks as task_mod
from research.concorde_metaopt.cmte2 import contract
from research.concorde_metaopt.cmte2 import split as split_mod

SCHEMA = "cmte2.s2.v1"
S2_VERSION = "1.0.0"
QUERIES_PER_TASK = int(contract.TEST_QUERIES_PER_TASK)
STAGE = "S2"


class S2Error(RuntimeError):
    """Raised when the sealed-query stage would break its frozen budget."""


def _design_key(design: Mapping[str, float]) -> str:
    """Stable 16-hex identity of the four active variables (dedupe only).

    The evaluator emits its own ``design_key`` on every record; this helper
    exists so the lattice can be checked for accidental repeats *before* the
    labels are bought.
    """
    values = [float(design[name]) for name in contract.ACTIVE_DESIGN_VARIABLES]
    payload = "|".join("%.12g" % value for value in values)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def sealed_query_designs(
    task: Any, *, count: int = QUERIES_PER_TASK, base_seed: int = contract.CMTE2_SPLIT_SEED
) -> List[Dict[str, float]]:
    """The pre-registered S2 query lattice of one *new* test task.

    The seed is a deterministic function of the frozen task identity through
    its fingerprint, so the lattice cannot be redrawn after a score is seen.
    ``base_seed`` is the CMTE#2 split seed (not the CMTE#1 one) so the new
    lattice is independent of every CMTE#1 lattice by construction.
    """
    seed = int(base_seed) + int(task_mod.task_fingerprint(task)[:6], 16) % 100000
    return task_mod.sample_designs(int(count), seed=seed, method="lhs")


def task_evaluate_fn(
    evaluator: Any, ledger: Any, task: Any, *, stage: str = STAGE, use_cache: bool = True
) -> Callable[[Mapping[str, float]], Dict[str, Any]]:
    """Bind one task condition to the fixed-alpha evaluator and the S2 stage."""

    def _evaluate(design: Mapping[str, float]) -> Dict[str, Any]:
        return evaluator.evaluate(
            design,
            alpha_deg=float(task.alpha_deg),
            fixed_spanwise_twist_deg=float(task.fixed_spanwise_twist_deg),
            task_id=task.task_id,
            purpose="sealed_query",
            ledger=ledger,
            stage=stage,
            use_cache=bool(use_cache),
        )

    return _evaluate


def _write_json(path: str, payload: Mapping[str, Any]) -> str:
    """Write one JSON document deterministically and return its sha256."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    text = json.dumps(dict(payload), indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    return hashlib.sha256((text + "\n").encode("utf-8")).hexdigest()


def run_s2(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluator: Any,
    *,
    count: int = QUERIES_PER_TASK,
    require_full_cap: bool = True,
    progress: Optional[Callable[[Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Evaluate and seal the 128 query designs of every new test task."""
    cap = int(contract.STAGE_BUDGETS[STAGE])
    test_tasks = list(split["test"])
    for task in test_tasks:
        if not str(task.task_id).startswith("tst2_"):
            raise S2Error(
                "S2 refuses to seal a reused (already unblinded) test task: %r" % task.task_id
            )
    expected = len(test_tasks) * int(count)
    if expected > cap:
        raise S2Error("S2 would charge %d, frozen cap is %d" % (expected, cap))
    if require_full_cap and expected != cap:
        raise S2Error("S2 would charge %d, frozen cap is %d" % (expected, cap))
    if int(ledger.remaining(STAGE)) < expected:
        raise S2Error("S2 has only %d left, needs %d" % (ledger.remaining(STAGE), expected))
    os.makedirs(root_dir, exist_ok=True)
    tasks_out: List[Dict[str, Any]] = []
    rows_total = 0
    valid_total = 0
    cl_values: List[float] = []
    seen_design_keys: Dict[str, str] = {}
    reused_design_keys: List[Dict[str, str]] = []
    for task in test_tasks:
        designs = sealed_query_designs(task, count=count)
        keys = [_design_key(design) for design in designs]
        if len(set(keys)) != len(keys):
            raise S2Error("S2 lattice of %s repeats a design" % task.task_id)
        for key in keys:
            if key in seen_design_keys:
                reused_design_keys.append(
                    {"design_key": key, "task_id": task.task_id, "previous": seen_design_keys[key]}
                )
            else:
                seen_design_keys[key] = task.task_id
        evaluate = task_evaluate_fn(evaluator, ledger, task)
        rows: List[Dict[str, Any]] = []
        for index, design in enumerate(designs):
            record = evaluate(design)
            status = record.get("status")
            cl = record.get("cl")
            rows.append(
                {
                    "task_id": task.task_id,
                    "query_index": int(index),
                    "design": dict(record.get("design") or design),
                    "feature": [float(value) for value in task_mod.design_feature(design)],
                    "alpha_deg": float(task.alpha_deg),
                    "fixed_spanwise_twist_deg": float(task.fixed_spanwise_twist_deg),
                    "cl": None if cl is None else float(cl),
                    "objective": record.get("objective"),
                    "status": status,
                    "design_key": record.get("design_key"),
                    "cached": bool(record.get("cached", False)),
                }
            )
            if status == contract.STATUS_VALID and cl is not None:
                valid_total += 1
                cl_values.append(float(cl))
        path = os.path.join(root_dir, "tasks", "%s.json" % task.task_id)
        digest = _write_json(
            path,
            {
                "schema": SCHEMA,
                "stage": STAGE,
                "task_id": task.task_id,
                "task_fingerprint": task_mod.task_fingerprint(task),
                "stratum": task.stratum,
                "alpha_deg": float(task.alpha_deg),
                "fixed_spanwise_twist_deg": float(task.fixed_spanwise_twist_deg),
                "count": len(rows),
                "rows": rows,
            },
        )
        rows_total += len(rows)
        valid = sum(1 for row in rows if row["status"] == contract.STATUS_VALID)
        tasks_out.append(
            {
                "task_id": task.task_id,
                "stratum": task.stratum,
                "alpha_deg": float(task.alpha_deg),
                "fixed_spanwise_twist_deg": float(task.fixed_spanwise_twist_deg),
                "rows": len(rows),
                "valid": int(valid),
                "sha256": digest,
            }
        )
        if progress is not None:
            progress(
                {
                    "stage": STAGE,
                    "task_id": task.task_id,
                    "stratum": task.stratum,
                    "rows": len(rows),
                    "valid": int(valid),
                    "rows_total": rows_total,
                    "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
                    "cap": cap,
                }
            )
    summary: Dict[str, Any] = {
        "schema": SCHEMA,
        "s2_version": S2_VERSION,
        "stage": STAGE,
        "split_fingerprint": split_mod.split_fingerprint(split),
        "queries_per_task": int(count),
        "n_tasks": len(tasks_out),
        "rows_total": rows_total,
        "n_valid": int(valid_total),
        "n_failed": int(rows_total - valid_total),
        "reused_design_keys": reused_design_keys[:50],
        "n_reused_design_keys": len(reused_design_keys),
        "cl_min": min(cl_values) if cl_values else None,
        "cl_max": max(cl_values) if cl_values else None,
        "tasks": tasks_out,
        "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
        "ledger_consistency": ledger.assert_consistent(),
    }
    summary["summary_sha256"] = _write_json(os.path.join(root_dir, "s2_summary.json"), summary)
    charged = int(ledger.per_stage_charged.get(STAGE, 0))
    if require_full_cap and charged != cap:
        raise S2Error("S2 charged %d, frozen cap is %d" % (charged, cap))
    if require_full_cap and rows_total != cap:
        raise S2Error("S2 wrote %d rows, cap is %d" % (rows_total, cap))
    return summary


def make_progress() -> Callable[[Dict[str, Any]], None]:
    """Small stdout reporter used by the CLI script."""

    def _report(payload: Mapping[str, Any]) -> None:
        print("[S2] %s" % json.dumps(dict(payload), sort_keys=True), flush=True)

    return _report
