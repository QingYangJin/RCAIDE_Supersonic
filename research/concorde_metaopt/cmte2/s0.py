"""CMTE2 stage S0: evaluator regression and numerical smoke on the frozen carrier.

S0 is the only CMTE2 stage that is allowed to spend aerodynamic budget before the
protocol is frozen, and it exists to *prove the carrier did not move* after the
campaign fork: the CMTE1 evaluator, design schema, reference area and lift identity
must reproduce exactly, and the newly frozen 24 test conditions must evaluate
cleanly.  No learning arm is touched here, so S0 cannot bias any comparison.

Two batches:

1. ``run_reproducibility`` re-evaluates the *recorded* CMTE1 P0 rows (8 designs x 4
   conditions = 32 attempts) and demands that CL match the published values to
   1e-9.  This is a bit-level regression on the physical carrier.
2. ``run_new_condition_smoke`` evaluates 4 designs at each of the 24 frozen CMTE2
   test conditions (96 attempts) and checks the contract invariants that the
   carrier must never violate: frozen reference area, lift identity, direct alpha
   input, uniform twist.

Both batches charge the CMTE2 ledger under stage ``S0`` (cap 512).
"""

from __future__ import annotations

import json
import math
import os
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import contract, split as split_mod
from ..cmte1 import contract as contract1
from ..cmte1 import tasks as task_mod

SCHEMA = "cmte2.s0.v1"
S0_VERSION = "1.0.0"
REGRESSION_TOLERANCE = 1e-9
REFERENCE_AREA_TOLERANCE_M2 = 1e-6
REPRODUCIBILITY_DESIGNS = 4
NEW_CONDITION_DESIGNS = 4


class S0Error(RuntimeError):
    """Raised when the S0 regression or smoke batch breaks a carrier invariant."""


def cmte1_p0_rows_path(repo_root: str) -> str:
    return os.path.join(repo_root, "results", "cmte1", "p0_smoke", "p0_smoke_rows.json")


def load_cmte1_p0_rows(repo_root: str) -> List[Dict[str, Any]]:
    """Read the published CMTE1 P0 rows that S0 must reproduce."""
    path = cmte1_p0_rows_path(repo_root)
    if not os.path.isfile(path):
        raise S0Error("the CMTE1 P0 row file is missing: %s" % (path,))
    with open(path, "r", encoding="utf-8") as handle:
        rows = json.load(handle)
    if not isinstance(rows, list) or not rows:
        raise S0Error("the CMTE1 P0 row file is empty: %s" % (path,))
    for row in rows:
        for key in ("task_id", "alpha_deg", "fixed_spanwise_twist_deg", "design", "cl", "status"):
            if key not in row:
                raise S0Error("CMTE1 P0 row is missing %r" % (key,))
    return rows


def _reproduction_tolerances(reference: float) -> float:
    return REGRESSION_TOLERANCE * max(1.0, abs(float(reference)))


def run_reproducibility(
    evaluator: Any,
    ledger: Any,
    rows: Sequence[Mapping[str, Any]],
    *,
    use_cache: bool = False,
    progress: Optional[Any] = None,
) -> Dict[str, Any]:
    """Re-evaluate every recorded CMTE1 P0 row and compare CL bit-for-bit."

    The recorded rows are the target, not a regeneration: re-deriving them from the
    design sampler would test the sampler, whereas the campaign needs to know that
    the *carrier* still returns the published numbers.
    """
    if not rows:
        raise S0Error("no CMTE1 P0 rows to reproduce")
    started = time.time()
    reproductions: List[Dict[str, Any]] = []
    worst = 0.0
    mismatches: List[Dict[str, Any]] = []
    for index, row in enumerate(rows):
        record = evaluator.evaluate(
            dict(row["design"]),
            alpha_deg=float(row["alpha_deg"]),
            fixed_spanwise_twist_deg=float(row["fixed_spanwise_twist_deg"]),
            task_id=str(row["task_id"]),
            purpose="s0_reproducibility",
            ledger=ledger,
            stage="S0",
            use_cache=use_cache,
        )
        reference = row.get("cl")
        observed = record.get("cl")
        delta = (
            abs(float(observed) - float(reference))
            if observed is not None and reference is not None
            else float("inf")
        )
        tolerance = _reproduction_tolerances(reference) if reference is not None else 0.0
        ok = bool(record.get("status") == "VALID" and delta <= tolerance)
        worst = max(worst, delta if math.isfinite(delta) else float("inf"))
        entry = {
            "index": index,
            "task_id": str(row["task_id"]),
            "alpha_deg": float(row["alpha_deg"]),
            "fixed_spanwise_twist_deg": float(row["fixed_spanwise_twist_deg"]),
            "design_index": int(row.get("design_index", -1)),
            "reference_cl": reference,
            "observed_cl": observed,
            "abs_delta": delta,
            "tolerance": tolerance,
            "status": record.get("status"),
            "ok": ok,
        }
        reproductions.append(entry)
        if not ok:
            mismatches.append(entry)
        if progress is not None and (index + 1) % 8 == 0:
            progress("reproduced %d/%d CMTE1 P0 rows" % (index + 1, len(rows)))
    elapsed = time.time() - started
    return {
        "schema": SCHEMA,
        "batch": "REPRODUCIBILITY",
        "n_rows": len(reproductions),
        "n_ok": len(reproductions) - len(mismatches),
        "n_mismatch": len(mismatches),
        "worst_abs_delta": worst,
        "tolerance": REGRESSION_TOLERANCE,
        "elapsed_seconds": elapsed,
        "mismatches": mismatches,
        "rows": reproductions,
    }


