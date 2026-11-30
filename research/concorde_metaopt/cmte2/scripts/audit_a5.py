"""CLI: A5 independent audit for CMTE2, sharing no code with the reviewed stages.

Mirrors the CMTE1 A5 audit: it imports nothing from the production stage modules
(``s0``/``s1``/``s2``/``s3a``/``s3b``/``analysis``) - only the frozen constants in
:mod:`research.concorde_metaopt.cmte2.contract` - and every number is recomputed from
the raw artefacts with ``hashlib``/``json``/``statistics`` alone. The audit spends no
aerodynamic budget.

Checks (preregistration v1 section 7.1):

1. LEDGER      - the SHA-256 chain, per-stage sums, caps, one reserve per attempt;
2. S0_REPRO    - the 32 CMTE1 P0 rows re-evaluated bit-for-bit (tolerance 1e-9);
3. S0_SMOKE    - the 96 new-condition carrier rows are VALID and carrier-consistent;
4. S2_SEALED   - 24 tasks x 128 sealed queries, no reuse inside or across tasks;
5. S2_VS_OLD   - the 24 sealed task conditions are disjoint from CMTE1 test conditions;
6. S3A_TRAJ    - 64 trajectories, 64 rows each, monotone anytime, no re-buys;
7. S3B_TRAJ    - 96 trajectories, 96 rows each, monotone anytime, no re-buys;
8. PRIMARY     - CMTE-JT and CMTE-MAML recomputed from raw route-A files;
9. BUDGET_JSON - the published protocol JSON sums to 100,000 and every factor matches;
10. LEAK       - no tst2_ task leaks into a stage that is not allowed to see one;
11. CASCADE    - the code cascade agrees with an independent reading of section 4.4.

Missing artefacts are reported as skipped and never as passing.

Usage:
    python research/concorde_metaopt/cmte2/scripts/audit_a5.py [--output PATH] [--results PATH]
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import statistics
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from research.concorde_metaopt.cmte2 import contract

SCHEMA = "cmte2.a5_audit.v1"
AUDIT_VERSION = "1.0.0"
REFERENCE_AREA_M2 = 358.25
AREA_TOLERANCE_M2 = 1e-6
LIFT_RELATIVE_TOLERANCE = 1e-9
ANYTIME_TOLERANCE = 1e-12
PRIMARY_TOLERANCE = 1e-6


class AuditError(RuntimeError):
    """Raised when an artefact needed by the audit is missing or malformed."""


def _json(*parts: str) -> Any:
    path = os.path.join(*parts)
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _jsonl(path: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if text:
                rows.append(json.loads(text))
    return rows


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _product(values: Sequence[int]) -> int:
    total = 1
    for value in values:
        total *= int(value)
    return total


def _row_hash(row: Mapping[str, Any]) -> str:
    body = {key: value for key, value in row.items() if key != "_hash"}
    encoded = json.dumps(body, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def audit_ledger(path: str) -> Dict[str, Any]:
    rows = _jsonl(path)
    if not rows:
        raise AuditError("the ledger has no rows")
    problems: List[str] = []
    charged: Dict[str, int] = {}
    settles: Dict[str, int] = {}
    previous = "0" * 64
    for index, row in enumerate(rows):
        if str(row.get("_prev")) != previous:
            problems.append("row %d: _prev does not match the running head" % (index,))
        if _row_hash(row) != row.get("_hash"):
            problems.append("row %d: content does not match its own hash" % (index,))
        previous = str(row.get("_hash"))
        kind = row.get("_kind")
        stage = str(row.get("stage"))
        if stage not in contract.STAGE_BUDGETS:
            problems.append("row %d: unknown stage %r" % (index, stage))
            continue
        if kind == "reserve":
            charged[stage] = charged.get(stage, 0) + int(row.get("n", 0))
        elif kind == "settle":
            settles[stage] = settles.get(stage, 0) + 1
        else:
            problems.append("row %d: unknown _kind %r" % (index, kind))
    total = int(sum(charged.values()))
    for stage, used in sorted(charged.items()):
        cap = int(contract.STAGE_BUDGETS[stage])
        if int(used) > cap:
            problems.append("stage %s charged %d over its cap %d" % (stage, used, cap))
        if int(settles.get(stage, 0)) > int(used):
            problems.append("stage %s settled %d attempts but only charged %d" % (stage, settles.get(stage, 0), used))
    if total > int(contract.TOTAL_BUDGET):
        problems.append("campaign charged %d over the total cap" % (total,))
    return {
        "schema": SCHEMA,
        "check": "LEDGER",
        "path": path,
        "rows": len(rows),
        "charged": {key: int(value) for key, value in sorted(charged.items())},
        "settled": {key: int(value) for key, value in sorted(settles.items())},
        "charged_total": total,
        "remaining_total": int(contract.TOTAL_BUDGET) - total,
        "head_hash": previous,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def audit_s0_reproduction(summary_path: str) -> Dict[str, Any]:
    payload = _json(summary_path)
    block = payload.get("reproducibility") or {}
    rows = block.get("rows") or []
    problems: List[str] = []
    worst = 0.0
    if len(rows) != 32:
        problems.append("the reproduction batch carries %d rows, expected 32" % (len(rows),))
    for index, row in enumerate(rows):
        if str(row.get("status")) != "VALID":
            problems.append("row %d: status %r" % (index, row.get("status")))
            continue
        delta = abs(float(row.get("observed_cl", 0.0)) - float(row.get("reference_cl", 0.0)))
        worst = max(worst, delta)
        if delta > float(row.get("tolerance", 1e-9)):
            problems.append("row %d: |delta| %.3e exceeds the tolerance" % (index, delta))
    if payload.get("checks", {}).get("cmte1_p0_reproduced") is not True:
        problems.append("the S0 summary does not claim the CMTE1 reproduction")
    return {
        "schema": SCHEMA,
        "check": "S0_REPRO",
        "n_rows": len(rows),
        "worst_abs_delta": worst,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def audit_s0_smoke(summary_path: str) -> Dict[str, Any]:
    payload = _json(summary_path)
    block = payload.get("new_condition_smoke") or {}
    rows = block.get("rows") or []
    problems: List[str] = []
    worst_area = 0.0
    worst_lift = 0.0
    if len(rows) != 96:
        problems.append("the smoke batch carries %d rows, expected 96" % (len(rows),))
    for index, row in enumerate(rows):
        if str(row.get("status")) != "VALID":
            problems.append("row %d: status %r" % (index, row.get("status")))
            continue
        if row.get("alpha_solver_used"):
            problems.append("row %d: alpha was solved instead of supplied" % (index,))
        area = row.get("sref_m2")
        if area is None:
            problems.append("row %d: no reference area" % (index,))
        else:
            deviation = abs(float(area) - REFERENCE_AREA_M2)
            worst_area = max(worst_area, deviation)
            if deviation > AREA_TOLERANCE_M2:
                problems.append("row %d: reference area moved to %r" % (index, area))
        twists = row.get("wing_section_twists_deg") or []
        if not twists or len({round(float(value), 12) for value in twists}) != 1:
            problems.append("row %d: twist is not uniform across the wing" % (index,))
        lift = row.get("lift_n")
        dynamic = row.get("dynamic_pressure_pa")
        cl = row.get("cl")
        if lift is None or dynamic is None or cl is None:
            problems.append("row %d: lift identity inputs are missing" % (index,))
            continue
        expected = float(dynamic) * REFERENCE_AREA_M2 * float(cl)
        relative = abs(float(lift) - expected) / max(abs(expected), 1e-12)
        worst_lift = max(worst_lift, relative)
        if relative > LIFT_RELATIVE_TOLERANCE:
            problems.append("row %d: lift identity off by %.3e" % (index, relative))
    return {
        "schema": SCHEMA,
        "check": "S0_SMOKE",
        "n_rows": len(rows),
        "n_tasks": block.get("n_tasks"),
        "cl_min": block.get("cl_min"),
        "cl_max": block.get("cl_max"),
        "worst_reference_area_deviation_m2": worst_area,
        "worst_lift_relative_deviation": worst_lift,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def audit_s2_sealed(tasks_dir: str) -> Dict[str, Any]:
    paths = sorted(glob.glob(os.path.join(tasks_dir, "*.json")))
    if not paths:
        raise AuditError("no sealed query blocks under %s" % (tasks_dir,))
    problems: List[str] = []
    seen: Dict[str, str] = {}
    total = 0
    conditions: Dict[str, Tuple[float, float]] = {}
    for path in paths:
        payload = _json(path)
        task_id = str(payload.get("task_id"))
        rows = payload.get("rows") or []
        conditions[task_id] = (float(payload.get("alpha_deg")), float(payload.get("fixed_spanwise_twist_deg")))
        if len(rows) != int(contract.TEST_QUERIES_PER_TASK):
            problems.append("%s: %d queries, expected %d" % (task_id, len(rows), contract.TEST_QUERIES_PER_TASK))
        local: set = set()
        for row in rows:
            total += 1
            key = str(row.get("design_key"))
            if key in local:
                problems.append("%s: the same design appears twice in one block" % (task_id,))
            local.add(key)
            if key in seen and seen[key] != task_id:
                problems.append("%s: a query design is reused from %s" % (task_id, seen[key]))
            seen[key] = task_id
            if str(row.get("status")) != "VALID":
                problems.append("%s: a sealed query is not VALID" % (task_id,))
            cl = row.get("cl")
            if cl is None or not (-5.0 < float(cl) < 5.0):
                problems.append("%s: sealed cl is not plausible" % (task_id,))
    if len(paths) != int(contract.N_TEST_TASKS):
        problems.append("%d sealed blocks, expected %d" % (len(paths), contract.N_TEST_TASKS))
    if len(conditions) != len(paths):
        problems.append("two sealed blocks share a task_id")
    return {
        "schema": SCHEMA,
        "check": "S2_SEALED",
        "n_tasks": len(paths),
        "n_queries": total,
        "n_unique_designs": len(seen),
        "conditions": {key: list(value) for key, value in sorted(conditions.items())},
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def audit_s2_vs_old(sealed: Mapping[str, Any], old_tasks_dir: str) -> Dict[str, Any]:
    problems: List[str] = [];
    old: Dict[str, Tuple[float, float]] = {}
    for path in sorted(glob.glob(os.path.join(old_tasks_dir, "*.json"))):
        payload = _json(path)
        alpha = payload.get("alpha_deg")
        twist = payload.get("fixed_spanwise_twist_deg")
        if alpha is None or twist is None:
            rows = payload.get("rows") or []
            if not rows:
                problems.append("%s exposes no condition" % (os.path.basename(path),))
                continue
            alpha = rows[0].get("alpha_deg")
            twist = rows[0].get("fixed_spanwise_twist_deg")
        if alpha is None or twist is None:
            problems.append("%s exposes no condition" % (os.path.basename(path),))
            continue
        old[str(payload.get("task_id"))] = (float(alpha), float(twist))
    new = {key: (float(v[0]), float(v[1])) for key, v in (sealed.get("conditions") or {}).items()}
    rounded_old = {(round(a, 9), round(t, 9)) for a, t in old.values()}
    clashes = [key for key, (a, t) in new.items() if (round(a, 9), round(t, 9)) in rounded_old]
    if clashes:
        problems.append("new test conditions repeat CMTE1 test conditions: %s" % (", ".join(clashes),))
    if len(old) != 24:
        problems.append("the CMTE1 test set exposes %d conditions, expected 24" % (len(old),))
    return {
        "schema": SCHEMA,
        "check": "S2_VS_OLD",
        "n_new": len(new),
        "n_old": len(old),
        "n_clashes": len(clashes),
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def _trajectory_key(row: Mapping[str, Any]) -> str:
    design = row.get("design");
    if isinstance(design, Mapping):
        return json.dumps({str(k): round(float(v), 9) for k, v in design.items()}, sort_keys=True)
    return json.dumps([round(float(value), 9) for value in design])


def audit_trajectories(directory: str, *, label: str, checkpoints: Sequence[int], expected_files: Optional[int] = None) -> Dict[str, Any]:
    paths = sorted(glob.glob(os.path.join(directory, "*.json")))
    if not paths:
        raise AuditError("no trajectories under %s" % (directory,))
    problems: List[str] = [];
    frozen = [int(point) for point in checkpoints]
    budgets: Dict[int, int] = {}
    for path in paths:
        payload = _json(path)
        name = os.path.basename(path)
        budget = int(payload.get("budget") or 0)
        budgets[budget] = budgets.get(budget, 0) + 1
        anytime = payload.get("anytime_best_cl") or {}
        local_points = [point for point in frozen if point <= budget]
        if not local_points:
            problems.append("%s: no frozen checkpoint fits a budget of %d" % (name, budget))
            continue
        values: List[float] = []
        for point in local_points:
            value = anytime.get(str(point))
            if value is None:
                problems.append("%s: anytime curve misses checkpoint %d" % (name, point))
                values = []
                break
            values.append(float(value))
        if values:
            for index in range(1, len(values)):
                if values[index] < values[index - 1] - ANYTIME_TOLERANCE:
                    problems.append("%s: anytime curve decreases at %d" % (name, local_points[index]))
                    break
            best = payload.get("best_cl")
            if best is None or abs(float(best) - values[-1]) > 1e-9:
                problems.append("%s: reported best does not match the last anytime point" % (name,))
        history = payload.get("history") or []
        if len(history) != budget:
            problems.append("%s: %d history rows for a budget of %d" % (name, len(history), budget))
        keys: set = set()
        for row in history:
            key = _trajectory_key(row)
            if key in keys:
                problems.append("%s: the trajectory buys one design twice" % (name,))
                break
            keys.add(key)
        if payload.get("stage") and str(payload.get("stage")) != label.split("_")[0]:
            pass
    if expected_files is not None and len(paths) != int(expected_files):
        problems.append("%s exposes %d trajectories, expected %d" % (label, len(paths), expected_files))
    return {
        "schema": SCHEMA,
        "check": label,
        "directory": directory,
        "n_files": len(paths),
        "budgets": {str(key): int(value) for key, value in sorted(budgets.items())},
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def _anytime_area(anytime: Mapping[str, Any], budget: int, checkpoints: Sequence[int]) -> Optional[float]:
    points = [int(point) for point in checkpoints if 0 < int(point) <= int(budget)]
    if len(points) < 2:
        return None
    values: List[float] = []
    for point in points:
        value = anytime.get(str(point))
        if value is None:
            return None
        values.append(float(value))
    total = 0.0
    for index in range(len(points) - 1):
        total += (points[index + 1] - points[index]) * values[index]
    return total / float(points[-1] - points[0])


def _task_arm_endpoints(directory: str, *, checkpoints: Sequence[int]) -> Dict[Tuple[str, str], Dict[str, float]]:
    """Return {(task_id, arm): {best_cl, anytime_area}} with repeats averaged per task."""
    buckets: Dict[Tuple[str, str], Dict[str, List[float]]] = {}
    for path in sorted(glob.glob(os.path.join(directory, "*.json"))):
        payload = _json(path)
        task_id = str(payload.get("task_id"))
        arm = str(payload.get("arm") or payload.get("group"))
        budget = int(payload.get("budget") or 0)
        area = _anytime_area(payload.get("anytime_best_cl") or {}, budget, checkpoints)
        best = payload.get("best_cl")
        slot = buckets.setdefault((task_id, arm), {"best_cl": [], "anytime_area": []})
        if best is not None:
            slot["best_cl"].append(float(best))
        if area is not None:
            slot["anytime_area"].append(float(area))
    out: Dict[Tuple[str, str], Dict[str, float]] = {}
    for key, slot in buckets.items():
        out[key] = {name: statistics.fmean(values) for name, values in slot.items() if values}
    return out


def audit_primary(trajectory_dir: str, analysis_path: str, *, expected_stage: str, checkpoints: Sequence[int], label: str = "PRIMARY", tolerance: float = PRIMARY_TOLERANCE) -> Dict[str, Any]:
    payload = _json(analysis_path)
    endpoints = _task_arm_endpoints(trajectory_dir, checkpoints=checkpoints)
    problems: List[str] = []
    worst = 0.0
    recomputed: Dict[str, Any] = {}
    reported = payload.get("primary_contrasts") or {}
    for value_key in ("best_cl", "anytime_area"):
        block = reported.get(value_key) or {}
        comparisons = block.get("comparisons") or {}
        if not comparisons:
            problems.append("the analysis file has no reported %s family" % (value_key,))
            continue
        reference = str(block.get("reference") or contract.ARM_CMTE)
        for arm, entry in sorted(comparisons.items()):
            tasks = sorted({task for (task, name) in endpoints if name == reference and (task, str(arm)) in endpoints})
            differences: List[float] = []
            for task in tasks:
                left = endpoints[(task, reference)].get(value_key)
                right = endpoints[(task, str(arm))].get(value_key)
                if left is None or right is None:
                    continue
                differences.append(float(left) - float(right))
            if not differences:
                problems.append("%s: no paired tasks to recompute %s" % (value_key, arm))
                continue
            mean_difference = statistics.fmean(differences)
            reported_mean = float((entry or {}).get("mean_difference", float("nan")))
            delta = abs(mean_difference - reported_mean)
            worst = max(worst, delta)
            recomputed.setdefault(value_key, {})[arm] = {
                "contrast": "%s - %s" % (reference, arm),
                "n_tasks": len(differences),
                "mean_difference": mean_difference,
                "reported_mean_difference": reported_mean,
                "abs_delta": delta,
                "n_positive": sum(1 for value in differences if value > 0.0),
                "n_negative": sum(1 for value in differences if value < 0.0),
                "n_tied": sum(1 for value in differences if value == 0.0),
            }
            if delta > float(tolerance):
                problems.append("%s %s: recomputed %.12g vs reported %.12g" % (value_key, arm, mean_difference, reported_mean))
    if str(payload.get("stage")) != expected_stage:
        problems.append("the analysis file is staged %r, expected %r" % (payload.get("stage"), expected_stage))
    if payload.get("checkpoints") is not None and [int(v) for v in payload["checkpoints"]] != [int(v) for v in checkpoints]:
        problems.append("the analysis file used different checkpoints")
    return {
        "schema": SCHEMA,
        "check": label,
        "trajectory_dir": trajectory_dir,
        "analysis_path": analysis_path,
        "worst_abs_delta": worst,
        "tolerance": float(tolerance),
        "recomputed": recomputed,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def audit_budget_json(path: str) -> Dict[str, Any]:
    payload = _json(path)
    problems: List[str] = []
    stages = payload.get("stages") or []
    if len(stages) != len(contract.STAGE_BUDGETS):
        problems.append("the protocol lists %d stages, expected %d" % (len(stages), len(contract.STAGE_BUDGETS)))
    total = 0
    seen: Dict[str, int] = {}
    for entry in stages:
        stage = str(entry.get("id"))
        cap = int(entry.get("cap", -1))
        seen[stage] = cap
        if stage not in contract.STAGE_BUDGETS:
            problems.append("unknown stage %r in the protocol" % (stage,))
            continue
        if cap != int(contract.STAGE_BUDGETS[stage]):
            problems.append("%s: cap %d does not match contract %d" % (stage, cap, contract.STAGE_BUDGETS[stage]))
        factor = entry.get("factor")
        if factor is not None:
            if _product(factor) != cap:
                problems.append("%s: factors %s multiply to %d, not the cap %d" % (stage, factor, _product(factor), cap))
        total += cap
    if total != int(contract.TOTAL_BUDGET):
        problems.append("the stages sum to %d, not %d" % (total, contract.TOTAL_BUDGET))
    if sorted(seen) != sorted(contract.STAGE_BUDGETS):
        problems.append("the protocol stages do not match the contract stage set")
    s8 = payload.get("s8_components") or {}
    s8_sum = 0
    for name, entry in sorted(s8.items()):
        factor = entry.get("factor") or []
        cap = int(entry.get("cap", -1))
        if _product(factor) != cap:
            problems.append("S8 %s: factors %s multiply to %d, not the cap %d" % (name, factor, _product(factor), cap))
        s8_sum += cap
    if s8_sum != int(contract.STAGE_BUDGETS["S8"]):
        problems.append("the S8 components sum to %d, not %d" % (s8_sum, contract.STAGE_BUDGETS["S8"]))
    r_components = payload.get("r_components") or {}
    r_sum = 0
    for name, entry in sorted(r_components.items()):
        factor = entry.get("factor") or []
        cap = int(entry.get("cap", -1))
        if _product(factor) != cap:
            problems.append("R %s: factors %s multiply to %d, not the cap %d" % (name, factor, _product(factor), cap))
        r_sum += cap
    if r_sum != int(contract.STAGE_BUDGETS["R"]):
        problems.append("the R components sum to %d, not %d" % (r_sum, contract.STAGE_BUDGETS["R"]))
    check = payload.get("budget_check") or {}
    if check.get("sum_ok") is not True or check.get("formulas_ok") is not True:
        problems.append("the protocol does not declare its own budget check as passing")
    return {
        "schema": SCHEMA,
        "check": "BUDGET_JSON",
        "path": path,
        "n_stages": len(stages),
        "total": total,
        "s8_components_sum": s8_sum,
        "r_components_sum": r_sum,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def audit_leak(results_dir: str, *, allowed_stages: Sequence[str] = ("S0", "S2", "S4", "S5", "S6", "S7", "S8")) -> Dict[str, Any]:
    """Scan for tst2_ task ids or test conditions outside the three allowed artefacts."""
    problems: List[str] = []
    ledger_path = os.path.join(results_dir, "ledger", "ledger.jsonl")
    n_note_hits = 0
    bad_notes: List[str] = []
    note_conditions: Dict[str, Tuple[float, float]] = {}
    if os.path.exists(ledger_path):
        for row in _jsonl(ledger_path):
            if str(row.get("_kind")) != "reserve":
                continue
            note = str(row.get("note") or "")
            if "tst2_" in note:
                n_note_hits += 1
                if str(row.get("stage")) not in allowed_stages:
                    bad_notes.append("%s under stage %s" % (note, row.get("stage")))
            parts = note.split("|")
            if len(parts) >= 3 and parts[2].startswith("a="):
                try:
                    alpha = float(parts[2][2:])
                    twist = float(parts[3][2:]) if len(parts) > 3 and parts[3].startswith("t=") else float("nan")
                except ValueError:
                    alpha = float("nan")
                    twist = float("nan")
                if twist == twist:
                    note_conditions.setdefault(parts[0], (alpha, twist))
    else:
        problems.append("no ledger under %s" % (results_dir,))
    if bad_notes:
        problems.append("%d reserve note(s) buy a tst2_ task outside the allowed stages: %s" % (len(bad_notes), "; ".join(bad_notes[:5])))
    conditions: Dict[Tuple[float, float], str] = {}
    sealed_dir = os.path.join(results_dir, "s2", "tasks")
    if os.path.isdir(sealed_dir):
        for path in sorted(glob.glob(os.path.join(sealed_dir, "*.json"))):
            payload = _json(path)
            _alpha = payload.get("alpha_deg")
            _twist = payload.get("fixed_spanwise_twist_deg")
            if _alpha is None or _twist is None:
                continue
            key = (round(float(_alpha), 4), round(float(_twist), 4))
            conditions[key] = str(payload.get("task_id"))
    scanned_dirs: List[str] = []
    bad_files: List[str] = []
    n_compared = 0
    n_without_condition = 0
    for name in ("s3a", "s3b"):
        directory = os.path.join(results_dir, name, "trajectories")
        if not os.path.isdir(directory):
            continue
        scanned_dirs.append(directory)
        for path in sorted(glob.glob(os.path.join(directory, "*.json"))):
            payload = _json(path)
            task_id = str(payload.get("task_id"))
            filename = os.path.basename(path)
            if task_id.startswith("tst2_") or "tst2_" in filename:
                bad_files.append(filename)
                continue
            alpha = payload.get("alpha_deg")
            twist = payload.get("fixed_spanwise_twist_deg")
            if alpha is None or twist is None:
                known = note_conditions.get(task_id) or note_conditions.get(filename.split("__")[0])
                if known is not None:
                    alpha, twist = known
            if alpha is None or twist is None:
                n_without_condition += 1
                continue
            n_compared += 1
            key = (round(float(alpha), 4), round(float(twist), 4))
            if key in conditions:
                bad_files.append("%s reuses the test condition of %s" % (filename, conditions[key]))
    if bad_files:
        problems.append("%d development trajectory file(s) touch a test task: %s" % (len(bad_files), "; ".join(bad_files[:5])))
    text_scanned: List[str] = []
    for relative in (("s1", "s1_report.json"), ("models", "models_index.json")):
        path = os.path.join(results_dir, *relative)
        if not os.path.exists(path):
            continue
        text_scanned.append(path)
        with open(path, "r", encoding="utf-8") as handle:
            if "tst2_" in handle.read():
                problems.append("%s mentions a tst2_ task" % (os.path.basename(path),))
    return {
        "schema": SCHEMA,
        "check": "LEAK",
        "allowed_stages": list(allowed_stages),
        "n_ledger_note_hits": n_note_hits,
        "n_test_conditions": len(conditions),
        "scanned_trajectory_dirs": scanned_dirs,
        "n_condition_compared": n_compared,
        "n_without_condition": n_without_condition,
        "scanned_text_files": sorted(text_scanned),
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def _reference_cascade(members: Sequence[Mapping[str, Any]], *, meaningful: float, margin: float, alpha: float) -> str:
    """An independent reading of preregistration section 4.4, written from the prose."""
    meets = 0
    negative = False
    noninferior = True
    for member in members:
        mean_difference = float(member["anytime_mean"])
        p_value = float(member["anytime_p_holm"])
        if mean_difference >= meaningful and p_value < alpha:
            meets += 1
        if mean_difference <= -meaningful and p_value < alpha:
            negative = True
        lower = member.get("best_lower")
        if lower is None or float(lower) < -margin:
            noninferior = False
    if negative:
        return "NEGATIVE_TRANSFER"
    if meets == len(members) and noninferior:
        return "POSITIVE"
    if meets >= 1:
        return "PARTIAL"
    return "NO_EVIDENCE"


def audit_cascade(*, meaningful: float = 2.0e-3, margin: float = 5.0e-4, alpha: float = 0.05) -> Dict[str, Any]:
    """Check that decision.classify reproduces the prose reading of section 4.4."""
    problems: List[str] = [];
    try:
        from research.concorde_metaopt.cmte2 import decision
    except Exception as error:  # pragma: no cover - import failure is a finding
        return {
            "schema": SCHEMA,
            "check": "CASCADE",
            "problems": ["the decision module cannot be imported: %s: %s" % (type(error).__name__, error)],
            "n_problems": 1,
            "ok": False,
        }
    outcomes = {"-3e-3": -3.0e-3, "0": 0.0, "+3e-3": 3.0e-3}
    lowers = {"-1e-3": -1.0e-3, "0": 0.0, "+1e-3": 1.0e-3, "none": None}
    p_values = {"sig": 0.01, "not": 0.5}
    n_cases = 0
    mismatches: List[str] = []
    for left_mean_name, left_mean in outcomes.items():
        for right_mean_name, right_mean in outcomes.items():
            for left_lower_name, left_lower in lowers.items():
                for right_lower_name, right_lower in lowers.items():
                    for p_name, p_value in p_values.items():
                        members = [
                            {"anytime_mean": left_mean, "anytime_p_holm": p_value, "best_lower": left_lower},
                            {"anytime_mean": right_mean, "anytime_p_holm": p_value, "best_lower": right_lower},
                        ]
                        expected = _reference_cascade(members, meaningful=meaningful, margin=margin, alpha=alpha)
                        contrasts: Dict[str, Any] = {}
                        primary: List[str] = []
                        for name, member in zip(("LEFT", "RIGHT"), members):
                            primary.append(name)
                            contrasts[name] = {
                                decision.ANYTIME_KEY: {
                                    "mean_difference": member["anytime_mean"],
                                    "p_value_holm": member["anytime_p_holm"],
                                },
                                decision.BEST_CL_KEY: {
                                    "mean_difference": 0.0,
                                    "p_value_holm": 1.0,
                                    "bootstrap": {} if member["best_lower"] is None else {"lower": member["best_lower"]},
                                },
                            }
                        try:
                            verdict = decision.classify(contrasts, primary=tuple(primary), meaningful_anytime_area=meaningful, noninferiority_margin_best_cl=margin, alpha=alpha)
                            observed = str(verdict["conclusion"]);
                        except Exception as error:
                            mismatches.append("%s/%s/%s/%s/%s -> raised %s: %s" % (left_mean_name, right_mean_name, left_lower_name, right_lower_name, p_name, type(error).__name__, error))
                            n_cases += 1
                            continue
                        n_cases += 1
                        if observed != expected:
                            mismatches.append("%s/%s/%s/%s/%s -> code %s, prose %s" % (left_mean_name, right_mean_name, left_lower_name, right_lower_name, p_name, observed, expected))
    if mismatches:
        problems.append("%d of %d enumerated cascade case(s) disagree with the prose reading: %s" % (len(mismatches), n_cases, "; ".join(mismatches[:5])))
    if n_cases == 0:
        problems.append("the cascade enumeration produced no cases")
    return {
        "schema": SCHEMA,
        "check": "CASCADE",
        "n_cases": n_cases,
        "thresholds": {"meaningful_anytime_area": meaningful, "noninferiority_margin_best_cl": margin, "alpha": alpha},
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def audit_protocol_disclosure(results_dir: str) -> Dict[str, Any]:
    """Every stage summary that exists must disclose the evidence scope and physics flag."""
    problems: List[str] = [];
    scanned: List[str] = [];
    for path in sorted(glob.glob(os.path.join(results_dir, "*", "*_summary.json"))):
        scanned.append(path)
        try:
            payload = _json(path)
        except Exception as error:
            problems.append("%s cannot be parsed: %s" % (os.path.basename(path), error))
            continue
        for field, expected in (("evidence_scope", contract.EVIDENCE_SCOPE), ("physics_validated", contract.PHYSICS_VALIDATED)):
            if field in payload and payload[field] != expected:
                problems.append("%s: %s is %r, expected %r" % (os.path.basename(path), field, payload.get(field), expected))
    if not scanned:
        problems.append("no stage summary json found under %s" % (results_dir,))
    return {
        "schema": SCHEMA,
        "check": "DISCLOSURE",
        "n_summaries": len(scanned),
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }



def _b_anytime_area(anytime: Mapping[str, Any], budget: int, checkpoints: Sequence[int]) -> Optional[float]:
    """Route-B area: the equal-weight mean over the frozen checkpoints (route_b wording)."""
    points = [int(point) for point in checkpoints if 0 < int(point) <= int(budget)]
    if not points:
        return None
    values: List[float] = []
    for point in points:
        value = anytime.get(str(point))
        if value is None:
            return None
        values.append(float(value))
    return float(sum(values) / len(values))


def _b_task_values(directory: str, *, value_key: str, checkpoints: Sequence[int]) -> Dict[str, Dict[str, float]]:
    buckets: Dict[str, Dict[str, List[float]]] = {}
    for path in sorted(glob.glob(os.path.join(directory, "*.json"))):
        payload = _json(path)
        task_id = str(payload.get("task_id"))
        group = str(payload.get("group"))
        budget = int(payload.get("budget") or 0)
        if value_key == "best_cl":
            value = payload.get("best_cl")
            value = None if value is None else float(value)
        else:
            value = _b_anytime_area(payload.get("anytime_best_cl") or {}, budget, checkpoints)
        if value is None:
            continue
        buckets.setdefault(task_id, {}).setdefault(group, []).append(float(value))
    out: Dict[str, Dict[str, float]] = {}
    for task_id, per_group in buckets.items():
        out[task_id] = {group: statistics.fmean(values) for group, values in per_group.items() if values}
    return out


def audit_b_contrasts(trajectory_dir: str, summary_path: str, *, checkpoints: Sequence[int] = contract.ROUTE_B_CHECKPOINTS, tolerance: float = PRIMARY_TOLERANCE) -> Dict[str, Any]:
    """Recompute the S3B primary (CMTE-JT, CMTE-MAML) and factor contrasts from raw files."""
    payload = _json(summary_path)
    contrasts = payload.get("contrasts") or {}
    problems: List[str] = []
    worst = 0.0
    recomputed: Dict[str, Any] = {}
    if not contrasts:
        problems.append("the S3B summary carries no contrast family")
    families = (
        ("primary_best_cl", "best_cl", (("CMTE_MINUS_JT", "B3_CMTE_SCORE_META", "B1_JT_SCORE_META"), ("CMTE_MINUS_MAML", "B3_CMTE_SCORE_META", "B2_MAML_SCORE_META"))),
        ("primary_anytime_area", "anytime_area", (("CMTE_MINUS_JT", "B3_CMTE_SCORE_META", "B1_JT_SCORE_META"), ("CMTE_MINUS_MAML", "B3_CMTE_SCORE_META", "B2_MAML_SCORE_META"))),
        ("factor_best_cl", "best_cl", (("B_META_VS_REFERENCE", "B3_CMTE_SCORE_META", "B0_GP_EI_REFERENCE"), ("B_META_VS_SUPERVISED", "B3_CMTE_SCORE_META", "B4_CMTE_SCORE_SUPERVISED"), ("B_META_VS_FROZEN", "B3_CMTE_SCORE_META", "B5_CMTE_SCORE_FROZEN_META"), ("B_SCORE_JT_VS_CMTE", "B1_JT_SCORE_META", "B3_CMTE_SCORE_META"), ("B_SCORE_MAML_VS_CMTE", "B2_MAML_SCORE_META", "B3_CMTE_SCORE_META"))),
        ("factor_anytime_area", "anytime_area", (("B_META_VS_REFERENCE", "B3_CMTE_SCORE_META", "B0_GP_EI_REFERENCE"), ("B_META_VS_SUPERVISED", "B3_CMTE_SCORE_META", "B4_CMTE_SCORE_SUPERVISED"), ("B_META_VS_FROZEN", "B3_CMTE_SCORE_META", "B5_CMTE_SCORE_FROZEN_META"), ("B_SCORE_JT_VS_CMTE", "B1_JT_SCORE_META", "B3_CMTE_SCORE_META"), ("B_SCORE_MAML_VS_CMTE", "B2_MAML_SCORE_META", "B3_CMTE_SCORE_META"))),
    )
    for family, value_key, members in families:
        table = _b_task_values(trajectory_dir, value_key=value_key, checkpoints=checkpoints)
        reported = ((contrasts.get(family) or {}).get("blocks") or {})
        for label, left, right in members:
            differences = [
                table[task_id][left] - table[task_id][right]
                for task_id in sorted(table)
                if left in table[task_id] and right in table[task_id]
            ]
            if not differences:
                problems.append("%s/%s: no paired task to recompute" % (family, label))
                continue
            mean_difference = statistics.fmean(differences)
            reported_block = reported.get(label) or {}
            reported_mean = reported_block.get("mean_difference")
            if reported_mean is None:
                problems.append("%s/%s: the summary carries no mean_difference" % (family, label))
                continue
            delta = abs(mean_difference - float(reported_mean))
            worst = max(worst, delta)
            recomputed.setdefault(family, {})[label] = {
                "left": left,
                "right": right,
                "n_tasks": len(differences),
                "mean_difference": mean_difference,
                "reported_mean_difference": float(reported_mean),
                "abs_delta": delta,
                "n_positive": sum(1 for value in differences if value > 0.0),
                "n_negative": sum(1 for value in differences if value < 0.0),
                "n_tied": sum(1 for value in differences if value == 0.0),
            }
            if delta > float(tolerance):
                problems.append("%s/%s: recomputed %.12g vs reported %.12g" % (family, label, mean_difference, float(reported_mean)))
    if int(payload.get("n_rollouts") or 0) and len(glob.glob(os.path.join(trajectory_dir, "*.json"))) != int(payload["n_rollouts"]):
        problems.append("the summary claims %d rollouts but the directory holds a different number" % (int(payload["n_rollouts"]),))
    return {
        "schema": SCHEMA,
        "check": "S3B_PRIMARY",
        "trajectory_dir": trajectory_dir,
        "summary_path": summary_path,
        "worst_abs_delta": worst,
        "tolerance": float(tolerance),
        "recomputed": recomputed,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }

def _task_group_values(directory: str, *, value_key: str, checkpoints: Sequence[int]) -> Dict[str, Dict[str, float]]:
    """Per-task values by group, repeats averaged inside the task first (route-B wording)."""
    buckets: Dict[str, Dict[str, List[float]]] = {}
    for path in sorted(glob.glob(os.path.join(directory, "*.json"))):
        payload = _json(path)
        task_id = str(payload.get("task_id"))
        group = str(payload.get("group") or payload.get("arm"))
        budget = int(payload.get("budget") or 0)
        if value_key == "best_cl":
            value = payload.get("best_cl")
            value = None if value is None else float(value)
        else:
            value = _b_anytime_area(payload.get("anytime_best_cl") or {}, budget, checkpoints)
        if value is None:
            continue
        buckets.setdefault(task_id, {}).setdefault(group, []).append(float(value))
    return {
        task_id: {group: float(sum(values) / len(values)) for group, values in per_group.items()}
        for task_id, per_group in buckets.items()
    }


def _family_problems(
    table: Mapping[str, Mapping[str, float]],
    members: Sequence[Tuple[str, Sequence[str]]],
    reported: Mapping[str, Any],
    *,
    tolerance: float,
) -> Tuple[Dict[str, Any], List[str], float]:
    """Recompute one contrast family and diff it against the published blocks."""
    problems: List[str] = []
    recomputed: Dict[str, Any] = {}
    worst = 0.0
    for label, cells in members:
        differences: List[float] = []
        for task_id in sorted(table):
            per_group = table[task_id]
            if len(cells) == 4:
                if all(cell in per_group for cell in cells):
                    differences.append(float((per_group[cells[0]] - per_group[cells[1]]) - (per_group[cells[2]] - per_group[cells[3]])))
            elif len(cells) == 2:
                left, right = cells[0], cells[1]
                if left in per_group and right in per_group:
                    differences.append(float(per_group[left] - per_group[right]))
            else:
                raise AuditError("a contrast member needs two or four cells, got %r" % (cells,))
        if not differences:
            problems.append("%s: no paired task to recompute" % (label,))
            continue
        mean_difference = statistics.fmean(differences)
        block = reported.get(label) or {}
        reported_mean = block.get("mean_difference")
        if reported_mean is None:
            problems.append("%s: the published analysis carries no mean_difference" % (label,))
            continue
        delta = abs(mean_difference - float(reported_mean))
        worst = max(worst, delta)
        recomputed[label] = {
            "n_tasks": len(differences),
            "mean_difference": mean_difference,
            "reported_mean_difference": float(reported_mean),
            "abs_delta": delta,
            "n_positive": sum(1 for value in differences if value > 0.0),
            "n_negative": sum(1 for value in differences if value < 0.0),
            "n_tied": sum(1 for value in differences if value == 0.0),
        };
        if delta > float(tolerance):
            problems.append("%s: recomputed %.12g vs reported %.12g" % (label, mean_difference, float(reported_mean)))
    return recomputed, problems, worst


S6_PRIMARY_MEMBERS: Tuple[Tuple[str, Sequence[str]], ...] = (
    ("CMTE_MINUS_JT", ("B3_CMTE_SCORE_META", "B1_JT_SCORE_META")),
    ("CMTE_MINUS_MAML", ("B3_CMTE_SCORE_META", "B2_MAML_SCORE_META")),
)


def audit_s6_primary(trajectory_dir: str, analysis_path: str, *, checkpoints: Sequence[int] = contract.ROUTE_B_CHECKPOINTS, tolerance: float = PRIMARY_TOLERANCE, expected_files: Optional[int] = None) -> Dict[str, Any]:
    """Recompute the frozen S6 primary family (CMTE-JT, CMTE-MAML) from raw rollouts."""
    payload = _json(analysis_path)
    contrasts = payload.get("contrasts") or {}
    problems: List[str] = []
    recomputed: Dict[str, Any] = {}
    worst = 0.0
    if not contrasts:
        problems.append("the S6 analysis carries no contrast family")
    for family, value_key in (("primary_best_cl", "best_cl"), ("primary_anytime_area", "anytime_area")):
        table = _task_group_values(trajectory_dir, value_key=value_key, checkpoints=checkpoints)
        reported = ((contrasts.get(family) or {}).get("blocks") or {})
        blocks, block_problems, block_worst = _family_problems(table, S6_PRIMARY_MEMBERS, reported, tolerance=float(tolerance))
        problems.extend("%s/%s" % (family, value) for value in block_problems)
        worst = max(worst, block_worst)
        recomputed[family] = blocks
    wanted = int(expected_files) if expected_files is not None else int(contract.STAGE_BUDGETS["S6"]) // int(contract.ROUTE_B_BUDGET)
    present = len(glob.glob(os.path.join(trajectory_dir, "*.json")))
    if present != wanted:
        problems.append("S6 exposes %d trajectories, expected %d" % (present, wanted))
    if str(payload.get("stage")) != "S6":
        problems.append("the analysis file is staged %r, expected S6" % (payload.get("stage"),))
    return {
        "schema": SCHEMA,
        "check": "S6_PRIMARY",
        "trajectory_dir": trajectory_dir,
        "analysis_path": analysis_path,
        "checkpoints": [int(value) for value in checkpoints],
        "worst_abs_delta": worst,
        "tolerance": float(tolerance),
        "recomputed": recomputed,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


S7_CELLS = ("A0_B0", "A0_B1", "A1_B0", "A1_B1")
S7_CONTROL_SOURCE = {"A0_B0": "B0_GP_EI_REFERENCE", "A0_B1": "B3_CMTE_SCORE_META"}
S7_MEMBERS: Tuple[Tuple[str, Sequence[str]], ...] = (
    ("INIT_EFFECT_AT_B0", ("A1_B0", "A0_B0")),
    ("INIT_EFFECT_AT_B1", ("A1_B1", "A0_B1")),
    ("INTERACTION", ("A1_B1", "A0_B1", "A1_B0", "A0_B0")),
)


def audit_s7_family(s7_root_dir: str, s6_root_dir: str, analysis_path: str, *, checkpoints: Sequence[int] = contract.ROUTE_B_CHECKPOINTS, tolerance: float = PRIMARY_TOLERANCE) -> Dict[str, Any]:
    """Rebuild the four A x B cells (S7 paid A1, S6 paid A0) and recompute the family."""
    payload = _json(analysis_path)
    contrasts = payload.get("contrasts") or {}
    problems: List[str] = []
    worst = 0.0
    recomputed: Dict[str, Any] = {}
    for family, value_key in (("best_cl", "best_cl"), ("anytime_area", "anytime_area")):
        table: Dict[str, Dict[str, float]] = {}
        for path in sorted(glob.glob(os.path.join(s7_root_dir, "trajectories", "*.json"))):
            item = _json(path)
            task_id = str(item.get("task_id"))
            group = str(item.get("group"))
            if group not in ("A1_B0", "A1_B1"):
                problems.append("unexpected S7 group %r in %s" % (group, os.path.basename(path)))
                continue
            budget = int(item.get("budget") or 0)
            value = item.get("best_cl") if value_key == "best_cl" else _b_anytime_area(item.get("anytime_best_cl") or {}, budget, checkpoints)
            if value is None:
                continue
            table.setdefault(task_id, {}).setdefault(group, []).append(float(value));
        for task_id in list(table):
            for cell, source_group in S7_CONTROL_SOURCE.items():
                seeds = sorted(glob.glob(os.path.join(s6_root_dir, "trajectories", "%s__%s__*.json" % (task_id, source_group))));
                values: List[float] = []
                for one in seeds:
                    item = _json(one)
                    budget = int(item.get("budget") or 0)
                    value = item.get("best_cl") if value_key == "best_cl" else _b_anytime_area(item.get("anytime_best_cl") or {}, budget, checkpoints)
                    if value is not None:
                        values.append(float(value));
                if values:
                    table[task_id][cell] = [float(sum(values) / len(values))];
        averaged = {task_id: {group: float(sum(values) / len(values)) for group, values in per_group.items()} for task_id, per_group in table.items()}
        blocks, block_problems, block_worst = _family_problems(averaged, S7_MEMBERS, ((contrasts.get(family) or {}).get("blocks") or {}), tolerance=float(tolerance))
        problems.extend("%s/%s" % (family, value) for value in block_problems)
        worst = max(worst, block_worst)
        recomputed[family] = blocks
    if str(payload.get("stage")) != "S7":
        problems.append("the analysis file is staged %r, expected S7" % (payload.get("stage"),))
    return {
        "schema": SCHEMA,
        "check": "S7_FAMILY",
        "s7_root_dir": s7_root_dir,
        "s6_root_dir": s6_root_dir,
        "analysis_path": analysis_path,
        "worst_abs_delta": worst,
        "tolerance": float(tolerance),
        "recomputed": recomputed,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def audit_s8_components(root_dir: str, summary_path: str, *, components: Optional[Mapping[str, Sequence[int]]] = None, expected_charge: Optional[int] = None) -> Dict[str, Any]:
    """Recompute every S8 component size, the determinism spread and the lattice pairs."""
    summary = _json(summary_path)
    problems: List[str] = []
    detail: Dict[str, Any] = {}
    planned = dict(components) if components is not None else dict(contract.S8_COMPONENTS)
    charged = summary.get("components") or {}
    for name, factors in planned.items():
        expected = _product(factors)
        if name in ("FINAL_CANDIDATE_GEOMETRY", "SPOT_CHECK_GEOMETRY"):
            continue
        path = os.path.join(root_dir, "rows_%s.jsonl" % (name.lower()))
        if not os.path.exists(path):
            problems.append("missing S8 row file for %s" % (name,))
            continue
        rows = _jsonl(path)
        detail[name] = {"rows": len(rows), "expected": expected}
        if len(rows) != expected:
            problems.append("%s holds %d rows, the frozen factorisation is %d" % (name, len(rows), expected))
        booked = int((charged.get(name) or {}).get("charged", -1))
        if booked != expected:
            problems.append("%s charged %d, the frozen factorisation is %d" % (name, booked, expected))
    index_path = os.path.join(root_dir, "geometry", "index.json")
    if os.path.exists(index_path):
        entries = (_json(index_path) or {}).get("entries") or []
        n_expected = _product(planned["FINAL_CANDIDATE_GEOMETRY"]) + _product(planned["SPOT_CHECK_GEOMETRY"])
        detail["geometry"] = {"entries": len(entries), "expected": n_expected}
        if len(entries) != n_expected:
            problems.append("the geometry index holds %d files, the frozen plan is %d" % (len(entries), n_expected))
        area = [float((entry.get("checks") or {}).get("sref_rel_diff")) for entry in entries if (entry.get("checks") or {}).get("sref_rel_diff") is not None]
        span = [float((entry.get("checks") or {}).get("bref_rel_diff")) for entry in entries if (entry.get("checks") or {}).get("bref_rel_diff") is not None]
        if len(area) != len(entries) or len(span) != len(entries):
            problems.append("some exported geometries carry no reference checks")
        else:
            if max(area) > AREA_TOLERANCE_M2:
                problems.append("worst Sref relative deviation %.6g exceeds %.1g" % (max(area), AREA_TOLERANCE_M2))
            detail["geometry"]["worst_sref_rel_diff"] = max(area)
            detail["geometry"]["worst_bref_rel_diff"] = max(span)
    else:
        problems.append("no geometry index under %s" % (root_dir,))
    repeat_path = os.path.join(root_dir, "rows_determinism_repeat.jsonl")
    if os.path.exists(repeat_path):
        by_design: Dict[str, Dict[str, List[float]]] = {}
        for row in _jsonl(repeat_path):
            if row.get("status") != "VALID" or row.get("cl") is None:
                continue
            key = "%s|%s" % (row.get("task_id"), row.get("design_key"))
            by_design.setdefault(key, {}).setdefault(str(row.get("label")), []).append(float(row["cl"]))
        worst = 0.0
        pairs = 0
        for values in by_design.values():
            flat = [value for label in sorted(values) for value in values[label]]
            if len(flat) < 2:
                continue
            pairs += 1
            worst = max(worst, max(flat) - min(flat))
        detail["determinism"] = {"n_designs": pairs, "max_abs_cl_deviation": worst}
        if pairs == 0:
            problems.append("the determinism repeat holds no repeated design")
        if worst > 1e-12:
            problems.append("the solver is not deterministic: worst cl spread %.6g" % (worst,))
    cap = int(expected_charge) if expected_charge is not None else int(contract.STAGE_BUDGETS["S8"])
    if int(summary.get("charged", -1)) != cap:
        problems.append("S8 charged %r, the frozen cap is %d" % (summary.get("charged"), cap))
    return {
        "schema": SCHEMA,
        "check": "S8_COMPONENTS",
        "summary_path": summary_path,
        "detail": detail,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def audit_r_book(root_dir: str) -> Dict[str, Any]:
    """The R reserve is bookkept: every charged R attempt has one registered withdrawal."""
    problems: List[str] = []
    summary_path = os.path.join(root_dir, "r", "r_summary.json")
    book_path = os.path.join(root_dir, "r", "book", "r_withdrawals.jsonl")
    ledger_path = os.path.join(root_dir, "ledger", "ledger.jsonl")
    if not os.path.exists(summary_path):
        raise AuditError("no R summary under %s" % (os.path.join(root_dir, "r"),))
    payload = _json(summary_path)
    registered = 0
    if os.path.exists(book_path):
        for row in _jsonl(book_path):
            registered += int(row.get("count") or 0)
    charged = 0
    if os.path.exists(ledger_path):
        for row in _jsonl(ledger_path):
            if str(row.get("_kind")) == "reserve" and str(row.get("stage")) == "R":
                charged += int(row.get("n") or 0)
    if registered != charged:
        problems.append("the ledger charged %d R evaluations but the withdrawal book records %d" % (charged, registered))
    if int(payload.get("charged", -1)) != charged:
        problems.append("the R summary reports %r charged, the ledger holds %d" % (payload.get("charged"), charged))
    allowance = _product((int(contract.STAGE_BUDGETS["R"]),))
    withdrawals = dict(payload.get("withdrawals") or {})
    used = dict(withdrawals.get("used") or {})
    limits = dict(withdrawals.get("allowance") or {})
    for name, factors in contract.R_COMPONENTS.items():
        cap = _product(factors)
        booked = int(used.get(name, 0))
        if booked > cap:
            problems.append("%s withdrew %d, the frozen allowance is %d" % (name, booked, cap))
        stated = limits.get(name)
        if stated is not None and int(stated) != cap:
            problems.append("%s reports an allowance of %d, the contract freezes %d" % (name, int(stated), cap))
    if int(withdrawals.get("allowance_total", allowance)) != allowance:
        problems.append("the withdrawal book reports an allowance total of %r, the contract freezes %d" % (withdrawals.get("allowance_total"), allowance))
    if registered > allowance:
        problems.append("the R stage withdrew %d of a %d allowance" % (registered, allowance))
    return {
        "schema": SCHEMA,
        "check": "R_BOOK",
        "summary_path": summary_path,
        "registered": registered,
        "ledger_charged": charged,
        "allowance": allowance,
        "problems": problems[:20],
        "n_problems": len(problems),
        "ok": not problems,
    }


def _run_check(checks: List[Dict[str, Any]], name: str, function, *args, **kwargs) -> None:
    try:
        payload = function(*args, **kwargs)
    except AuditError as error:
        checks.append({"check": name, "status": "skipped", "reason": str(error)})
    except FileNotFoundError as error:
        checks.append({"check": name, "status": "skipped", "reason": "missing artefact: %s" % (error,)});
    except Exception as error:
        checks.append({"check": name, "status": "failed", "reason": "%s: %s" % (type(error).__name__, error), "ok": False})
    else:
        payload = dict(payload)
        payload["status"] = "ok" if payload.get("ok") else "failed"
        checks.append(payload)


def run_audit(results_dir: Optional[str] = None, *, budget_json: Optional[str] = None, primary_targets: Optional[Sequence[Tuple[str, str, str, str, Sequence[int]]]] = None) -> Dict[str, Any]:
    root = results_dir or os.path.join(REPO_ROOT, "results", "cmte2")
    protocol = budget_json or os.path.join(REPO_ROOT, "docs", "planning", "cmte_2_budget_and_protocol.json")
    checks: List[Dict[str, Any]] = []
    _run_check(checks, "LEDGER", audit_ledger, os.path.join(root, "ledger", "ledger.jsonl"))
    _run_check(checks, "S0_REPRO", audit_s0_reproduction, os.path.join(root, "s0", "s0_summary.json"))
    _run_check(checks, "S0_SMOKE", audit_s0_smoke, os.path.join(root, "s0", "s0_summary.json"))
    sealed_holder: Dict[str, Any] = {}
    try:
        sealed = audit_s2_sealed(os.path.join(root, "s2", "tasks"))
    except Exception as error:
        checks.append({"check": "S2_SEALED", "status": "skipped" if isinstance(error, (AuditError, FileNotFoundError)) else "failed", "reason": str(error)})
    else:
        sealed["status"] = "ok" if sealed.get("ok") else "failed"
        checks.append(sealed)
        sealed_holder["sealed"] = sealed
    if "sealed" in sealed_holder:
        _run_check(checks, "S2_VS_OLD", audit_s2_vs_old, sealed_holder["sealed"], os.path.join(REPO_ROOT, "results", "cmte1", "p2", "tasks"))
    _run_check(checks, "S3A_TRAJ", audit_trajectories, os.path.join(root, "s3a", "trajectories"), label="S3A_TRAJ", checkpoints=contract.ROUTE_A_CHECKPOINTS, expected_files=int(contract.STAGE_BUDGETS["S3A"]) // int(contract.ROUTE_A_BUDGET))
    s3b_dir = os.path.join(root, "s3b", "trajectories")
    s3b_expected = int(contract.STAGE_BUDGETS["S3B"]) // int(contract.ROUTE_B_BUDGET)
    present = len(glob.glob(os.path.join(s3b_dir, "*.json"))) if os.path.isdir(s3b_dir) else 0
    if present == s3b_expected:
        _run_check(checks, "S3B_TRAJ", audit_trajectories, s3b_dir, label="S3B_TRAJ", checkpoints=contract.ROUTE_B_CHECKPOINTS, expected_files=s3b_expected)
    elif present:
        checks.append({"check": "S3B_TRAJ", "status": "skipped", "reason": "S3B is still running: %d of %d trajectories" % (present, s3b_expected)})
    else:
        checks.append({"check": "S3B_TRAJ", "status": "skipped", "reason": "no S3B trajectories yet"})
    s3b_summary = os.path.join(root, "s3b", "s3b_summary.json")
    if os.path.exists(s3b_summary) and present == s3b_expected:
        _run_check(checks, "S3B_PRIMARY", audit_b_contrasts, s3b_dir, s3b_summary, checkpoints=contract.ROUTE_B_CHECKPOINTS)
    else:
        checks.append({"check": "S3B_PRIMARY", "status": "skipped", "reason": "no completed S3B summary"})
    targets = primary_targets
    if targets is None:
        targets = []
        s3a_analysis = os.path.join(root, "s3a", "s3a_analysis.json")
        if os.path.exists(s3a_analysis):
            targets.append(("S3A_PRIMARY", os.path.join(root, "s3a", "trajectories"), s3a_analysis, "S3A", contract.ROUTE_A_CHECKPOINTS))
        s4_analysis = os.path.join(root, "s4", "s4_analysis.json")
        if os.path.exists(s4_analysis):
            targets.append(("S4_PRIMARY", os.path.join(root, "s4", "trajectories"), s4_analysis, "S4", contract.ROUTE_A_CHECKPOINTS))
    for label, directory, analysis_path, stage, checkpoints in targets:
        _run_check(checks, label, audit_primary, directory, analysis_path, expected_stage=stage, checkpoints=checkpoints, label=label)
    if not targets:
        checks.append({"check": "ROUTE_A_PRIMARY", "status": "skipped", "reason": "no route-A analysis file to recompute"})

    s6_dir = os.path.join(root, "s6", "trajectories")
    s6_expected = int(contract.STAGE_BUDGETS["S6"]) // int(contract.ROUTE_B_BUDGET)
    s6_present = len(glob.glob(os.path.join(s6_dir, "*.json"))) if os.path.isdir(s6_dir) else 0
    if s6_present == s6_expected:
        _run_check(checks, "S6_TRAJ", audit_trajectories, s6_dir, label="S6_TRAJ", checkpoints=contract.ROUTE_B_CHECKPOINTS, expected_files=s6_expected)
    elif s6_present:
        checks.append({"check": "S6_TRAJ", "status": "skipped", "reason": "S6 is still running: %d of %d trajectories" % (s6_present, s6_expected)})
    else:
        checks.append({"check": "S6_TRAJ", "status": "skipped", "reason": "no S6 trajectories yet"})
    s6_analysis = os.path.join(root, "s6", "s6_analysis.json")
    if os.path.exists(s6_analysis) and s6_present == s6_expected:
        _run_check(checks, "S6_PRIMARY", audit_s6_primary, s6_dir, s6_analysis, checkpoints=contract.ROUTE_B_CHECKPOINTS)
    else:
        checks.append({"check": "S6_PRIMARY", "status": "skipped", "reason": "no completed S6 analysis"})
    s7_analysis = os.path.join(root, "s7", "s7_analysis.json")
    s7_dir = os.path.join(root, "s7")
    if os.path.exists(s7_analysis):
        _run_check(checks, "S7_FAMILY", audit_s7_family, s7_dir, os.path.join(root, "s6"), s7_analysis, checkpoints=contract.ROUTE_B_CHECKPOINTS)
    else:
        checks.append({"check": "S7_FAMILY", "status": "skipped", "reason": "no completed S7 analysis"})
    s8_summary = os.path.join(root, "s8", "s8_summary.json")
    if os.path.exists(s8_summary):
        _run_check(checks, "S8_COMPONENTS", audit_s8_components, os.path.join(root, "s8"), s8_summary)
    else:
        checks.append({"check": "S8_COMPONENTS", "status": "skipped", "reason": "no completed S8 summary"})
    r_summary = os.path.join(root, "r", "r_summary.json")
    if os.path.exists(r_summary):
        _run_check(checks, "R_BOOK", audit_r_book, root)
    else:
        checks.append({"check": "R_BOOK", "status": "skipped", "reason": "no R summary yet"})
    _run_check(checks, "BUDGET_JSON", audit_budget_json, protocol)
    _run_check(checks, "LEAK", audit_leak, root)
    _run_check(checks, "CASCADE", audit_cascade)
    _run_check(checks, "DISCLOSURE", audit_protocol_disclosure, root)
    failed = [entry for entry in checks if entry.get("status") == "failed"]
    skipped = [entry for entry in checks if entry.get("status") == "skipped"]
    passed = [entry for entry in checks if entry.get("status") == "ok"]
    if failed:
        gate = "NO_GO"
    elif skipped:
        gate = "GO_WITH_SKIPS"
    else:
        gate = "GO"
    return {
        "schema": SCHEMA,
        "audit_version": AUDIT_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "issue_number": contract.ISSUE_NUMBER,
        "base_sha": contract.BASE_SHA,
        "results_dir": root,
        "budget_json": protocol,
        "checks": checks,
        "n_checks": len(checks),
        "n_passed": len(passed),
        "n_failed": len(failed),
        "n_skipped": len(skipped),
        "failed_checks": [entry.get("check") for entry in failed],
        "skipped_checks": [entry.get("check") for entry in skipped],
        "gate": gate,
        "evidence_scope": contract.EVIDENCE_SCOPE,
        "physics_validated": contract.PHYSICS_VALIDATED,
        "aerodynamic_evaluations": 0,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="A5 independent audit for CMTE2 (read only).")
    parser.add_argument("--results", default=None, help="results/cmte2 root")
    parser.add_argument("--budget-json", default=None, help="path to cmte_2_budget_and_protocol.json")
    parser.add_argument("--output", default=None, help="where to write the audit report")
    arguments = parser.parse_args(argv)
    report = run_audit(arguments.results, budget_json=arguments.budget_json)
    output = arguments.output or os.path.join(arguments.results or os.path.join(REPO_ROOT, "results", "cmte2"), "review", "a5_audit.json")
    directory = os.path.dirname(os.path.abspath(output))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    text = json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    with open(output, "w", encoding="utf-8") as handle:
        handle.write(text)
    print("[A5] gate=%s passed=%d failed=%d skipped=%d" % (report["gate"], report["n_passed"], report["n_failed"], report["n_skipped"]))
    for entry in report["checks"]:
        print("[A5] %-14s %-8s %s" % (entry.get("check"), entry.get("status"), entry.get("reason", "")))
    print("[A5] wrote %s" % (output,))
    return 0 if report["gate"] != "NO_GO" else 1


if __name__ == "__main__":
    raise SystemExit(main())
