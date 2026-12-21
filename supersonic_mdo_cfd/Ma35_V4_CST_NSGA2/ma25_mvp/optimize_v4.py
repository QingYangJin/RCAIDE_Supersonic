"""Constrained differential evolution for the saved Ma35 v4 primary airframe."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from importlib.metadata import version
from itertools import combinations
import json
import math
import os
from pathlib import Path
import platform

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.optimize import NonlinearConstraint, differential_evolution
from scipy.stats import qmc

from .aero import _shock_limit, analyze_forebody
from .airframe import BodyCST, CargoBox, Junction, generate_airframe
from .geometry import GeometryConfig, VerticalEnvelope, generate_forebody
from .vsp_baseline import VspWing
from .wing import Flow, Reference, analyze_wing, build_vsp_wing
from .wing_cst import WingCST


NAMES = ("forebody_a0", "forebody_thickness_m", "wing_camber_a2_delta", "wing_sweep_delta_deg")
BOUNDS = ((0.1, 1.0), (1.6, 2.0), (-0.015, 0.015), (-3.0, 3.0))
BASELINE = (1.0, 2.0, 0.0, 0.0)
CONTROL = (0.1, 2.0, 0.0, 0.0)
ANGLES = (0, 2, 4)
MACH = 3.5
SUBSONIC_MACH = 0.3
FOREBODY_GRID = ((121, 161), (121, 321))
WING_GRID = ((45, 20), (60, 30))
POPULATION = 16
SEAM_MAX_DEG = 2.0
POSITION_TOL_M = 1e-8


def _write_json(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _hash(path):
    return sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class Design:
    forebody: GeometryConfig
    cargo: CargoBox
    body: BodyCST
    junction: Junction
    airfoil: WingCST
    wing: VspWing

    @classmethod
    def load(cls, baseline):
        params = json.loads((baseline / "parameters.json").read_text(encoding="utf-8"))
        receipt = json.loads((baseline / "geometry_checks.json").read_text(encoding="utf-8"))
        if (params["baseline_profile"] != "v4"
                or params["baseline_sha256"] != receipt["vsp_sha256"]
                or params.get("tail_surfaces") or params.get("join_tail_roots")):
            raise ValueError("Expected matching primary-airframe v4 baseline records")
        alignment = receipt["vsp_v4_alignment"]
        reference = alignment["comparison_reference"]
        bounds = alignment["body_reference_bounds_m"]
        wing = VspWing(tuple(map(tuple, alignment["vsp_full_wing_le_m"])),
                       tuple(alignment["vsp_full_wing_chords_m"]), reference["Sref_m2"],
                       reference["bref_m"], reference["cref_m"], tuple(reference["moment_origin_m"]),
                       alignment["vspaero_stored_reference"])
        envelope = VerticalEnvelope(bounds["Z_Min"], bounds["Z_Min"] + bounds["Z_Len"],
                                    wing.leading[0][2])
        design = cls(GeometryConfig(**params["forebody"], vertical_envelope=envelope),
                     CargoBox(**receipt["cargo_envelope"]), BodyCST(**params["fuselage"]),
                     Junction(**params["junction"]), WingCST(**params["wing_cst"]), wing)
        if (design.forebody.cst_coefficients[0], design.forebody.thickness, 0., 0.) != BASELINE:
            raise ValueError("Saved design variables do not match the v4 baseline")
        if (wing.sref, wing.cref, wing.moment_origin) != (1231., 22., (0., 0., 0.)):
            raise ValueError("Saved analysis references do not match the experiment")
        if not design.junction.wrap_forebody or design.cargo.clearance_m != 0.10:
            raise ValueError("Expected wrapped junction and 0.10 m cargo clearance")
        return design, receipt["geometry_hash"]

    @property
    def reference(self):
        return Reference(self.wing.sref, self.wing.cref, self.wing.moment_origin)

    def perturb(self, variables):
        a0, thickness, camber, sweep = variables
        forebody = replace(self.forebody, thickness=thickness,
                           cst_coefficients=(a0, *self.forebody.cst_coefficients[1:]))
        upper, lower = list(self.airfoil.upper), list(self.airfoil.lower)
        upper[2] += camber
        lower[2] += camber
        airfoil = replace(self.airfoil, upper=tuple(upper), lower=tuple(lower))
        leading = np.array(self.wing.leading)
        dx, dy, _ = leading[2] - leading[1]
        if sweep:
            leading[2:, 0] += dy * math.tan(math.atan2(dx, dy) + math.radians(sweep)) - dx
        wing = replace(self.wing, leading=tuple(tuple(map(float, station)) for station in leading))
        return replace(self, forebody=forebody, airfoil=airfoil, wing=wing)

    def assemble(self, airfoil_directory, inspect_joins):
        return generate_airframe(
            self.forebody, self.cargo, self.body, self.junction, self.airfoil,
            airfoil_directory=airfoil_directory, vsp_wing=self.wing, chordwise_points=121,
            fairing_spanwise_points=65, inspect_joins=inspect_joins)


def _edge_derivative(points, parameter):
    return CubicSpline(parameter, points, axis=0)(parameter[0], 1)


def _join_measure(edge_a, edge_b, cross_a, cross_b, parameter, omit_ends=slice(None),
                  *, tangent=None):
    separation = float(np.linalg.norm(edge_a - edge_b, axis=-1).max())
    if tangent is None:
        tangent = CubicSpline(parameter, edge_a, axis=0)(parameter, 1)
    normal_a = np.cross(tangent, cross_a)[omit_ends]
    normal_b = np.cross(tangent, cross_b)[omit_ends]
    scale = np.linalg.norm(normal_a, axis=-1) * np.linalg.norm(normal_b, axis=-1)
    if not len(scale) or np.any(scale <= 1e-14) or not np.all(np.isfinite(scale)):
        raise ValueError("Undefined tangent plane on a designated smooth join")
    cosine = np.abs(np.sum(normal_a * normal_b, axis=-1)) / scale
    angle = float(np.rad2deg(np.arccos(np.clip(cosine, 0, 1))).max())
    return {"position_gap_m": separation, "plane_angle_deg": angle}


def inspect_joins(mesh, bridge, fuselage, fairing, wing, chord, derivatives):
    """Measure each smooth join from shared edges and one-sided patch derivatives."""
    chord_angle = np.arccos(1 - 2 * chord)
    forebody_side = mesh.tail_section[::-1, mesh.tail_section.shape[1] // 2:]
    tail_derivative = mesh.tail_tangents[::-1, mesh.tail_section.shape[1] // 2:]
    body = np.concatenate((bridge, fuselage[:, 1:]), axis=1)
    junction_rows = len(chord)
    result = {}
    for i, skin in enumerate(("upper", "lower")):
        # The sharp-edge endpoints have no unique two-sided tangent plane.
        body_edge = body[i, :junction_rows, -1]
        fairing_body = fairing[i, 0]
        fairing_wing = fairing[i, -1]
        wing_edge = wing[i, 0]
        result[f"forebody_transition_{skin}"] = _join_measure(
            forebody_side[i], bridge[i, 0], tail_derivative[i],
            _edge_derivative(bridge[i, :4], bridge[i, :4, 0, 0]),
            np.linspace(0, 1, len(forebody_side[i])), slice(None, -1))
        result[f"transition_fuselage_{skin}"] = _join_measure(
            bridge[i, -1], fuselage[i, 0],
            _edge_derivative(bridge[i, -4:][::-1], bridge[i, -4:, 0, 0][::-1] * -1),
            _edge_derivative(fuselage[i, :4], fuselage[i, :4, 0, 0]),
            np.linspace(0, 1, len(bridge[i, -1])), slice(None, -1))
        result[f"skin_fairing_{skin}"] = _join_measure(
            body_edge, fairing_body, derivatives["body_da"][i],
            derivatives["fairing_body"][i], chord_angle, slice(1, -1),
            tangent=derivatives["edge_tangent"][i])
        result[f"fairing_wing_{skin}"] = _join_measure(
            fairing_wing, wing_edge, derivatives["fairing_wing"][i],
            wing[i, 1] - wing_edge, chord_angle, slice(1, -1))
    return result


def _forebody_mesh(config, grid):
    return generate_forebody(replace(config, spanwise_points=grid[0], streamwise_points=grid[1]))


def _shock_margins(mesh):
    alpha = np.radians(ANGLES)
    vectors = np.stack((np.cos(alpha), np.zeros(len(ANGLES)), np.sin(alpha)), axis=1)
    incidence = np.arcsin(np.clip((-mesh.normals[mesh.regions != "base"] @ vectors.T).max(axis=0),
                                 -1, 1))
    return list(map(float, np.degrees(_shock_limit(MACH, 1.4)[2] - incidence)))


def _forebody_coefficients(mesh, reference, alpha):
    pressure = analyze_forebody(mesh, Flow(MACH, alpha), reference)
    if (pressure.status != "MODELED_PRESSURE_ONLY" or pressure.cd <= 0
            or not all(math.isfinite(value) for value in (pressure.cl, pressure.cd, pressure.cm))):
        raise ValueError(f"Forebody {pressure.status}: {pressure.reason}")
    return {"forebody_cl": pressure.cl, "forebody_cd_pressure": pressure.cd,
            "forebody_cm": pressure.cm, "forebody_ld_pressure": pressure.cl / pressure.cd}


def _wing_coefficients(vehicle, reference, mach, alpha, grid):
    result = analyze_wing(vehicle, Flow(mach, alpha), reference,
                          spanwise=grid[0], chordwise=grid[1])
    expected = "UNVALIDATED_SUPERSONIC" if mach > 1 else "UNVALIDATED_SUBSONIC"
    cl, cm = (result.receipts.get(f"candidate_{key}") for key in ("cl", "cm"))
    if result.status != expected or cl is None or cm is None:
        raise ValueError(f"Wing {result.status}: {result.reason}")
    return {"wing_cl": cl, "wing_cm": cm, "wing_kernel": result.branch, "wing_cd": None}


def _combined(pressure, vlm):
    return {**pressure, **vlm, "combined_cl": pressure["forebody_cl"] + vlm["wing_cl"],
            "combined_cd": None, "combined_ld": None}


_DESIGN = None
_AIRFOILS = None


def _init_solver(design, airfoils, isolated=False):
    global _DESIGN, _AIRFOILS
    _DESIGN = design
    _AIRFOILS = airfoils / f"worker_{os.getpid()}" if isolated else airfoils


def _assembly(design):
    joins = {}

    def capture(*patches):
        joins.update(inspect_joins(*patches))

    model, vehicle = design.assemble(_AIRFOILS, capture)
    checks = {"geometry_hash": model.geometry_hash,
              "cargo_vertical_m": model.cargo_vertical_margin_m,
              "cargo_lateral_m": model.cargo_lateral_margin_m,
              "join_max_deg": max(join["plane_angle_deg"] for join in joins.values()),
              "join_max_gap_m": max(join["position_gap_m"] for join in joins.values()),
              "joins": joins}
    return checks, vehicle


def _geometry_margin(geometry):
    return min((geometry["cargo_vertical_m"] - _DESIGN.cargo.clearance_m) / .10,
               (geometry["cargo_lateral_m"] - _DESIGN.cargo.clearance_m) / .10,
               (SEAM_MAX_DEG - geometry["join_max_deg"]) / SEAM_MAX_DEG,
               (POSITION_TOL_M - geometry["join_max_gap_m"]) / POSITION_TOL_M)


def _evaluate(variables):
    design = _DESIGN.perturb(variables)
    result = {"variables": variables, "status": "FOREBODY_GEOMETRY_FAILED", "margin": -2.0}
    try:
        fine = _forebody_mesh(design.forebody, FOREBODY_GRID[1])
        margins = _shock_margins(fine)
        result["shock_margin_deg"] = margins
        if min(margins) < 0:
            return {**result, "status": "DETACHED_SHOCK", "margin": min(margins) / 30,
                    "reason": "Fine-grid compression deflection exceeds the weak shock limit"}
        result["status"] = "ASSEMBLY_FAILED"
        geometry, vehicle = _assembly(design)
        result["geometry"] = geometry
        margin = _geometry_margin(geometry)
        if margin < 0:
            return {**result, "status": "GEOMETRY_CONSTRAINT", "margin": margin,
                    "reason": "Cargo clearance, join displacement or join tangent exceeds limit"}
        result["status"] = "COMPONENT_SOLVER_FAILED"
        medium = _forebody_mesh(design.forebody, FOREBODY_GRID[0])
        pressure = _forebody_coefficients(medium, design.reference, 2)
        vlm = _wing_coefficients(vehicle, design.reference, MACH, 2, WING_GRID[0])
    except (ValueError, ArithmeticError, np.linalg.LinAlgError) as error:
        return {**result, "reason": str(error)}
    return {**result, "status": "FEASIBLE", "margin": min(margin, min(margins) / 30),
            **_combined(pressure, vlm)}


def _numeric_differences(medium, fine):
    differences = {}
    for key in ("forebody_cl", "forebody_cd_pressure", "forebody_cm", "wing_cl", "wing_cm",
                "combined_cl"):
        absolute = 0.0002 if key == "forebody_cd_pressure" else 0.0005
        tolerance = max(absolute, 0.05 * abs(fine[key]))
        difference = abs(medium[key] - fine[key])
        differences[key] = {"absolute": difference, "tolerance": tolerance,
                            "passed": difference <= tolerance}
    return differences


def _refine(variables):
    design = _DESIGN.perturb(variables)
    result = {"variables": variables, "status": "REFINEMENT_FAILED", "supersonic": [],
              "subsonic": []}
    try:
        vehicle = build_vsp_wing(design.wing, design.junction.wing_root_y_m,
                                 design.airfoil, _AIRFOILS)
        meshes = [_forebody_mesh(design.forebody, grid) for grid in FOREBODY_GRID]
        result["shock_margin_deg"] = [_shock_margins(mesh) for mesh in meshes]
        if min(map(min, result["shock_margin_deg"])) < 0:
            return {**result, "reason": "Detached shock at a refinement condition"}
        for alpha in ANGLES:
            coefficients = [_combined(_forebody_coefficients(mesh, design.reference, alpha),
                                      _wing_coefficients(vehicle, design.reference, MACH, alpha, grid))
                            for mesh, grid in zip(meshes, WING_GRID)]
            medium, fine = coefficients
            result["supersonic"].append({"alpha_deg": alpha, "medium": medium, "fine": fine,
                                         "grid_difference": _numeric_differences(medium, fine)})
        for alpha in ANGLES:
            result["subsonic"].append({"alpha_deg": alpha, **_wing_coefficients(
                vehicle, design.reference, SUBSONIC_MACH, alpha, WING_GRID[1])})
    except (ValueError, ArithmeticError, np.linalg.LinAlgError) as error:
        return {**result, "reason": str(error)}
    satisfied = all(metric["passed"] for condition in result["supersonic"]
                    for metric in condition["grid_difference"].values())
    result["status"] = "PASSED_NUMERICAL_GATES" if satisfied else "GRID_DIFFERENCE_FAILED"
    return result


class Search:
    def __init__(self, pool, output, seed, generations):
        self.pool = pool
        self.output = output
        self.seed = seed
        self.generations = generations
        self.cache = {}
        self.stages = []

    def stage(self, name, value, floor=None):
        rng = np.random.default_rng(self.seed + len(self.stages))
        initial = qmc.LatinHypercube(4, seed=rng).random(POPULATION)
        lower, upper = np.asarray(BOUNDS).T
        initial = qmc.scale(initial, lower, upper)
        initial[:2] = (CONTROL, BASELINE)
        seeds = [record["variables"] for record in list(self.cache.values())
                 if record["status"] == "FEASIBLE"
                 and (floor is None or record["combined_cl"] >= floor)]
        ranking = lambda point: self.cache[point][value] * (-1 if value == "combined_cl" else 1)
        seeds = sorted(seeds, key=ranking)
        for i, point in enumerate(seeds[:4], 2):
            initial[i] = point
        visits = set()
        generation = 0

        def records(points):
            points = np.asarray(points)
            keys = [tuple(map(float, point)) for point in np.atleast_2d(points.T)]
            missing = [key for key in dict.fromkeys(keys) if key not in self.cache]
            for key, record in zip(missing, self.pool.map(_evaluate, missing)):
                record["id"] = len(self.cache) + 1
                record["first_stage"] = name
                record["first_generation"] = generation
                self.cache[key] = record
                with (self.output / "evaluations.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(record, allow_nan=False) + "\n")
            visits.update(keys)
            return [self.cache[key] for key in keys]

        def feasibility(points):
            nonlocal generation
            rows = records(points)
            if points.ndim == 2:
                generation += 1
            metrics = [[r["margin"]] + ([] if floor is None else
                        [(r["combined_cl"] - floor) / 0.01 if r["status"] == "FEASIBLE"
                         else min(0., r["margin"])]) for r in rows]
            return np.array(metrics[0] if points.ndim == 1 else metrics).T.reshape(
                ((1 if floor is None else 2),) + points.shape[1:])

        def objective(points):
            metrics = [r.get(value, 0.) * (-1 if value == "combined_cl" else 1)
                       for r in records(points)]
            return metrics[0] if points.ndim == 1 else np.asarray(metrics)

        def report(intermediate_result):
            ids = sorted(self.cache[key]["id"] for key in visits)
            eligible = [self.cache[key] for key in visits if self.cache[key]["status"] == "FEASIBLE"
                        and (floor is None or self.cache[key]["combined_cl"] >= floor)]
            best = min(eligible, key=lambda row: ranking(row["variables"]), default=None)
            row = {"stage": name, "generation": intermediate_result.nit,
                   "stage_unique_proposals": len(ids),
                   "global_unique_evaluations": len(self.cache), "feasible": len(eligible),
                   "best_id": best["id"] if best else None, "best_value": best[value] if best else None}
            with (self.output / "generations.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, allow_nan=False) + "\n")
            print(json.dumps(row), flush=True)

        width = 1 if floor is None else 2
        result = differential_evolution(
            objective, BOUNDS, constraints=(NonlinearConstraint(feasibility, np.zeros(width), np.inf),),
            init=initial, rng=rng, maxiter=self.generations, popsize=4, vectorized=True,
            updating="deferred", polish=False, tol=0, atol=0, callback=report)
        self.stages.append({"name": name, "objective": value, "lift_floor": floor,
                            "unique_proposals": len(visits), "iterations": result.nit,
                            "optimizer_message": str(result.message),
                            "visited_ids": sorted(self.cache[key]["id"] for key in visits)})
        return self.stages[-1]

    def top(self, stage):
        value, floor = stage["objective"], stage["lift_floor"]
        visited = set(stage["visited_ids"])
        candidate = [r for r in self.cache.values() if r["id"] in visited
                     and r["status"] == "FEASIBLE" and (floor is None or r["combined_cl"] >= floor)]
        return sorted(candidate, key=lambda r: ((-1 if value == "combined_cl" else 1) * r[value],
                                               r["id"]))[:5]


def _pareto(refined):
    qualified = [r for r in refined if r["status"] == "PASSED_NUMERICAL_GATES"]
    output = []
    for row in qualified:
        fine = row["supersonic"][1]["fine"]
        if not any(other["forebody_cd_pressure"] <= fine["forebody_cd_pressure"]
                   and other["combined_cl"] >= fine["combined_cl"]
                   and (other["forebody_cd_pressure"] < fine["forebody_cd_pressure"]
                        or other["combined_cl"] > fine["combined_cl"])
                   for other in (r["supersonic"][1]["fine"] for r in qualified)):
            output.append(row)
    return sorted(output, key=lambda r: r["supersonic"][1]["fine"]["combined_cl"])


def _indistinguishable(front):
    pairs = []
    for left, right in combinations(front, 2):
        a, b = left["supersonic"][1], right["supersonic"][1]
        metrics = {key: abs(a["fine"][key] - b["fine"][key]) <=
                   a["grid_difference"][key]["absolute"] + b["grid_difference"][key]["absolute"]
                   for key in ("forebody_cd_pressure", "combined_cl")}
        pairs.append({"ids": [left["id"], right["id"]], "objectives": metrics,
                      "indistinguishable": all(metrics.values())})
    return pairs


def run(baseline, output, workers, generations, seed):
    design, expected_hash = Design.load(baseline)
    output.mkdir(parents=True, exist_ok=False)
    airfoils = output / "airfoils"
    _init_solver(design, airfoils)
    geometry, _ = _assembly(design)
    if geometry["geometry_hash"] != expected_hash:
        raise ValueError("Saved v4 assembly hash did not reproduce")
    receipt = {"baseline_geometry": geometry, "baseline": {file: _hash(baseline / file)
                for file in ("parameters.json", "geometry_checks.json")},
               "source_sha256": {file: _hash(Path(__file__).with_name(file)) for file in
                                 ("optimize_v4.py", "aero.py", "geometry.py", "airframe.py",
                                  "wing.py", "wing_cst.py", "vsp_baseline.py")},
               "python": platform.python_version(),
               "versions": {package: version(package) for package in ("numpy", "scipy", "RCAIDE-LEADS")},
               "optimizing_condition": {"mach": MACH, "alpha_deg": 2, "beta_deg": 0},
               "refinement_alphas_deg": ANGLES, "subsonic_mach": SUBSONIC_MACH,
               "seed": seed, "population": POPULATION, "generations_per_stage": generations,
               "workers": workers, "bounds": dict(zip(NAMES, BOUNDS)), "forebody_grids": FOREBODY_GRID,
               "wing_grids": WING_GRID, "reference": asdict(design.reference),
               "baseline_shock_margin_deg": _shock_margins(_forebody_mesh(design.forebody, FOREBODY_GRID[1]))}
    _write_json(output / "run.json", receipt)
    control = _evaluate(CONTROL)
    _write_json(output / "control_search.json", control)
    print(f"control {control['status']}; baseline geometry {geometry['geometry_hash']}", flush=True)
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_solver,
                             initargs=(design, airfoils, True)) as pool:
        search = Search(pool, output, seed, generations)
        low = search.top(search.stage("min_pressure_drag", "forebody_cd_pressure"))
        high = search.top(search.stage("max_combined_lift", "combined_cl"))
        if low and high:
            minimum, maximum = low[0]["combined_cl"], high[0]["combined_cl"]
            if maximum > minimum:
                for percent in (25, 50, 75):
                    search.stage(f"lift_floor_{percent}", "forebody_cd_pressure",
                                 minimum + (maximum - minimum) * percent / 100)
        _write_json(output / "stages.json", search.stages)
    _finish(output, design, search, control)


def _finish(output, design, search, control):
    shortlists = {stage["name"]: [row["id"] for row in search.top(stage)]
                  for stage in search.stages}
    chosen = {row["variables"]: row for stage in search.stages for row in search.top(stage)}
    to_refine = list(dict.fromkeys([*chosen, *([CONTROL] if control["status"] == "FEASIBLE" else [])]))
    refined = []
    with ProcessPoolExecutor(max_workers=2, initializer=_init_solver,
                             initargs=(design, output / "airfoils", True)) as pool:
        for point, row in zip(to_refine, pool.map(_refine, to_refine)):
            row["id"] = chosen[point]["id"] if point in chosen else "control"
            if point in chosen:
                row["geometry"] = chosen[point]["geometry"]
                fine_lift = row["supersonic"][1]["fine"]["combined_cl"] if len(row["supersonic"]) > 1 else None
                row["stage_checks"] = {
                    stage["name"]: (fine_lift is not None and
                                    (stage["lift_floor"] is None or fine_lift >= stage["lift_floor"]))
                    for stage in search.stages if row["id"] in shortlists[stage["name"]]}
                if row["status"] == "PASSED_NUMERICAL_GATES" and not any(row["stage_checks"].values()):
                    row["status"] = "FINE_LIFT_FLOOR_FAILED"
            refined.append(row)
            with (output / "refinement_progress.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row, allow_nan=False) + "\n")
            print(f"refinement {row['id']}: {row['status']}", flush=True)

    front = _pareto([row for row in refined if tuple(row["variables"]) in chosen])
    control_refined = next((row for row in refined if tuple(row["variables"]) == CONTROL), None)
    summary = {"unique_evaluations": len(search.cache), "statuses": Counter(
        row["status"] for row in search.cache.values()), "shortlists": shortlists,
        "refinement_statuses": Counter(row["status"] for row in refined),
        "pareto_ids": [row["id"] for row in front], "control": control_refined,
        "numerical_indistinguishability": _indistinguishable(front)}
    _write_json(output / "refinements.json", refined)
    _write_json(output / "summary.json", summary)
    _write_json(output / "pareto_parameters.json", [
        {"id": row["id"], "variables": dict(zip(NAMES, row["variables"])),
         "resolved_design": asdict(design.perturb(row["variables"])), "geometry": row["geometry"]}
        for row in front])
    fields = ["id", *NAMES, "first_stage", "first_generation", "status", "reason", "margin",
              "min_shock_margin_deg", "join_max_deg", "cargo_vertical_m", "cargo_lateral_m",
              "forebody_cl", "forebody_cd_pressure", "forebody_ld_pressure", "forebody_cm",
              "wing_cl", "wing_cm", "combined_cl"]
    with (output / "evaluations.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in search.cache.values():
            writer.writerow({**row, **dict(zip(NAMES, row["variables"])), **row.get("geometry", {}),
                             "min_shock_margin_deg": min(row.get("shock_margin_deg", []), default=None)})
    print(f"finished: {summary['unique_evaluations']} unique evaluations; "
          f"{len(front)} refined Pareto designs", flush=True)


def resume_refinement(baseline, output):
    design, expected_hash = Design.load(baseline)
    receipt = json.loads((output / "run.json").read_text(encoding="utf-8"))
    if ((output / "summary.json").exists()
            or receipt["baseline_geometry"]["geometry_hash"] != expected_hash
            or any(_hash(baseline / file) != digest for file, digest in receipt["baseline"].items())
            or any(_hash(Path(__file__).with_name(file)) != digest
                   for file, digest in receipt["source_sha256"].items() if file != Path(__file__).name)):
        raise ValueError("Resume requires an unfinished run with identical model inputs and solvers")
    search = Search(None, output, receipt["seed"], receipt["generations_per_stage"])
    search.stages = json.loads((output / "stages.json").read_text(encoding="utf-8"))
    with (output / "evaluations.jsonl").open(encoding="utf-8") as records:
        for line in records:
            row = json.loads(line)
            row["variables"] = tuple(row["variables"])
            search.cache[row["variables"]] = row
    ids = {row["id"] for row in search.cache.values()}
    if ids != set().union(*(set(stage["visited_ids"]) for stage in search.stages)):
        raise ValueError("Archived stages and candidate evaluations do not match")
    control = json.loads((output / "control_search.json").read_text(encoding="utf-8"))
    _write_json(output / "refinement_run.json",
                {"workers": 2, "stages": len(search.stages), "archived_candidates": len(ids),
                 "driver_sha256": _hash(Path(__file__))})
    _finish(output, design, search, control)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--generations", type=int, default=10)
    parser.add_argument("--seed", type=int, default=35124)
    parser.add_argument("--resume-refinement", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.workers <= 16 or not 1 <= args.generations <= 10:
        parser.error("workers must be in [1,16] and generations in [1,10]")
    if args.resume_refinement:
        resume_refinement(args.baseline.resolve(), args.output.resolve())
    else:
        run(args.baseline.resolve(), args.output.resolve(), args.workers, args.generations, args.seed)


if __name__ == "__main__":
    main()