def smoke_designs(count: int = NEW_CONDITION_DESIGNS, *, seed: int = 20261216) -> List[Dict[str, float]]:
    """Baseline plus a deterministic LHS spread of the four active dimensions."""
    baseline = {name: float(bounds[2]) for name, bounds in contract.DESIGN_BOUNDS.items()}
    designs: List[Dict[str, float]] = [dict(baseline)]
    designs.extend(task_mod.sample_designs(max(0, int(count) - 1), seed=seed, method="lhs"))
    if len(designs) != int(count):
        raise S0Error("smoke design count mismatch")
    return designs


def _check_row(row: Mapping[str, Any]) -> List[str]:
    problems: List[str] = []
    if row.get("status") != "VALID":
        problems.append("status=%r" % (row.get("status"),))
        return problems
    sref = row.get("sref_m2")
    if sref is None or abs(float(sref) - contract.REFERENCE_AREA_M2) > REFERENCE_AREA_TOLERANCE_M2:
        problems.append("reference area moved off 358.25 m2: %r" % (sref,))
    if row.get("alpha_solver_used"):
        problems.append("alpha was resolved instead of supplied")
    twists = row.get("wing_section_twists_deg") or []
    if not twists or len(set(float(value) for value in twists)) != 1:
        problems.append("twist is not uniform across wing sections")
    lift_n = row.get("lift_n")
    dynamic = row.get("dynamic_pressure_pa")
    cl = row.get("cl")
    if lift_n is None or dynamic is None or cl is None or sref is None:
        problems.append("lift identity inputs are missing")
    else:
        expected = float(dynamic) * float(sref) * float(cl)
        if abs(float(lift_n) - expected) > 1e-9 * max(1.0, abs(expected)):
            problems.append("lift identity broken: %r vs %r" % (lift_n, expected))
    return problems


