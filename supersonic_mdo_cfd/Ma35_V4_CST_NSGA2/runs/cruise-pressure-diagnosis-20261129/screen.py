import csv
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT.parents[1]))

from check_compromise import inputs
from ma25_mvp.aero import panel_pressure_ratio
from ma25_mvp.wing import Flow
from nsga2.high_speed import _skin_cf, vorlax, wing_sections
from nsga2.model import GRIDS, design_at, forebody_grid

RECEIPT, *_ = inputs()
DESIGN = design_at(RECEIPT["point"])
Q = 18463.
V = 1046.95
MACH = 3.5
REF = (DESIGN.reference.area_m2, DESIGN.reference.chord_m, DESIGN.wing.bref, DESIGN.reference.cg_m)
CL_REQUIRED = .2737 * 710.6094 / REF[0]
ANGLES = (0, 8, 9, 9.5, 10, 10.25, 10.5, 11, 12)
CASES = {
    "baseline": {},
    "outer_thin": {"outer_thickness": .625},
    "all_thin": {"all_thickness": .75},
    "nose_radius_only": {"nose_factor": .7},
    "sweep_plus8": {"sweep": 8},
    "sweep_plus12": {"sweep": 12},
    "sweep_minus8": {"sweep": -8},
    "camber_a2_plus": {"camber": .05},
    "camber_a2_minus": {"camber": -.05},
    "washout_outer": {"twist": 2},
    "washin_outer": {"twist": -2},
    "sweep_plus12_outer_thin": {"sweep": 12, "outer_thickness": .625},
    "outer_nose": {"outer_nose_factor": .7},
    "outer_thin_nose": {"outer_thickness": .625, "outer_nose_factor": .7},
    "thin_and_nose": {"all_thickness": .75, "nose_factor": .7},
}
SEGMENTS = ("inner", "outer", "tip")

def flow(alpha):
    return Flow(MACH, alpha, temperature_k=(V / MACH)**2 / (1.4 * 287.05),
                density_kg_m3=2 * Q / V**2)

def make_sections(options):
    xyz, chord, x, upper, lower, radii = wing_sections(DESIGN)
    z_cam = np.broadcast_to((upper + lower) / 2, (len(chord), len(x))).copy()
    z_half = np.broadcast_to((upper - lower) / 2, z_cam.shape).copy()
    ratio = np.ones(len(chord)) * options.get("all_thickness", 1.)
    ratio[2:] *= options.get("outer_thickness", 1.)
    z_half *= ratio[:, None]
    nose_factor = np.full(len(chord), options.get("nose_factor", 1.))
    nose_factor[2:] *= options.get("outer_nose_factor", 1.)
    # Change both the nose radius input and ordinates with a smooth chordwise taper.
    # Preserve the thickness peak and aft profile.
    z_half *= 1 - (1 - nose_factor[:, None]) * np.maximum(1 - x / .25, 0)**3
    radii = radii[:, None] * (ratio * nose_factor)**2
    if "camber" in options:
        z_cam += options["camber"] * 10 * x**2.5 * (1 - x)**4
    z_cam[2:] += x * np.tan(np.deg2rad(options.get("twist", 0.)))
    delta = xyz[2] - xyz[1]
    sweep = np.arctan2(delta[0], delta[1])
    xyz[2:, 0] += delta[1] * np.tan(sweep + np.deg2rad(options.get("sweep", 0.))) - delta[0]
    return xyz, chord, x, z_cam + z_half, z_cam - z_half, radii

def parse_audit(log):
    output = {}
    alpha = None
    lines = log.read_text(encoding="ascii", errors="replace").splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"\s*ALPHA =\s*(-?\d+\.\d+) DEG\.", line)
        if match:
            alpha = float(match[1])
        if "SURF/SREF" in line and "CD(I)" in line:
            tables = [lines[j].split() for j in range(index + 1, index + 7)]
            assert [int(row[0]) for row in tables] == list(range(1, 7))
            # Solver prints the modeled half-airframe coefficients, already on full Sref.
            output[alpha] = np.array([[2 * float(row[3]), 2 * float(row[5])]
                                      for row in tables])
    return output

def wing_friction(sections):
    xyz, chords, x, upper, lower, _ = sections
    if np.all(upper == upper[0]) and np.all(lower == lower[0]):
        grid = np.linspace(0., 1., 101)
        # Match the project's 101-point wetted-arclength estimate for the baseline.
        if np.array_equal(upper[0], DESIGN.airfoil.ordinates(x)[0]) and np.array_equal(lower[0], DESIGN.airfoil.ordinates(x)[1]):
            up, lo = DESIGN.airfoil.ordinates(grid)
            upper = np.broadcast_to(up, (len(chords), len(grid)))
            lower = np.broadcast_to(lo, upper.shape)
            x = grid
    arc = sum(np.hypot(np.diff(x), np.diff(surf, axis=1)).sum(axis=1)
              for surf in (upper, lower))
    mid = (np.arange(32) + .5) / 32
    local_c = chords[:-1, None] * (1 - mid) + chords[1:, None] * mid
    local_arc = arc[:-1, None] * (1 - mid) + arc[1:, None] * mid
    strip = np.hypot(*np.diff(xyz[:, 1:], axis=0).T)[:, None] / 32.
    return float(np.sum(_skin_cf(flow(0), local_c) * 2 * local_arc * local_c * strip) / REF[0])

