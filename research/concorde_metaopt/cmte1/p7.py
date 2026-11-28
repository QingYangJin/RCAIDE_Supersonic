"""CMTE1 P7: independent numerical re-verification.

Contract (issue #17, sections 5, 8 and 10):

* every arm keeps its own evaluated best configuration, and the real baseline
  stays a deliverable of its own - the re-verification covers all of them, not
  only whatever arm happened to win;
* re-verification is a fresh solve on a fresh evaluator so it cannot be served
  out of the production cache;
* the frozen lattice is re-solved as a determinism check and a second, finer
  verification lattice tells us whether the reported CL differences are larger
  than the numerical resolution;
* the random and boundary controls make sure the comparison is not an artifact
  of picking only the friendly region of the design box.

Frozen P7 matrix (1,536 = the stage cap):

    ARM_BEST        24 test tasks x 8 configurations x 2 lattices  =   384
    ARM_BEST_REPEAT 24 test tasks x 8 configurations (determinism)  =   192
    RANDOM          24 test tasks x 24 random designs               =   576
    BOUNDARY        24 test tasks x 16 box corners                  =   384

The eight configurations per task are the seven route-A arm bests plus the real
baseline, so a weak arm is reported with the same care as a winning one.
"""

from __future__ import annotations

import glob
import json
import os
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from research.concorde_metaopt.cmte1 import contract
from research.concorde_metaopt.cmte1 import tasks as task_mod

SCHEMA = "cmte1.p7.v1"
P7_VERSION = "1.0.0"
STAGE = "P7"
PRODUCTION_LATTICE = (20, 10)
VERIFICATION_LATTICE = (28, 14)
RANDOM_PER_TASK = 24
BOUNDARY_DESIGNS = 16
CONFIG_COUNT = len(contract.ROUTE_A_ARMS) + 1
ARM_BEST_PER_TASK = CONFIG_COUNT * 2

P7_SPLIT = {
    "ARM_BEST": contract.N_TEST_TASKS * ARM_BEST_PER_TASK,
    "ARM_BEST_REPEAT": contract.N_TEST_TASKS * CONFIG_COUNT,
    "RANDOM": contract.N_TEST_TASKS * RANDOM_PER_TASK,
    "BOUNDARY": contract.N_TEST_TASKS * BOUNDARY_DESIGNS,
}


class P7Error(RuntimeError):
    """Raised when the re-verification matrix would break the frozen budget."""


def assert_p7_budget() -> Dict[str, Any]:
    """The frozen decomposition must add up to the P7 cap, exactly."""
    total = int(sum(P7_SPLIT.values()))
    cap = int(contract.STAGE_BUDGETS[STAGE])
    if total != cap:
        raise P7Error("P7 decomposition sums to %d, frozen cap is %d" % (total, cap))
    return {
        "stage": STAGE,
        "split": dict(P7_SPLIT),
        "total": total,
        "cap": cap,
        "formula": "24*8*2 + 24*8 + 24*24 + 24*16",
    }


def baseline_design() -> Dict[str, float]:
    """The real 4-D baseline, taken from the frozen bounds and never from a corner."""
    return {
        name: float(contract.DESIGN_BOUNDS[name][2])
        for name in contract.ACTIVE_DESIGN_VARIABLES
    }


def boundary_designs() -> List[Dict[str, float]]:
    """The sixteen corners of the 4-D unit box, in a fixed order."""
    corners: List[Dict[str, float]] = []
    for mask in range(BOUNDARY_DESIGNS):
        feature = [1.0 if (mask >> bit) & 1 else 0.0 for bit in range(4)]
        corners.append(task_mod.design_from_feature(feature))
    return corners


def random_designs(task: Any, *, count: int = RANDOM_PER_TASK, seed: int = 20261129) -> List[Dict[str, float]]:
    """A per-task seeded random control set, independent of the P1/P4 lattices."""
    local = seed + int(task_mod.task_fingerprint(task)[:6], 16) % 100000
    return task_mod.sample_designs(int(count), seed=local, method="lhs")


