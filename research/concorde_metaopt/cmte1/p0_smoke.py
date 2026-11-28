"""CMTE1 P0 controlled smoke: 32 charged low-speed evaluations.

Purpose (issue #17 section 8.1): before spending the stage matrix, prove on a
tiny charged batch that the fixed-alpha low-speed path is sane - the solver
returns finite CL, the reference area never moves off 358.25 m2, the lift
identity is reproducible, fixed spanwise twist actually changes CL, and the
ledger books every attempt (including failures) into stage P0.

Nothing here is a result about the research question; it is a gate.
"""

from __future__ import annotations

import csv
import json
import os
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import contract, ledger as ledger_mod, tasks as tasks_mod

SCHEMA = "cmte1.p0_smoke.v1"
P0_SMOKE_VERSION = "1.0.0"
SMOKE_EVALUATIONS = 32

SMOKE_CONDITIONS: Tuple[Tuple[float, float], ...] = (
    (3.0, -1.0),
    (5.0, -1.0),
    (7.0, 1.0),
    (8.0, 2.0),
)


class SmokeError(RuntimeError):
    """Raised when the P0 smoke batch violates a contract invariant."""


def smoke_designs(count: int = 8, seed: int = 20261129) -> List[Dict[str, float]]:
    """Baseline plus a deterministic spread of the four active dimensions."""
    baseline = {name: float(bounds[2]) for name, bounds in contract.DESIGN_BOUNDS.items()}
    designs: List[Dict[str, float]] = [dict(baseline)]
    spanned = tasks_mod.sample_designs(max(0, int(count) - 1), seed=seed, method="lhs")
    designs.extend(spanned)
    if len(designs) != int(count):
        raise SmokeError("smoke design count mismatch")
    return designs


