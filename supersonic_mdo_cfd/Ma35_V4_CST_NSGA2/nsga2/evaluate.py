"""Candidate evaluation, aerodynamic gates, and geometry replay."""

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

from ma25_mvp.airframe_cli import _write_stl

from .high_speed import diamond_benchmark, high_speed, vorlax
from .model import GRIDS, NAMES, ROOT, assembly, design_at, forebody_grid, low_speed, shock_margin


EVALUATION_ERRORS = (ValueError, ArithmeticError, OSError, subprocess.TimeoutExpired,
                     np.linalg.LinAlgError)


def write_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def append_json(path, data):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(data, allow_nan=False) + "\n")


def prior_point():
    points = json.loads((ROOT / "baseline/prior_pareto.json").read_text(encoding="utf-8"))
    old = next(row["variables"] for row in points if row["id"] == 283)
    return [old["forebody_a0"], 1.15, .8, old["forebody_thickness_m"],
            old["wing_camber_a2_delta"], 0., old["wing_sweep_delta_deg"], 1.]


def grid_check(search, fine, key):
    difference = abs(search[key] - fine[key])
    tolerance = max(.0002 if "cd" in key else .0005, .05 * abs(fine[key]))
    return {"delta": difference, "limit": tolerance, "pass": difference <= tolerance}


def evaluate_into(point, directory, *, refine=False):
    design = design_at(point)
    _, vehicle, checks, geometric = assembly(design, directory)
    fine_forebody = forebody_grid(design, GRIDS["fine"]["forebody"])
    shock_angles = (0, 2, 4)
    angles_high = shock_angles if refine else (2,)
    margins = {str(alpha): shock_margin(fine_forebody, alpha) for alpha in shock_angles}
    constraints = [float(value) for value in geometric] + [-min(margins.values()) / 30., 0.]
    receipt = {"point": list(map(float, point)), "geometry": checks,
               "shock_margins_deg": margins, "constraints": constraints}
    if max(geometric) > 0 or margins["2"] < 0.:
        return {**receipt, "status": "GEOMETRY_OR_SHOCK_CONSTRAINT"}
    if min(margins.values()) < 0.:
        return {**receipt, "status": "OFF_DESIGN_SHOCK_LIMIT"}

    angles_low = (4, 6, 8) if refine else (6,)
    levels = {}
    for label, grid in GRIDS.items():
        if label == "fine" and not refine:
            break
        mesh = fine_forebody if label == "fine" else forebody_grid(design, grid["forebody"])
        low = low_speed(vehicle, design, mesh, grid, angles_low, directory)
        level = {"low": low}
        levels[label] = level
        try:
            level["high"] = high_speed(design, mesh, grid["high"], angles_high,
                                       directory / f"vorlax-{label}")
        except EVALUATION_ERRORS as error:
            constraints[-1] = 1.
            return {**receipt, "status": "HIGH_SPEED_SOLVER_FAILED", "levels": levels,
                    "reason": f"{type(error).__name__}: {error}"}

    level = levels["fine" if refine else "search"]
    high_point = next(row for row in level["high"] if row["alpha"] == 2)
    low_point = next(row for row in level["low"] if row["alpha"] == 6)
    if min(high_point["cl"], high_point["cd"], low_point["cl"]) <= 0:
        constraints[-1] = 1.
        return {**receipt, "levels": levels, "status": "NONPOSITIVE_DESIGN_LOAD"}
    receipt.update(levels=levels, objectives=[high_point["ld"], low_point["cl"]], status="FEASIBLE")
    if refine:
        low_trim = low_speed(vehicle, design, fine_forebody, GRIDS["fine"], (6,), directory,
                             trim=.5)[0]
        vortex = low_speed(vehicle, design, fine_forebody, GRIDS["fine"], angles_low, directory,
                           vortex=True)
        comparisons = {}
        for regime, keys in (("high", ("cl", "cd", "wing_cd_pressure", "forebody_cd_pressure")),
                             ("low", ("cl",))):
            comparisons[regime] = {
                str(fine["alpha"]): {key: grid_check(search, fine, key) for key in keys}
                for search, fine in zip(levels["search"][regime], levels["fine"][regime])
            }
        passed = all(check["pass"] for regime in comparisons.values()
                     for row in regime.values() for check in row.values())
        high_search = next(row for row in levels["search"]["high"] if row["alpha"] == 2)
        low_search = next(row for row in levels["search"]["low"] if row["alpha"] == 6)
        receipt.update(
            status="REFINED" if passed else "GRID_FAILED",
            grid_checks=comparisons,
            objective_grid_deltas=[abs(high_search["ld"] - high_point["ld"]),
                                   abs(low_search["cl"] - low_point["cl"])],
            trim_sensitivity={"trim_m": .5, **grid_check(low_trim, low_point, "cl"),
                              "case": low_trim},
            vortex_sensitivity=vortex,
        )
    return receipt


def evaluate_safe(point, directory, *, refine=False):
    try:
        return evaluate_into(point, directory, refine=refine)
    except EVALUATION_ERRORS as error:
        return {"point": list(map(float, point)), "status": "EVALUATION_FAILED",
                "reason": f"{type(error).__name__}: {error}", "constraints": [0.] * 5 + [1.]}


