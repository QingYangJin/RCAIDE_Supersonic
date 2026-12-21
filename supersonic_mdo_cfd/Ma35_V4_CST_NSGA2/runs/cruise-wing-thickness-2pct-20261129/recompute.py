"""Recompute the saved CST candidate at 4% and 2% thickness at equal lift."""
import csv
import json
import sys
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

OUTPUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUTPUT.parents[1]))

from check_compromise import inputs
from ma25_mvp.wing import Flow
from nsga2 import high_speed as solver
from nsga2.model import GRIDS, design_at, forebody_grid

MACH = 3.5
Q = 18463.0
SPEED = 1046.95
WEIGHT = Q * 710.6094 * 0.2737
# Sample around both the best observed L/D and the lift required by the mission.
ANGLES = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 10.25, 11, 12)
X = np.linspace(0, 1, 10001)


def cruise_flow(mach, alpha):
    temperature = (SPEED / MACH)**2 / (1.4 * 287.05)
    density = 2 * Q / SPEED**2
    return Flow(mach, alpha, temperature_k=temperature, density_kg_m3=density)


def airfoil_with_thickness(airfoil, target):
    upper = np.asarray(airfoil.upper)
    lower = np.asarray(airfoil.lower)
    camber = (upper + lower) / 2
    half_thickness = (upper - lower) / 2
    ordinates = airfoil.ordinates(X)
    scale = target / np.max(ordinates[0] - ordinates[1])
    return replace(airfoil, upper=tuple(camber + half_thickness * scale),
                   lower=tuple(camber - half_thickness * scale))


def force_columns(rows, area):
    for row in rows:
        row["cm_geometry_origin"] = row["wing_cm"] + row["forebody_cm"]
        row["lift_kn"] = Q * area * row["cl"] / 1000
        row["drag_kn"] = Q * area * row["cd"] / 1000
        if not np.isclose(row["cd"], sum(row[key] for key in (
                "wing_cd_pressure", "forebody_cd_pressure", "wing_cd_friction",
                "forebody_cd_friction")), rtol=0, atol=1e-12):
            raise ValueError("Drag components do not sum to the reported coefficient")
    return rows


def run_case(design, mesh, grid, directory):
    reference = design.reference
    required_cl = WEIGHT / (Q * reference.area_m2)
    rows = solver.high_speed(design, mesh, grid["high"], ANGLES, directory / "polar")
    lo, hi = next((a, b) for a, b in zip(rows, rows[1:]) if a["cl"] <= required_cl <= b["cl"])
    for attempt in range(5):
        alpha = round(lo["alpha"] + (required_cl - lo["cl"]) * (hi["alpha"] - lo["alpha"])
                      / (hi["cl"] - lo["cl"]), 4)
        point, = solver.high_speed(design, mesh, grid["high"], (alpha,),
                                    directory / f"cruise-{attempt + 1}")
        if abs(point["cl"] - required_cl) <= 1e-5:
            break
        if point["cl"] < required_cl:
            lo = point
        else:
            hi = point
    else:
        raise ValueError(f"Could not match the target lift: CL={point['cl']}, target={required_cl}")
    upper, lower = design.airfoil.ordinates(X)
    leading, chords = solver.wing_sections(design)[:2]
    thickness = upper - lower
    force_columns(rows, reference.area_m2)
    force_columns([point], reference.area_m2)
    return {
        "max_t_over_c": float(thickness.max()),
        "max_thickness_x_over_c": float(X[thickness.argmax()]),
        "exposed_projected_area_m2": float(np.sum(np.diff(leading[:, 1]) * (chords[1:] + chords[:-1]))),
        "cruise": point,
        "sampled_peak_ld": max(rows, key=lambda row: row["ld"]),
        "polar": rows,
    }


def main():
    fidelity = sys.argv[1]
    grid = GRIDS[fidelity]
    receipt, *_ = inputs()
    baseline = design_at(receipt["point"])
    thin = replace(baseline, airfoil=airfoil_with_thickness(baseline.airfoil, .02))
    base_upper, base_lower = baseline.airfoil.ordinates(X)
    thin_upper, thin_lower = thin.airfoil.ordinates(X)
    assert np.allclose(base_upper + base_lower, thin_upper + thin_lower, rtol=0, atol=1e-14)
    mesh = forebody_grid(baseline, grid["forebody"])
    solver.Flow = cruise_flow
    destination = OUTPUT / fidelity
    results = {label: run_case(design, mesh, grid, destination / label)
               for label, design in (("baseline_4pct", baseline), ("wing_2pct", thin))}
    assert np.isclose(results["wing_2pct"]["max_t_over_c"], .02, rtol=0, atol=1e-12)
    assert results["baseline_4pct"]["exposed_projected_area_m2"] == results["wing_2pct"]["exposed_projected_area_m2"]
    data = {
        "candidate": receipt["key"],
        "source_geometry_sha256": receipt["geometry"]["hash"],
        "fidelity": fidelity,
        "grids": grid,
        "dynamic_pressure_pa": Q,
        "assumed_cruise_weight_n": WEIGHT,
        "flow": asdict(cruise_flow(MACH, 0)),
        "reference": asdict(baseline.reference),
        "target_cl": WEIGHT / (Q * baseline.reference.area_m2),
        "results": results,
    }
    (destination / "results.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
    for name, rows in (
        ("cruise", [dict(case=label, **case["cruise"]) for label, case in results.items()]),
        ("polar", [dict(case=label, **row) for label, case in results.items() for row in case["polar"]]),
    ):
        with (destination / f"{name}.csv").open("w", newline="", encoding="ascii") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(json.dumps({label: {k: v for k, v in case.items() if k not in ("polar", "sampled_peak_ld")}
                      for label, case in results.items()}, indent=2))


if __name__ == "__main__":
    main()