def run_new_condition_smoke(
    evaluator: Any,
    ledger: Any,
    split: Optional[Mapping[str, Any]] = None,
    *,
    designs_per_condition: int = NEW_CONDITION_DESIGNS,
    seed: int = 20261216,
    use_cache: bool = False,
    progress: Optional[Any] = None,
) -> Dict[str, Any]:
    """Evaluate a few designs at every frozen CMTE2 test condition."""
    split = split if split is not None else split_mod.build_split()
    tasks = list(split["test"])
    if not tasks:
        raise S0Error("the frozen split carries no test conditions")
    designs = smoke_designs(designs_per_condition, seed=seed)
    started = time.time()
    rows: List[Dict[str, Any]] = []
    problems: List[Dict[str, Any]] = []
    for task in tasks:
        for index, design in enumerate(designs):
            record = evaluator.evaluate(
                dict(design),
                alpha_deg=task.alpha_deg,
                fixed_spanwise_twist_deg=task.fixed_spanwise_twist_deg,
                task_id=task.task_id,
                purpose="s0_new_condition_smoke",
                ledger=ledger,
                stage="S0",
                use_cache=use_cache,
            )
            entry = {
                "task_id": task.task_id,
                "stratum": getattr(task, "stratum", None),
                "alpha_deg": float(task.alpha_deg),
                "fixed_spanwise_twist_deg": float(task.fixed_spanwise_twist_deg),
                "design_index": index,
                "design": dict(record.get("design") or {}),
                "status": record.get("status"),
                "cl": record.get("cl"),
                "sref_m2": record.get("sref_m2"),
                "dynamic_pressure_pa": record.get("dynamic_pressure_pa"),
                "lift_n": record.get("lift_n"),
                "wing_section_twists_deg": record.get("wing_section_twists_deg"),
                "alpha_solver_used": record.get("alpha_solver_used"),
                "wall_seconds": record.get("wall_seconds"),
                "diagnostics": record.get("diagnostics"),
            }
            row_problems = _check_row(entry)
            entry["problems"] = row_problems
            rows.append(entry)
            if row_problems:
                problems.append({"task_id": task.task_id, "design_index": index, "problems": row_problems})
        if progress is not None:
            progress("smoke %s: %d/%d" % (task.task_id, len(rows), len(tasks) * len(designs)))
    elapsed = time.time() - started
    cl_values = [float(row["cl"]) for row in rows if row.get("cl") is not None]
    return {
        "schema": SCHEMA,
        "batch": "NEW_CONDITION_SMOKE",
        "n_tasks": len(tasks),
        "designs_per_condition": len(designs),
        "n_rows": len(rows),
        "n_valid": sum(1 for row in rows if row.get("status") == "VALID"),
        "n_problems": len(problems),
        "problems": problems,
        "cl_min": min(cl_values) if cl_values else None,
        "cl_max": max(cl_values) if cl_values else None,
        "elapsed_seconds": elapsed,
        "rows": rows,
    }


def run_s0(
    evaluator: Any,
    ledger: Any,
    *,
    repo_root: str,
    split: Optional[Mapping[str, Any]] = None,
    designs_per_condition: int = NEW_CONDITION_DESIGNS,
    progress: Optional[Any] = None,
) -> Dict[str, Any]:
    """Run both S0 batches and assert the charged total equals the attempts made."""
    before = ledger.summary()
    charged_before = int(before["stage_used"].get("S0", 0))
    published = load_cmte1_p0_rows(repo_root)
    reproduction = run_reproducibility(evaluator, ledger, published, progress=progress)
    smoke = run_new_condition_smoke(
        evaluator,
        ledger,
        split,
        designs_per_condition=designs_per_condition,
        progress=progress,
    )
    attempts = int(reproduction["n_rows"]) + int(smoke["n_rows"])
    after = ledger.summary()
    charged = int(after["stage_used"].get("S0", 0)) - charged_before
    if charged != attempts:
        raise S0Error("S0 charged %d attempts for %d evaluations" % (charged, attempts))
    if charged_before + charged > contract.STAGE_BUDGETS["S0"]:
        raise S0Error(
            "S0 spent %d attempts, over the %d cap"
            % (charged_before + charged, contract.STAGE_BUDGETS["S0"])
        )
    if reproduction["n_mismatch"]:
        raise S0Error("the carrier did not reproduce %d CMTE1 P0 rows" % (reproduction["n_mismatch"],))
    if smoke["n_problems"]:
        raise S0Error("the new-condition smoke found %d carrier problems" % (smoke["n_problems"],))
    consistency = ledger.assert_consistent()
    if consistency.get("problems"):
        raise S0Error("ledger is inconsistent: %s" % (consistency["problems"],))
    return {
        "schema": SCHEMA,
        "s0_version": S0_VERSION,
        "campaign_id": contract.CAMPAIGN_ID,
        "base_sha": contract.BASE_SHA,
        "split_fingerprint": split_mod.split_fingerprint(split),
        "stage_cap": contract.STAGE_BUDGETS["S0"],
        "charged_before_batch": charged_before,
        "charged": charged,
        "attempts": attempts,
        "reproducibility": reproduction,
        "new_condition_smoke": smoke,
        "ledger_consistency": consistency,
        "evaluator_provenance": evaluator.provenance() if hasattr(evaluator, "provenance") else {},
        "checks": {
            "cmte1_p0_reproduced": reproduction["n_mismatch"] == 0,
            "new_conditions_valid": smoke["n_problems"] == 0,
            "charged_equals_attempts": charged == attempts,
            "within_stage_cap": charged_before + charged <= contract.STAGE_BUDGETS["S0"],
        },
    }