def evaluate_worker(job):
    key, point, scratch, failures = job
    with TemporaryDirectory(prefix=f"{key[:12]}-", dir=scratch) as name:
        directory = Path(name)
        result = evaluate_safe(point, directory)
        if result["status"] in {"HIGH_SPEED_SOLVER_FAILED", "EVALUATION_FAILED"}:
            failure = Path(failures) / key
            failure.mkdir(exist_ok=True)
            for file in (directory / "vorlax-search").glob("*"):
                if file.is_file():
                    copyfile(file, failure / file.name)
    return {"key": key, **result}


def tunnel_validation(directory):
    source = ROOT / "benchmarks/NASA-TN-D-8247.pdf"
    data = ROOT / "benchmarks/nasa_d8247_cases.json"
    if not source.is_file() or not data.is_file():
        return {"pass": False, "status": "REFERENCE_DATA_MISSING",
                "reason": "NASA TN D-8247 source PDF and verified digitized geometry/drag required"}
    try:
        dataset = json.loads(data.read_text(encoding="utf-8"))
        if dataset["pdf_sha256"].lower() != sha256(source.read_bytes()).hexdigest():
            raise ValueError("Wind tunnel PDF hash mismatch")
        cases = dataset["cases"]
        names = ("flat_55", "flat_76", "warped_76")
        if {case["id"] for case in cases} != set(names) or len(cases) != len(names):
            raise ValueError("Required swept-wing cases are flat_55, flat_76 and warped_76")
        rows = []
        for case in cases:
            mach = float(case["mach"])
            angles = tuple(float(value) for value in case["alpha_deg"])
            if abs(mach - 3.5) > .05 or angles != (0., 2., 4.):
                raise ValueError("Wind tunnel benchmark expects Mach 3.5 +/- 0.05 and alpha 0/2/4")
            if not case["reference_basis"] or not case["figure"]:
                raise ValueError("Wind tunnel benchmark must identify figure and drag corrections")
            sections = tuple(np.asarray(case[name], dtype=float) for name in
                             ("leading", "chord", "x", "upper", "lower", "leading_edge_radii"))
            grid = GRIDS["fine"]["high"]
            computed = vorlax(sections, case["reference"], grid, angles, directory / case["id"], mach)
            published = case["cd_pressure_reference"]
            if len(published) != len(angles):
                raise ValueError("Wind tunnel drag reference count must match alpha")
            for row, target in zip(computed, published):
                target = float(target)
                if not np.isfinite(target) or target <= 0.:
                    raise ValueError("Wind tunnel pressure drag must be finite and positive")
                error = abs(row["cd_pressure"] - target)
                tolerance = max(.001, .15 * abs(target))
                rows.append({**row, "case": case["id"], "cd_reference": target,
                             "figure": case["figure"], "abs_error": error, "limit": tolerance,
                             "pass": error <= tolerance})
        return {"pass": all(row["pass"] for row in rows), "status": "COMPARED", "rows": rows}
    except (*EVALUATION_ERRORS, KeyError, TypeError) as error:
        return {"pass": False, "status": "REFERENCE_OR_SOLVER_ERROR",
                "reason": f"{type(error).__name__}: {error}"}


def gate(directory, control):
    directory.mkdir(parents=True, exist_ok=True)
    try:
        diamond = diamond_benchmark(directory / "diamond", {key: grid["high"] for key, grid in GRIDS.items()})
    except EVALUATION_ERRORS as error:
        diamond = {"solver": {"pass": False, "reason": f"{type(error).__name__}: {error}"}}
    tunnel = tunnel_validation(directory / "wind-tunnel")
    baselines = {}
    for name, point in (("control", control), ("283", prior_point())):
        case_dir = directory / name
        case_dir.mkdir(exist_ok=True)
        baselines[name] = evaluate_safe(point, case_dir, refine=True)
    checks = {
        "diamond": all(row["pass"] for row in diamond.values()),
        "nasa_tunnel": tunnel["pass"],
        **{f"baseline_{name}": (row["status"] == "REFINED" and row["trim_sensitivity"]["pass"])
           for name, row in baselines.items()},
    }
    report = {
        "status": "GATE_PASSED" if all(checks.values()) else "GATE_FAILED",
        "checks": checks, "diamond": diamond, "wind_tunnel": tunnel, "baselines": baselines,
        "formal_evaluations": 0,
    }
    write_json(directory / "gate.json", report)
    return report


def replay(point, directory, expected_hash):
    directory.mkdir(parents=True, exist_ok=True)
    design = design_at(point)
    model, _, checks, _ = assembly(design, directory / "airfoils")
    if checks["hash"] != expected_hash:
        raise ValueError("Replayed geometry differs from the saved hash")
    np.savez_compressed(directory / "airframe.npz", vertices=model.vertices, faces=model.faces,
                        regions=model.regions)
    _write_stl(directory / "airframe.stl", model)
    write_json(directory / "parameters.json", {"variables": dict(zip(NAMES, point)),
               "geometry": checks, "resolved_design": asdict(design)})
