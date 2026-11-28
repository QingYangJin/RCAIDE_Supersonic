
"""S6 geometry delivery: openable .vsp3 files whose solver geometry matches the audit.

For every test task the S6 plan already stores the full 12-value design vector of the
baseline and of the best optimiser candidate.  This module rebuilds those two geometries
with the same code path the evaluator uses (dreal001/geometry/openvsp_model.py), writes
each as a .vsp3, loads the file back into a clean OpenVSP session and compares the
OpenVSP wing parameters with the reference quantities the CDi conversion used.

Scope of the comparison, stated plainly: VSPAERO runs LIFTING_SURFACE_ONLY in this
project, so the aerodynamic model is main wing + vertical tail and the fuselage is a
fixed, excluded body.  A wing+tail .vsp3 is therefore the complete solver geometry, not
a partial aircraft.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

if __package__ in (None, ""):  # python -m entry point
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))

from research.concorde_metaopt.dreal006 import common

PHASE = "s6"
SCHEMA = "dreal006.s6_geometry.v1"
COMPONENTS = ("main_wing", "vertical_tail")
AREA_RTOL = 1e-6
SPAN_RTOL = 1e-6


def _space_order():
    from research.concorde_metaopt.aircraft.design_space import load_design_space

    space = load_design_space(str(common.DESIGN_SPACE_PATH))
    return [variable.name for variable in space.variables]


def _values(x12, order):
    return [float(x12[name]) for name in order]


def _openvsp_metrics(vsp):
    out = {}
    for geom in vsp.FindGeoms():
        name = vsp.GetGeomName(geom)
        out[name] = {
            "total_area_m2": float(vsp.GetParmVal(geom, "TotalArea", "WingGeom")),
            "total_span_m": float(vsp.GetParmVal(geom, "TotalSpan", "WingGeom")),
        }
    return out


def _selections(task):
    baseline = next(d for d in task["designs"] if d["kind"] == "baseline")
    candidates = [d for d in task["designs"] if d["kind"] in ("bo_best", "s5_best")]
    if not candidates:
        raise SystemExit("no optimiser candidate for %s" % task["task_id"])
    best = min(candidates, key=lambda d: float(d["source"]["stored_cdi"]))
    return [("baseline", baseline), ("optimized", best)]


def export_task(vsp, om, task, out_dir, order):
    task_dir = out_dir / task["task_id"]
    task_dir.mkdir(parents=True, exist_ok=True)
    files = []
    for label, design in _selections(task):
        values = _values(design["x12"], order)
        geometry, _space = om._geometry_from_design_vector(values)
        built = om.build_model(vsp, geometry, components=COMPONENTS)
        in_memory = built["metrics"]

        path = task_dir / ("%s.vsp3" % label)
        vsp.WriteVSPFile(str(path), vsp.SET_ALL)
        if not path.is_file() or path.stat().st_size == 0:
            raise SystemExit("OpenVSP did not write %s" % path)
        # Load the file back into a clean model: this is the check that the file, not
        # just the in-memory objects, carries the solver geometry.
        vsp.ClearVSPModel()
        vsp.ReadVSPFile(str(path))
        vsp.Update()
        reread = _openvsp_metrics(vsp)
        vsp.ClearVSPModel()

        sref = float(geometry.wing.area_m2)
        bref = float(geometry.wing.span_m)
        cref = float(geometry.wing.mean_aerodynamic_chord_m)
        wing = reread.get("main_wing") or {}
        area = wing.get("total_area_m2")
        span = wing.get("total_span_m")
        area_rel = None if area is None else abs(area - sref) / sref
        span_rel = None if span is None else abs(span - bref) / bref
        files.append({
            "label": label,
            "path": str(path.relative_to(common.RUN_DIR)).replace("\\", "/"),
            "bytes": path.stat().st_size,
            "sha256": common.sha256_file(path),
            "design_kind": design["kind"],
            "design_label": design["label"],
            "design_source": design["source"],
            "x12": {name: float(value) for name, value in design["x12"].items()},
            "reference": {"sref_m2": sref, "cref_m": cref, "bref_m": bref},
            "openvsp_in_memory": in_memory,
            "openvsp_reread": reread,
            "checks": {
                "sref_rel_diff": area_rel,
                "bref_rel_diff": span_rel,
                "sref_within_tolerance": area_rel is not None and area_rel <= AREA_RTOL,
                "bref_within_tolerance": span_rel is not None and span_rel <= SPAN_RTOL,
                "cref_note": "OpenVSP exposes no MAC parameter; Cref comes from the same "
                             "ConcordeGeometry object that the evaluator used.",
            },
        })
        print("%s %s area %.4f (rel %.2e) span %.4f (rel %.2e)" % (
            task["task_id"], label, area, area_rel, span, span_rel), flush=True)
    return {
        "task_id": task["task_id"],
        "mach": float(task["task"]["mach"]),
        "altitude_m": float(task["task"]["altitude_m"]),
        "lift_target_n": float(task["task"]["lift_target_n"]),
        "j_ref": float(task["j_ref"]),
        "files": files,
    }



def main(argv=None):
    parser = argparse.ArgumentParser(description="Export baseline/optimized .vsp3 for the S6 audit")
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--task-limit", type=int, default=0)
    parser.add_argument("--tasks", nargs="*", default=None)
    parser.add_argument("--openvsp-root", default=None)
    args = parser.parse_args(argv)

    common.apply_phase(PHASE)
    plan = json.loads(common.MANIFEST_PATH.read_text(encoding="utf-8"))
    tasks = list(plan["tasks"])
    if args.tasks:
        wanted = set(args.tasks)
        tasks = [t for t in tasks if t["task_id"] in wanted]
    if args.task_limit:
        tasks = tasks[: int(args.task_limit)]
    if not tasks:
        raise SystemExit("no task selected")

    out_dir = pathlib.Path(args.out_dir) if args.out_dir else (common.DATA_DIR / "geometry")
    out_dir.mkdir(parents=True, exist_ok=True)
    order = _space_order()

    from research.concorde_metaopt.dreal001.geometry import openvsp_model as om

    vsp = om.import_openvsp(args.openvsp_root or om.DEFAULT_OPENVSP_ROOT)
    records = []
    for task in tasks:
        records.append(export_task(vsp, om, task, out_dir, order))
        vsp.ClearVSPModel()

    payload = {
        "schema": SCHEMA,
        "phase": PHASE,
        "created_utc": common.utc_now(),
        "plan_sha256": plan.get("plan_sha256"),
        "solver_scope": {
            "components": list(COMPONENTS),
            "solver_includes_fuselage": False,
            "note": "VSPAERO runs LIFTING_SURFACE_ONLY; the fuselage is a fixed, excluded "
                    "body, so the wing+vertical-tail model is the complete solver geometry.",
        },
        "tolerances": {"sref_rel": AREA_RTOL, "bref_rel": SPAN_RTOL},
        "task_count": len(records),
        "file_count": sum(len(r["files"]) for r in records),
        "tasks": records,
    }
    payload["all_checks_passed"] = all(
        f["checks"]["sref_within_tolerance"] and f["checks"]["bref_within_tolerance"]
        for r in records for f in r["files"])
    manifest_path = common.DATA_DIR / "geometry_manifest.json"
    common.atomic_write_json(manifest_path, payload)
    print(json.dumps({
        "manifest": str(manifest_path),
        "tasks": payload["task_count"],
        "files": payload["file_count"],
        "all_checks_passed": payload["all_checks_passed"],
        "out_dir": str(out_dir),
    }, indent=1, sort_keys=True))
    return 0 if payload["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