def run_p0_smoke(
    evaluator: Any,
    ledger: ledger_mod.CMTE1Ledger,
    *,
    evaluations: int = SMOKE_EVALUATIONS,
    lattice: Tuple[int, int] = (20, 10),
    seed: int = 20261129,
    results_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Evaluate a small design set across four task conditions in stage P0."""
    conditions = list(SMOKE_CONDITIONS)
    per_task = int(evaluations) // len(conditions)
    if per_task * len(conditions) != int(evaluations):
        raise SmokeError("smoke budget must divide evenly across the conditions")
    designs = smoke_designs(per_task, seed=seed)
    rows: List[Dict[str, Any]] = []
    started = time.time()
    for alpha_deg, twist_deg in conditions:
        task = tasks_mod.CMTETask(
            task_id="p0_a%02d_t%02d" % (int(round(alpha_deg * 10)), int(round(twist_deg * 10))),
            alpha_deg=float(alpha_deg),
            fixed_spanwise_twist_deg=float(twist_deg),
            split="p0",
            stratum="pilot",
        )
        for index, design in enumerate(designs):
            record = evaluator.evaluate(
                design,
                alpha_deg=task.alpha_deg,
                fixed_spanwise_twist_deg=task.fixed_spanwise_twist_deg,
                task_id=task.task_id,
                purpose="p0_smoke",
                ledger=ledger,
                stage="P0",
                use_cache=False,
            )
            row = {
                "task_id": task.task_id,
                "alpha_deg": task.alpha_deg,
                "fixed_spanwise_twist_deg": task.fixed_spanwise_twist_deg,
                "design_index": index,
                "design": dict(record["design"]),
                "status": record["status"],
                "cl": record.get("cl"),
                "objective": record.get("objective"),
                "sref_m2": record.get("sref_m2"),
                "cref_m": record.get("cref_m"),
                "bref_m": record.get("bref_m"),
                "dynamic_pressure_pa": record.get("dynamic_pressure_pa"),
                "lift_n": record.get("lift_n"),
                "wing_section_twists_deg": record.get("wing_section_twists_deg"),
                "alpha_solver_used": record.get("alpha_solver_used"),
                "wall_seconds": record.get("wall_seconds"),
                "diagnostics": record.get("diagnostics"),
            }
            rows.append(row)
    elapsed = time.time() - started
    summary = summarise_smoke(rows, elapsed)
    summary["ledger"] = ledger.summary()
    if results_dir:
        write_smoke_artifacts(results_dir, rows, summary)
    return {"schema": SCHEMA, "version": P0_SMOKE_VERSION, "rows": rows, "summary": summary}


def summarise_smoke(rows: Sequence[Dict[str, Any]], elapsed: float) -> Dict[str, Any]:
    """Check the invariants the P0 gate is supposed to verify."""
    if not rows:
        raise SmokeError("P0 smoke produced no rows")
    valid = [row for row in rows if row["status"] == "VALID"]
    failed = [row for row in rows if row["status"] != "VALID"]
    area_bad = [
        row
        for row in valid
        if abs(float(row["sref_m2"]) - contract.REFERENCE_AREA_M2) > 1e-6
    ]
    alpha_solver_rows = [row for row in rows if row["alpha_solver_used"]]
    lift_bad: List[Dict[str, Any]] = []
    for row in valid:
        lift_n = row.get("lift_n")
        if lift_n is None:
            lift_bad.append(row)
            continue
        expected = float(row["dynamic_pressure_pa"]) * float(row["sref_m2"]) * float(row["cl"])
        if abs(float(lift_n) - expected) > 1e-6 * max(1.0, abs(expected)):
            lift_bad.append(row)
    twist_signature = [
        tuple(float(value) for value in row["wing_section_twists_deg"])
        for row in rows
        if row.get("wing_section_twists_deg")
    ]
    twist_uniform = all(len(set(signature)) == 1 for signature in twist_signature) if twist_signature else False
    by_condition: Dict[str, Dict[str, Any]] = {}
    for row in valid:
        key = "%s" % (row["task_id"],)
        bucket = by_condition.setdefault(key, {"cl_values": [], "alpha_deg": row["alpha_deg"], "twist": row["fixed_spanwise_twist_deg"]})
        bucket["cl_values"].append(float(row["cl"]))
    condition_summary = {
        key: {
            "alpha_deg": value["alpha_deg"],
            "fixed_spanwise_twist_deg": value["twist"],
            "n_valid": len(value["cl_values"]),
            "cl_min": min(value["cl_values"]),
            "cl_max": max(value["cl_values"]),
            "cl_mean": sum(value["cl_values"]) / len(value["cl_values"]),
        }
        for key, value in by_condition.items()
    }
    baseline = [row for row in valid if int(row["design_index"]) == 0]
    baseline_by_condition = {row["task_id"]: float(row["cl"]) for row in baseline}
    checks = {
        "all_rows_valid": len(failed) == 0,
        "reference_area_held": len(area_bad) == 0,
        "lift_identity_holds": len(lift_bad) == 0,
        "alpha_not_resolved": len(alpha_solver_rows) == 0,
        "twist_uniform_across_sections": bool(twist_uniform),
        "alpha_increases_lift": _alpha_increases_cl(condition_summary),
    }
    return {
        "schema": SCHEMA,
        "version": P0_SMOKE_VERSION,
        "evaluations": len(rows),
        "n_valid": len(valid),
        "n_failed": len(failed),
        "failed_task_ids": [row["task_id"] for row in failed],
        "wall_seconds": elapsed,
        "checks": checks,
        "passed": bool(all(checks.values())),
        "conditions": condition_summary,
        "baseline_cl_by_condition": baseline_by_condition,
        "cl_min": min(float(row["cl"]) for row in valid) if valid else None,
        "cl_max": max(float(row["cl"]) for row in valid) if valid else None,
        "mach": contract.MACH,
        "altitude_m": contract.ALTITUDE_M,
        "reference_area_m2": contract.REFERENCE_AREA_M2,
    }


def _alpha_increases_cl(condition_summary: Dict[str, Dict[str, Any]]) -> bool:
    """At fixed twist the mean CL must not fall as alpha rises."""
    by_twist: Dict[float, List[Tuple[float, float]]] = {}
    for value in condition_summary.values():
        by_twist.setdefault(float(value["fixed_spanwise_twist_deg"]), []).append(
            (float(value["alpha_deg"]), float(value["cl_mean"]))
        )
    pairs = 0
    for samples in by_twist.values():
        samples.sort()
        for previous, current in zip(samples, samples[1:]):
            pairs += 1
            if current[1] < previous[1] - 1e-9:
                return False
    return pairs > 0


def write_smoke_artifacts(
    results_dir: str, rows: Sequence[Dict[str, Any]], summary: Dict[str, Any]
) -> None:
    """Persist the raw rows, a CSV table and the machine summary."""
    os.makedirs(results_dir, exist_ok=True)
    with open(os.path.join(results_dir, "p0_smoke_rows.json"), "w", encoding="utf-8") as handle:
        json.dump(list(rows), handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    with open(os.path.join(results_dir, "p0_smoke_summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    fieldnames = [
        "task_id",
        "alpha_deg",
        "fixed_spanwise_twist_deg",
        "design_index",
        "status",
        "cl",
        "objective",
        "sref_m2",
        "lift_n",
        "wall_seconds",
        "design_aspect_ratio",
        "design_sweep_1",
        "design_span_location_2",
        "design_chord_ratio_2",
    ]
    with open(os.path.join(results_dir, "p0_smoke_rows.csv"), "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            flat = {key: row.get(key) for key in fieldnames}
            for name in contract.ACTIVE_DESIGN_VARIABLES:
                flat["design_" + name] = row["design"].get(name)
            writer.writerow(flat)
