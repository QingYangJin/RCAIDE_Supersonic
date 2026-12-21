"""Compare fixed-planform 1.5% section modifications at Ma 3.5."""
import argparse
import csv
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
spec = spec_from_file_location("ma25_cruise_reference", ROOT.parent /
                               "cruise-wing-thickness-2pct-20261129" / "recompute.py")
reference = module_from_spec(spec)
spec.loader.exec_module(reference)
solver = reference.solver
ANGLES = tuple(step / 4 for step in range(8, 17))
CASES = {
    "baseline": {},
    "forward_camber_plus": {"forward": .006},
    "forward_camber_minus": {"forward": -.006},
    "aft_camber_plus": {"aft": .006},
    "aft_camber_minus": {"aft": -.006},
    "s_camber_plus": {"forward": .006, "aft": -.006},
    "s_camber_minus": {"forward": -.006, "aft": .006},
    "incidence_plus1": {"incidence": (1., 1., 1., 1.)},
    "incidence_plus2": {"incidence": (2., 2., 2., 2.)},
    "inboard_plus1": {"incidence": (1., 1., 0., 0.)},
    "outboard_plus1": {"incidence": (0., 0., 1., 1.)},
    "smaller_nose": {"nose": .7},
    "smaller_nose_plus1": {"nose": .7, "incidence": (1., 1., 1., 1.)},
    "smaller_nose_plus05": {"nose": .7, "incidence": (.5, .5, .5, .5)},
    "smaller_nose_plus020": {"nose": .7, "incidence": (.20, .20, .20, .20)},
    "smaller_nose_plus025": {"nose": .7, "incidence": (.25, .25, .25, .25)},
    "smaller_nose_inboard035": {"nose": .7, "incidence": (.35, .35, 0., 0.)},
    "smaller_nose_inboard05": {"nose": .7, "incidence": (.5, .5, 0., 0.)},
}


def bump(x, forward):
    a, b = (1.5, 5) if forward else (3.5, 3)
    peak = a / (a + b)
    return x**a * (1 - x)**b / (peak**a * (1 - peak)**b)


def ordinates(airfoil, positions, options, stations):
    upper, lower = airfoil.ordinates(positions)
    center = (upper + lower) / 2
    center += options.get("forward", 0.) * bump(positions, True)
    center += options.get("aft", 0.) * bump(positions, False)
    angle = np.deg2rad(options.get("incidence", np.zeros(stations)))
    # A negative slope of z, with x aft, increases the effective incidence.
    center = center[None, :] - np.tan(angle)[:, None] * positions
    thickness = (upper - lower) / 2
    nose = options.get("nose", 1.)
    thickness *= 1 - (1 - nose) * np.maximum(1 - positions / .25, 0)**3
    return center + thickness, center - thickness


def friction(design, leading, chords, options):
    x = np.linspace(0., 1., 101)
    upper, lower = ordinates(design.airfoil, x, options, len(chords))
    section_length = sum(np.hypot(np.diff(x), np.diff(surface, axis=1)).sum(axis=1)
                         for surface in (upper, lower))
    midpoint = (np.arange(32) + .5) / 32
    chord = chords[:-1, None] * (1 - midpoint) + chords[1:, None] * midpoint
    arclength = section_length[:-1, None] * (1 - midpoint) + section_length[1:, None] * midpoint
    width = np.hypot(*np.diff(leading[:, 1:], axis=0).T)[:, None] / 32.
    area = 2 * arclength * chord * width
    cf = solver._skin_cf(reference.cruise_flow(reference.MACH, 0), chord)
    return float(np.sum(cf * area) / design.reference.area_m2)


def solve_wing(label, options, design, grid, path):
    leading, chords, x, _, _, radii = solver.wing_sections(design)
    upper, lower = ordinates(design.airfoil, x, options, len(chords))
    upper_dense, lower_dense = ordinates(design.airfoil, reference.X, options, len(chords))
    assert np.allclose(np.max(upper_dense - lower_dense, axis=1), .015, rtol=0, atol=1e-12)
    sections = leading, chords, x, upper, lower, radii * options.get("nose", 1.)**2
    ref = (design.reference.area_m2, design.reference.chord_m, design.wing.bref,
           design.reference.cg_m)
    wing = solver.vorlax(sections, ref, grid, ANGLES, path / label)
    return wing, friction(design, leading, chords, options)


def run(grid_name, labels):
    receipt, *_ = reference.inputs()
    baseline = reference.design_at(receipt["point"])
    design = replace(baseline, airfoil=reference.airfoil_with_thickness(baseline.airfoil, .015))
    grid = reference.GRIDS[grid_name]
    forebody = reference.forebody_grid(design, grid["forebody"])
    path = ROOT / grid_name
    path.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {label: pool.submit(solve_wing, label, CASES[label], design, grid["high"], path)
                for label in labels}
        front = {}
        front_friction_area = forebody.areas[forebody.regions != "base"].sum()
        for alpha in ANGLES:
            flow = reference.cruise_flow(reference.MACH, alpha)
            pressure = solver.analyze_forebody(forebody, flow, design.reference)
            if pressure.status != "MODELED_PRESSURE_ONLY":
                raise ValueError(pressure.reason)
            front[alpha] = (pressure, float(solver._skin_cf(flow, design.forebody.length)
                                             * front_friction_area / design.reference.area_m2))
        records = []
        for label, job in jobs.items():
            wing_rows, wing_friction = job.result()
            for row in wing_rows:
                alpha = row["alpha"]
                pressure, front_friction = front[alpha]
                cl = row["cl"] + pressure.cl
                cd = row["cd_pressure"] + pressure.cd + wing_friction + front_friction
                records.append(dict(case=label, alpha=alpha, cl=cl, cd=cd, ld=cl / cd,
                                    wing_cl=row["cl"], wing_cd_pressure=row["cd_pressure"],
                                    forebody_cl=pressure.cl, forebody_cd_pressure=pressure.cd,
                                    wing_cd_friction=wing_friction, forebody_cd_friction=front_friction,
                                    cm_geometry_origin=row["cm"] + pressure.cm))
            print(label, records[-1], flush=True)
    (path / "cases.json").write_text(json.dumps({label: CASES[label] for label in labels}, indent=2)
                                      + "\n", encoding="utf8")
    with (path / "polar.csv").open("w", newline="", encoding="ascii") as stream:
        writer = csv.DictWriter(stream, list(records[0]))
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid", choices=("search", "fine"))
    parser.add_argument("cases", nargs="*")
    args = parser.parse_args()
    run(args.grid, args.cases or list(CASES))