def run_wing(name, options, fidelity):
    sections = make_sections(options)
    path = OUT / fidelity / name
    rows = vorlax(sections, REF, GRIDS[fidelity]["high"], ANGLES, path)
    panels = parse_audit(path / "VORLAX.LOG")
    for row in rows:
        values = panels[row["alpha"]]
        assert np.max(np.abs(values.sum(axis=0) - [row["cl"], row["cd_pressure"]])) < 8e-5
    xyz, chord, x, upper, lower, _ = sections
    projected = float(np.sum(np.diff(xyz[:, 1]) * (chord[1:] + chord[:-1])))
    geometry = {"leading_m": xyz.tolist(), "chords_m": chord.tolist(),
                "projected_exposed_area_m2": projected,
                "normal_mach_at_zero_incidence": (MACH * np.linalg.norm(np.diff(xyz[:, 1:], axis=0), axis=1) /
                                                   np.linalg.norm(np.diff(xyz, axis=0), axis=1)).tolist(),
                "section_thickness_fraction": (upper - lower).max(axis=1).tolist()}
    return rows, panels, wing_friction(sections), geometry

def forebody_components(alpha, mesh):
    f = flow(alpha)
    a = f.alpha_rad
    stream = np.array([np.cos(a), 0., np.sin(a)])
    lift = np.array([-np.sin(a), 0., np.cos(a)])
    turns = np.arcsin(np.clip(-mesh.normals @ stream, -1, 1))
    out = {}
    for region in ("lower", "upper"):
        pick = mesh.regions == region
        pr = np.fromiter((panel_pressure_ratio(MACH, t, f.gamma) for t in turns[pick]), dtype=float)
        cp = 2 * (pr - 1) / (f.gamma * MACH**2)
        force = np.sum(-cp[:, None] * mesh.areas[pick, None] * mesh.normals[pick], axis=0) / REF[0]
        out.update({f"fore_{region}_cl": float(force @ lift), f"fore_{region}_cd": float(force @ stream)})
    return out

def combine(wing, fronts, front_friction):
    rows, panels, wing_cf, geometry = wing
    saved = []
    for row in rows:
        a = row["alpha"]
        front = fronts[a]
        r = {"alpha": a, "wing_cl": row["cl"], "wing_cd": row["cd_pressure"], "wing_cm_origin": row["cm"],
             "front_friction": front_friction, "wing_friction": wing_cf, **front}
        r["cl"] = row["cl"] + front["fore_lower_cl"] + front["fore_upper_cl"]
        r["cd"] = row["cd_pressure"] + front["fore_lower_cd"] + front["fore_upper_cd"] + front_friction + wing_cf
        r["ld"] = r["cl"] / r["cd"]
        for side, values in zip(("upper", "lower"), np.split(panels[a], 2)):
            for seg, (cl, cd) in zip(SEGMENTS, values):
                r[f"wing_{seg}_{side}_cl"] = cl
                r[f"wing_{seg}_{side}_cd"] = cd
        saved.append(r)
    lo, hi = next((l, h) for l, h in zip(saved, saved[1:]) if l["cl"] <= CL_REQUIRED <= h["cl"])
    ratio = (CL_REQUIRED - lo["cl"]) / (hi["cl"] - lo["cl"])
    cruise = {k: lo[k] + ratio * (hi[k] - lo[k]) for k in lo}
    cruise["ld"] = cruise["cl"] / cruise["cd"]
    return {"geometry": geometry, "cruise": cruise, "angles_bracketing_cruise": [lo["alpha"], hi["alpha"]],
            "polar": saved}

def main():
    fidelity = sys.argv[1]
    cases = {name: CASES[name] for name in (sys.argv[2:] or CASES)}
    grid = GRIDS[fidelity]["forebody"]
    fore = forebody_grid(DESIGN, grid)
    wet = fore.areas[fore.regions != "base"].sum()
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {name: pool.submit(run_wing, name, opt, fidelity) for name, opt in cases.items()}
        fronts = {a: forebody_components(a, fore) for a in ANGLES}
        friction = float(_skin_cf(flow(0), DESIGN.forebody.length) * wet / REF[0])
        results = {}
        for name, job in jobs.items():
            try:
                results[name] = combine(job.result(), fronts, friction)
                print(name, {k: results[name]["cruise"][k] for k in ("alpha", "cd", "ld", "wing_cd")}, flush=True)
            except (ValueError, StopIteration, AssertionError) as error:
                results[name] = {"error": f"{type(error).__name__}: {error}"}
                print(name, results[name], flush=True)
    output = dict(candidate=RECEIPT["key"], fidelity=fidelity, mach=MACH, q_pa=Q, reference_area_m2=REF[0],
                  cl_required=CL_REQUIRED, cases=results)
    path = OUT / fidelity
    (path / "results.json").write_text(json.dumps(output, indent=2) + "\n", encoding="utf8")
    with (path / "cruise.csv").open("w", newline="", encoding="utf8") as f:
        data = [dict(case=k, **v["cruise"]) for k, v in results.items() if "cruise" in v]
        writer = csv.DictWriter(f, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)

if __name__ == "__main__":
    main()

