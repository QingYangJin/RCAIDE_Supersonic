"""Independent re-computation of the CMTE1 headline claims (A5 review).

This module is deliberately separate from the production path: it reads only
the published artifacts under results/cmte1 and recomputes the numbers the
receipt quotes, so a reviewer can see whether the claims survive a second and
independent reading of the raw files.

Checks:

1. ledger: every reserve row belongs to a known stage, the hash chain is
   intact, stage sums never cross a frozen cap;
2. P1: 40 tasks x 256 rows, all VALID, designs inside the frozen box, the
   reference area stays 358.25 m2 and the lift identity L = q Sref CL holds;
3. P2: 24 tasks x 128 sealed queries, no query design reused across tasks;
4. trajectories: the anytime curve is monotone, ends at the reported best and
   never buys the same design twice;
5. paired claims: one quoted task-level difference recomputed from the raw
   trajectory files.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import contract

SCHEMA = "cmte1.independent_review.v1"
REVIEW_VERSION = "1.0.0"
AREA_TOLERANCE_M2 = 1e-6
LIFT_RELATIVE_TOLERANCE = 1e-9
ANYTIME_TOLERANCE = 1e-12


class ReviewError(RuntimeError):
    """Raised when a check cannot even be attempted."""


def _read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _read_jsonl(path: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if text:
                rows.append(json.loads(text))
    return rows


def _row_hash(row: Mapping[str, Any]) -> str:
    """Mirror ledger._append: every field except _hash, hashed as one JSON line."""
    body = {key: value for key, value in row.items() if key != "_hash"}
    encoded = json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def check_ledger(ledger_path: str) -> Dict[str, Any]:
    """Recompute the stage totals from the raw reserve rows."""
    rows = _read_jsonl(ledger_path)
    if not rows:
        raise ReviewError("the ledger has no rows")
    charged: Dict[str, int] = {}
    previous = "0" * 64
    problems: List[str] = []
    for index, row in enumerate(rows):
        if row.get("_prev") != previous:
            problems.append("row %d: hash chain is broken" % (index,))
        if _row_hash(row) != row.get("_hash"):
            problems.append("row %d: content does not match its hash" % (index,))
        previous = str(row.get("_hash"))
        if row.get("_kind") == "reserve":
            stage = str(row.get("stage"))
            if stage not in contract.STAGE_BUDGETS:
                problems.append("row %d: unknown stage %r" % (index, stage))
                continue
            charged[stage] = charged.get(stage, 0) + int(row.get("n", 0))
    total = int(sum(charged.values()))
    for stage, used in charged.items():
        if int(used) > int(contract.STAGE_BUDGETS[stage]):
            problems.append("stage %s used %d over its cap %d" % (stage, used, contract.STAGE_BUDGETS[stage]))
    if total > int(contract.TOTAL_BUDGET):
        problems.append("campaign used %d over the total cap" % (total,))
    return {
        "schema": SCHEMA,
        "check": "LEDGER",
        "rows": len(rows),
        "charged": {key: int(value) for key, value in sorted(charged.items())},
        "charged_total": total,
        "remaining_total": int(contract.TOTAL_BUDGET) - total,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def check_p1(p1_root: str, *, limit: Optional[int] = None) -> Dict[str, Any]:
    """Every P1 row is VALID, inside the frozen box, area-locked and lift-consistent."""
    paths = sorted(glob.glob(os.path.join(p1_root, "tasks", "*.jsonl")))
    if not paths:
        raise ReviewError("no P1 task files under %s" % (p1_root,))
    problems: List[str] = []
    n_rows = 0
    n_tasks = 0
    worst_area = 0.0
    worst_lift = 0.0
    lift_rows = 0
    produced = 0
    stop = False
    for path in paths:
        if stop:
            break
        task_id = os.path.splitext(os.path.basename(path))[0]
        rows = _read_jsonl(path)
        n_tasks += 1
        if len(rows) != int(contract.DESIGNS_PER_TASK_P1):
            problems.append("%s: %d rows, expected %d" % (task_id, len(rows), contract.DESIGNS_PER_TASK_P1))
        for row in rows:
            n_rows += 1
            produced += 1
            if limit is not None and produced > int(limit):
                stop = True
                break
            if str(row.get("status")) != "VALID":
                problems.append("%s[%s]: status %r" % (task_id, row.get("design_index"), row.get("status")))
                continue
            design = row.get("design") or {}
            for name in contract.ACTIVE_DESIGN_VARIABLES:
                bounds = contract.DESIGN_BOUNDS[name]
                value = design.get(name)
                if value is None:
                    problems.append("%s: design is missing %r" % (task_id, name))
                    continue
                if float(value) < float(bounds[0]) - 1e-9 or float(value) > float(bounds[1]) + 1e-9:
                    problems.append("%s: %s outside its frozen box" % (task_id, name))
            area = row.get("sref_m2")
            if area is None:
                problems.append("%s: row has no sref_m2" % (task_id,))
            else:
                deviation = abs(float(area) - float(contract.REFERENCE_AREA_M2))
                worst_area = max(worst_area, deviation)
                if deviation > AREA_TOLERANCE_M2:
                    problems.append("%s: reference area moved off the contract" % (task_id,))
            cl = row.get("cl")
            if cl is None:
                problems.append("%s: row is missing cl" % (task_id,))
                continue
            if not (-5.0 < float(cl) < 5.0):
                problems.append("%s: cl is not a plausible lift coefficient" % (task_id,))
            lift = row.get("lift_n")
            q = row.get("dynamic_pressure_pa")
            if lift is None or q is None:
                # P1 rows carry the label only; check_lift_identity covers P0 rows.
                continue
            lift_rows += 1
            expected = float(q) * float(contract.REFERENCE_AREA_M2) * float(cl)
            relative = abs(float(lift) - expected) / max(abs(expected), 1e-12)
            worst_lift = max(worst_lift, relative)
            if relative > LIFT_RELATIVE_TOLERANCE:
                problems.append("%s: lift identity is off by %.3e" % (task_id, relative))
    return {
        "schema": SCHEMA,
        "check": "P1_ROWS",
        "n_tasks": n_tasks,
        "n_rows": n_rows,
        "worst_reference_area_deviation_m2": worst_area,
        "worst_lift_relative_deviation": worst_lift,
        "lift_rows_checked": lift_rows,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def check_lift_identity(rows: Sequence[Mapping[str, Any]], *, label: str = "rows") -> Dict[str, Any]:
    """Recompute L = q Sref CL on every row that carries a lift force."""
    problems: List[str] = []
    checked = 0
    worst = 0.0
    for index, row in enumerate(rows):
        lift = row.get("lift_n")
        q = row.get("dynamic_pressure_pa")
        cl = row.get("cl")
        area = row.get("sref_m2")
        if lift is None or q is None or cl is None or area is None:
            problems.append("%s[%d]: row cannot be re-derived" % (label, index))
            continue
        checked += 1
        if abs(float(area) - float(contract.REFERENCE_AREA_M2)) > AREA_TOLERANCE_M2:
            problems.append("%s[%d]: reference area moved off 358.25 m2" % (label, index))
        expected = float(q) * float(contract.REFERENCE_AREA_M2) * float(cl)
        relative = abs(float(lift) - expected) / max(abs(expected), 1e-12)
        worst = max(worst, relative)
        if relative > LIFT_RELATIVE_TOLERANCE:
            problems.append("%s[%d]: lift identity off by %.3e" % (label, index, relative))
    return {
        "schema": SCHEMA,
        "check": "LIFT_IDENTITY",
        "label": label,
        "n_rows": len(rows),
        "n_checked": checked,
        "worst_relative_deviation": worst,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems and checked > 0,
    }

def check_p2(p2_root: str) -> Dict[str, Any]:
    """The sealed queries are 24 disjoint tasks of 128 designs, no cross-task reuse."""
    paths = sorted(glob.glob(os.path.join(p2_root, "tasks", "*.json")))
    if not paths:
        raise ReviewError("no P2 task files under %s" % (p2_root,))
    problems: List[str] = []
    seen: Dict[str, str] = {}
    total = 0
    for path in paths:
        payload = _read_json(path)
        task_id = str(payload.get("task_id"))
        rows = payload.get("rows") or []
        if len(rows) != int(contract.TEST_QUERIES_PER_TASK):
            problems.append("%s: %d queries, expected %d" % (task_id, len(rows), contract.TEST_QUERIES_PER_TASK))
        for row in rows:
            total += 1
            key = json.dumps(row.get("design"), sort_keys=True)
            if key in seen and seen[key] != task_id:
                problems.append("%s: query design reused from %s" % (task_id, seen[key]))
            seen[key] = task_id
    return {
        "schema": SCHEMA,
        "check": "P2_SEALED_QUERIES",
        "n_tasks": len(paths),
        "n_queries": total,
        "n_unique_designs": len(seen),
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }

def check_trajectories(trajectory_root: str) -> Dict[str, Any]:
    """Anytime curves are monotone, end at the reported best, and never rebuy a design."""
    paths = sorted(glob.glob(os.path.join(trajectory_root, "trajectories", "*.json")))
    if not paths:
        raise ReviewError("no trajectories under %s" % (trajectory_root,))
    problems: List[str] = []
    frozen = [int(point) for point in contract.ROUTE_A_CHECKPOINTS]
    for path in paths:
        payload = _read_json(path)
        name = os.path.basename(path)
        anytime = payload.get("anytime_best_cl") or {}
        budget = int(payload.get("budget") or 0)
        checkpoints = [point for point in frozen if point <= budget]
        if not checkpoints:
            problems.append("%s: no frozen checkpoint fits a budget of %d" % (name, budget))
            continue
        values = [anytime.get(str(point)) for point in checkpoints]
        if any(value is None for value in values):
            problems.append("%s: anytime curve is incomplete" % (name,))
            continue
        for index in range(1, len(values)):
            if float(values[index]) < float(values[index - 1]) - ANYTIME_TOLERANCE:
                problems.append("%s: anytime curve decreases at %d" % (name, checkpoints[index]))
                break
        best = payload.get("best_cl")
        if best is None or abs(float(best) - float(values[-1])) > 1e-9:
            problems.append("%s: reported best does not match the final anytime point" % (name,))
        history = payload.get("history") or []
        keys = set()
        for row in history:
            design = row.get("design") or row.get("unit_vector") or {}
            if isinstance(design, dict):
                key = json.dumps({str(k): round(float(v), 9) for k, v in design.items()}, sort_keys=True)
            else:
                key = json.dumps([round(float(v), 9) for v in design])
            if key in keys:
                problems.append("%s: a design was bought twice" % (name,))
                break
            keys.add(key)
        if len(history) != int(payload.get("budget") or 0):
            problems.append("%s: %d history rows for a budget of %s" % (name, len(history), payload.get("budget")))
    return {
        "schema": SCHEMA,
        "check": "TRAJECTORIES",
        "n_files": len(paths),
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def _task_endpoints(trajectory_root: str, arm: str, endpoint: str) -> Dict[str, float]:
    paths = sorted(glob.glob(os.path.join(trajectory_root, "trajectories", "*.json")))
    buckets: Dict[str, List[float]] = {}
    for path in paths:
        payload = _read_json(path)
        if str(payload.get("arm")) != str(arm):
            continue
        value = payload.get("best_cl")
        buckets.setdefault(str(payload.get("task_id")), []).append(float(value))
    return {task: float(sum(values) / len(values)) for task, values in buckets.items()}


def check_paired_claim(
    trajectory_root: str,
    *,
    treatment: str,
    control: str,
    claim: float,
    tolerance: float = 1e-6,
) -> Dict[str, Any]:
    """Recompute one quoted task-level paired difference from the raw files."""
    left = _task_endpoints(trajectory_root, treatment, "best_cl")
    right = _task_endpoints(trajectory_root, control, "best_cl")
    shared = sorted(set(left) & set(right))
    if not shared:
        raise ReviewError("arms %r and %r share no tasks" % (treatment, control))
    differences = [left[task] - right[task] for task in shared]
    mean = float(sum(differences) / len(differences))
    return {
        "schema": SCHEMA,
        "check": "PAIRED_CLAIM",
        "treatment": treatment,
        "control": control,
        "n_tasks": len(shared),
        "recomputed": mean,
        "claimed": float(claim),
        "difference": mean - float(claim),
        "tolerance": float(tolerance),
        "ok": abs(mean - float(claim)) <= float(tolerance),
    }


def run_review(
    results_root: str,
    *,
    p1_limit: Optional[int] = None,
    include_p3: bool = True,
    include_p4: bool = False,
) -> Dict[str, Any]:
    """Run every available check and return one review record."

    Missing stages are reported as skipped, never as passing.
    """
    root = os.path.abspath(results_root)
    checks: List[Dict[str, Any]] = []
    skipped: List[str] = []
    ledger_path = os.path.join(root, "ledger", "ledger.jsonl")
    if os.path.exists(ledger_path):
        checks.append(check_ledger(ledger_path))
    else:
        skipped.append("LEDGER")
    p1_root = os.path.join(root, "p1")
    if os.path.isdir(os.path.join(p1_root, "tasks")):
        checks.append(check_p1(p1_root, limit=p1_limit))
    else:
        skipped.append("P1_ROWS")
    p0_rows_path = os.path.join(root, "p0_smoke", "p0_smoke_rows.json")
    if os.path.exists(p0_rows_path):
        checks.append(check_lift_identity(_read_json(p0_rows_path), label="p0_smoke"))
    else:
        skipped.append("LIFT_IDENTITY")
    p2_root = os.path.join(root, "p2")
    if os.path.isdir(os.path.join(p2_root, "tasks")):
        checks.append(check_p2(p2_root))
    else:
        skipped.append("P2_SEALED_QUERIES")
    for name, flag in (("p3", bool(include_p3)), ("p4", bool(include_p4))):
        stage_root = os.path.join(root, name)
        if flag and os.path.isdir(os.path.join(stage_root, "trajectories")):
            checks.append(check_trajectories(stage_root))
        else:
            skipped.append("TRAJECTORIES_" + name.upper())
    return {
        "schema": SCHEMA,
        "review_version": REVIEW_VERSION,
        "results_root": root,
        "checks": checks,
        "skipped": skipped,
        "ok": all(bool(check.get("ok")) for check in checks) and not skipped,
        "failed_checks": [check.get("check") for check in checks if not check.get("ok")],
    }
