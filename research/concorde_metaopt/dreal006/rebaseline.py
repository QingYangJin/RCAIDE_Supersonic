
"""Measure the frozen-baseline reference CDi that S1-S5 never actually evaluated.

The S1/S2 design banks labelled the all-lower-bound corner of the active box as
"anchor-baseline" (design_bank.py used np.zeros(5) instead of the baseline's unit
coordinates), so every \`j_ref\` in data/s1/labels_manifest.json and
data/s2/labels_manifest.json is the drag of that corner, not of the frozen baseline.
Search dynamics are unaffected, because the reference only rescales the per-task
objective monotonically, but every reported "relative improvement" is measured
against the wrong aircraft.

The S6 audit already evaluated the true 12-variable frozen baseline at 20x10 for all
12 sealed test tasks.  The S3 dev tasks (4 validation tasks) were never audited, so
this module measures them directly at the production lattice and writes one
reference table used by the S6 and M4 analyses.  Costs are charged to the S6
allowance and recorded here.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))

from research.concorde_metaopt.dreal006 import common

SCHEMA = "dreal006.baseline_reference.v1"
LATTICE = (20, 10)
DEV_TASKS = (
    "DREAL006-VAL-M170-L0090",
    "DREAL006-VAL-M190-L0108",
    "DREAL006-VAL-M210-L0090",
    "DREAL006-VAL-M230-L0108",
)


def _design_id(active_names, values):
    payload = common.canonical_json([
        list(active_names),
        ["%.12g" % float(values[name]) for name in active_names],
    ])
    return common.sha256_text(payload)[:16]


def _baseline_design(active_names, bounds):
    active = {name: float(bounds[name]["baseline"]) for name in active_names}
    return active, _design_id(active_names, active)


def _s6_baseline_cdi(task_id, lattice="20x10"):
    """Reuse the S6 audit baseline measurement when it exists and is VALID."""
    raw_dir = common.RUN_DIR / "data" / "s6" / "raw"
    path = raw_dir / ("%s.jsonl" % task_id)
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("design_kind") == "baseline" and row.get("lattice") == lattice:
            if row.get("status") == "VALID" and row.get("cdi"):
                return row
    return None


def _evaluate_baseline(task, active_names, bounds):
    from research.concorde_metaopt.dreal006 import online_bo

    backend, solve_state = online_bo._build_backend(task, active_names)
    original_solve = backend._solve

    def guarded_solve(*args, **kwargs):
        if solve_state["used"] >= common.MAX_INNER_SOLVES_PER_EVAL:
            raise RuntimeError("inner VLM solve budget 16 exceeded")
        solve_state["used"] += 1
        return original_solve(*args, **kwargs)

    backend._solve = guarded_solve
    solve_state["used"] = 0
    active, design_id = _baseline_design(active_names, bounds)
    x12 = {name: float(bounds[name]["baseline"]) for name in bounds}
    result = backend.evaluate(x12, purpose="s6-baseline-reference")
    return {
        "design_id": design_id,
        "active": active,
        "x12": x12,
        "status": result.get("status"),
        "cdi": result.get("objective"),
        "alpha_deg": result.get("alpha_deg"),
        "lift_residual": result.get("lift_residual"),
        "inner_solves": int(solve_state["used"]),
        "wall_seconds": result.get("wall_seconds"),
        "diagnostics": result.get("diagnostics"),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Frozen-baseline CDi reference")
    parser.add_argument("--tasks", nargs="*", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    common.apply_phase("s6")
    family = common.load_task_family()
    subspace = common.load_active_subspace()
    bounds = common.load_design_bounds()
    active_names = list(subspace["active_names"])
    by_id = {t["task_id"]: t for t in family["tasks"]}

    out_path = pathlib.Path(args.out) if args.out else (common.RUN_DIR / "data" / "m4" / "baseline_reference.json")
    existing = {}
    if out_path.exists() and not args.force:
        existing = json.loads(out_path.read_text(encoding="utf-8")).get("per_task", {})

    requested = args.tasks if args.tasks else sorted(set(DEV_TASKS) | {t for t in by_id if by_id[t]["split"] == "test"})
    per_task = dict(existing)
    charged = 0
    inner_total = 0
    for task_id in requested:
        if task_id in per_task and not args.force:
            continue
        task = by_id.get(task_id)
        if task is None:
            raise SystemExit("unknown task %s" % task_id)
        reused = _s6_baseline_cdi(task_id)
        if reused is not None:
            per_task[task_id] = {
                "cdi": reused["cdi"],
                "status": reused["status"],
                "source": "s6_audit_record",
                "lattice": reused["lattice"],
                "design_id": reused.get("design_id"),
                "charged": 0,
            }
            print("%s reuse s6 %.8g" % (task_id, reused["cdi"]))
            continue
        measured = _evaluate_baseline(task, active_names, bounds)
        charged += 1
        inner_total += measured["inner_solves"]
        measured["source"] = "rebaseline_eval"
        measured["lattice"] = "%dx%d" % LATTICE
        measured["charged"] = 1
        per_task[task_id] = measured
        print("%s measured %.8g status=%s" % (task_id, measured.get("cdi") or float("nan"), measured["status"]))

    payload = {
        "schema": SCHEMA,
        "created_utc": common.utc_now(),
        "lattice": "%dx%d" % LATTICE,
        "per_task": per_task,
        "counts": {
            "tasks": len(per_task),
            "measured_now": charged,
            "reused_from_s6": sum(1 for v in per_task.values() if v.get("source") == "s6_audit_record"),
            "inner_solves_now": inner_total,
        },
        "note": (
            "CDi of the 12-variable frozen baseline (all variables at design_space baseline) at the "
            "production 20x10 lattice. S1-S5 used the all-lower-bound corner as j_ref because "
            "design_bank.py used np.zeros(5) for the 'anchor-baseline' unit vector; this table is the "
            "correct denominator for relative improvement."
        ),
        "design_bank_fix": "design_bank.py anchor-baseline now uses (baseline-lower)/(upper-lower).",
    }
    pathlib.Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    common.atomic_write_json(out_path, payload)
    print("wrote %s charged=%d inner=%d tasks=%d" % (out_path, charged, inner_total, len(per_task)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