def _trajectory_path(p4_root: str, task_id: str, arm: str, seed: int) -> str:
    return os.path.join(p4_root, "trajectories", "%s__%s__%d.json" % (task_id, arm, int(seed)))


def load_arm_bests(
    p4_root: str,
    split: Mapping[str, Sequence[Any]],
    *,
    seeds: Sequence[int] = contract.MODEL_SEEDS,
) -> Dict[str, List[Dict[str, Any]]]:
    """Best evaluated design per (test task, arm), read from the frozen P4 traces.

    The seed is not a task: the best configuration of an arm on a task is the
    best over its paired seeds, and the winning seed is recorded rather than
    silently averaged away.
    """
    best: Dict[str, List[Dict[str, Any]]] = {}
    missing: List[str] = []
    for task in list(split["test"]):
        rows: List[Dict[str, Any]] = []
        for arm in contract.ROUTE_A_ARMS:
            candidate: Optional[Dict[str, Any]] = None
            for seed in seeds:
                path = _trajectory_path(p4_root, task.task_id, arm, seed)
                if not os.path.exists(path):
                    missing.append(path)
                    continue
                with open(path, "r", encoding="utf-8") as handle:
                    payload = json.load(handle)
                for row in payload.get("history") or []:
                    if row.get("cl") is None or row.get("status") != contract.STATUS_VALID:
                        continue
                    value = float(row["cl"])
                    if candidate is None or value > float(candidate["cl"]):
                        candidate = {
                            "arm": arm,
                            "seed": int(seed),
                            "design": dict(row["design"]),
                            "cl": value,
                            "index": int(row["index"]),
                        }
            if candidate is None:
                raise P7Error("no VALID P4 row for %s / %s" % (task.task_id, arm))
            rows.append(candidate)
        rows.append(
            {"arm": "BASELINE", "seed": -1, "design": baseline_design(), "cl": None, "index": -1}
        )
        best[task.task_id] = rows
    if missing:
        raise P7Error("P4 trajectories missing: %d files, first %r" % (len(missing), missing[0]))
    return best


def _evaluate(
    evaluator: Any,
    ledger: Any,
    task: Any,
    design: Mapping[str, float],
    *,
    purpose: str,
) -> Dict[str, Any]:
    return evaluator.evaluate(
        design,
        alpha_deg=float(task.alpha_deg),
        fixed_spanwise_twist_deg=float(task.fixed_spanwise_twist_deg),
        task_id=task.task_id,
        purpose=purpose,
        ledger=ledger,
        stage=STAGE,
        use_cache=False,
    )


def run_p7(
    split: Mapping[str, Sequence[Any]],
    ledger: Any,
    root_dir: str,
    evaluators: Mapping[Tuple[int, int], Any],
    *,
    p4_root: str,
    require_full_cap: bool = True,
    progress: Optional[Any] = None,
) -> Dict[str, Any]:
    """Run the frozen P7 re-verification matrix with the real solver in the loop."""
    budget = assert_p7_budget()
    cap = int(budget["cap"])
    for lattice in (PRODUCTION_LATTICE, VERIFICATION_LATTICE):
        if lattice not in evaluators:
            raise P7Error("no evaluator registered for lattice %r" % (lattice,))
    tasks = list(split["test"])
    if len(tasks) != contract.N_TEST_TASKS:
        raise P7Error("P7 needs %d test tasks, got %d" % (contract.N_TEST_TASKS, len(tasks)))
    os.makedirs(root_dir, exist_ok=True)
    best = load_arm_bests(p4_root, split)

    rows: List[Dict[str, Any]] = []
    done = 0
    total = cap

    def _push(record: Dict[str, Any], kind: str, task: Any, label: str) -> None:
        nonlocal done
        record = dict(record)
        record["schema"] = SCHEMA
        record["p7_version"] = P7_VERSION
        record["stage"] = STAGE
        record["control_kind"] = kind
        record["label"] = label
        record["task_stratum"] = getattr(task, "stratum", None)
        rows.append(record)
        done += 1
        if progress is not None:
            progress(
                {
                    "stage": STAGE,
                    "done": done,
                    "total": total,
                    "task_id": task.task_id,
                    "kind": kind,
                    "label": label,
                    "charged": int(ledger.per_stage_charged.get(STAGE, 0)),
                }
            )

    for task in tasks:
        configs = best[task.task_id]
        table: Dict[str, Any] = {}
        for entry in configs:
            label = str(entry["arm"])
            values: Dict[str, Any] = {}
            for lattice in (PRODUCTION_LATTICE, VERIFICATION_LATTICE):
                record = _evaluate(
                    evaluators[lattice],
                    ledger,
                    task,
                    entry["design"],
                    purpose="reverify",
                )
                key = "%dx%d" % lattice
                values[key] = record.get("cl")
                _push(record, "ARM_BEST", task, "%s@%s" % (label, key))
            table[label] = {
                "design": dict(entry["design"]),
                "p4_best_cl": entry["cl"],
                "p4_seed": entry["seed"],
                "cl_by_lattice": values,
            }
        # Determinism: the same design solved twice on the production lattice.
        for entry in configs:
            label = str(entry["arm"])
            record = _evaluate(
                evaluators[PRODUCTION_LATTICE], ledger, task, entry["design"], purpose="reverify_repeat"
            )
            values = table[label]["cl_by_lattice"]
            first = values.get("%dx%d" % PRODUCTION_LATTICE)
            repeat = record.get("cl")
            values["repeat"] = repeat
            table[label]["deterministic"] = (
                first is not None
                and repeat is not None
                and abs(float(first) - float(repeat)) <= 1e-12
            )
            _push(record, "ARM_BEST_REPEAT", task, label)
        for design in random_designs(task):
            feature = task_mod.design_feature(design)
            record = _evaluate(evaluators[PRODUCTION_LATTICE], ledger, task, design, purpose="reverify_random")
            _push(record, "RANDOM", task, "%.9f" % float(np.sum(feature)))
        for design in boundary_designs():
            record = _evaluate(evaluators[PRODUCTION_LATTICE], ledger, task, design, purpose="reverify_boundary")
            _push(record, "BOUNDARY", task, ",".join("%.1f" % v for v in task_mod.design_feature(design)))
        path = os.path.join(root_dir, "tasks", "%s.json" % task.task_id)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(table, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

    charged = int(ledger.per_stage_charged.get(STAGE, 0))
    if charged > cap:
        raise P7Error("P7 charged %d, frozen cap is %d" % (charged, cap))
    if require_full_cap and charged != cap:
        raise P7Error("P7 charged %d, frozen cap is %d" % (charged, cap))
    return {
        "schema": SCHEMA,
        "p7_version": P7_VERSION,
        "stage": STAGE,
        "charged": charged,
        "budget": budget,
        "n_tasks": len(tasks),
        "production_lattice": list(PRODUCTION_LATTICE),
        "verification_lattice": list(VERIFICATION_LATTICE),
        "summary": summarise_p7(rows),
        "arm_best": best,
        "rows": rows,
    }


def summarise_p7(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Numeric-resolution diagnostics that the write-up has to quote."""
    by_kind: Dict[str, int] = {}
    valid = 0
    failed = 0
    for row in rows:
        by_kind[str(row.get("control_kind"))] = by_kind.get(str(row.get("control_kind")), 0) + 1
        if row.get("status") == contract.STATUS_VALID:
            valid += 1
        else:
            failed += 1
    repeats = [row for row in rows if row.get("control_kind") == "ARM_BEST_REPEAT"]
    determinism = [
        1.0
        if row.get("status") == contract.STATUS_VALID
        else 0.0
        for row in repeats
    ]
    area = [
        float(row["sref_m2"])
        for row in rows
        if row.get("sref_m2") is not None
    ]
    return {
        "schema": SCHEMA,
        "n_rows": len(rows),
        "n_valid": valid,
        "n_failed": failed,
        "rows_by_kind": by_kind,
        "repeat_rows": len(repeats),
        "reference_area_min_m2": float(min(area)) if area else None,
        "reference_area_max_m2": float(max(area)) if area else None,
    }
