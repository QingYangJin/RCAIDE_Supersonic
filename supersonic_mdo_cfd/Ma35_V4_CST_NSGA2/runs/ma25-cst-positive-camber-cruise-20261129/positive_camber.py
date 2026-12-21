"""Screen positive mean lines at Mach 3.5 on the existing wing-body meshes."""
import argparse
import csv
import json
from concurrent.futures import ThreadPoolExecutor
from math import comb
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np

ROOT = Path(__file__).resolve().parent
PREVIOUS = ROOT.parent / "ma25-cst-camber-cruise-20261129"
sys.path.insert(0, str(PREVIOUS))
import optimize_camber as prior
import matched_mesh as matched

# Absolute Bernstein weights 1 through 4 for the mean line. The end weights are zero.
CAMBER = {
    "weak": (0., .0015, .0015, 0.),
    "weak-aft": (0., 0., 0., .004),
    "forward": (.012, .004, 0., 0.),
    "mid": (0., .010, .010, 0.),
    "aft": (0., 0., .004, .020),
    "aft-strong": (0., 0., 0., .035),
}
LEVEL = "half-param-fine"
MATCHED = LEVEL + "-matched"
ESTIMATED_CD = "pressure_plus_friction_diagnostic"
LD = "lift_to_estimated_drag_diagnostic"

def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))

def prepare(candidate, grid):
    name = f"{candidate}-{grid}"
    directory = ROOT / name / "modified"
    directory.mkdir(parents=True, exist_ok=True)
    prior.ROOT = matched.ROOT = ROOT
    if grid == "b":
        source = PREVIOUS / "remeshed-reference" / "modified" / MATCHED
        target = ROOT / "control-b" / "modified" / LEVEL
        target.mkdir(exist_ok=True, parents=True)
        for leaf in ("fluid.su2", "mesh.json"):
            if not (target / leaf).exists():
                temporary = target / f"{name}-{leaf}.tmp"
                shutil.copy2(source / leaf, temporary)
                temporary.replace(target / leaf)
        assert json.loads((target / "mesh.json").read_text())["candidate_wall_applied"]
        matched.REFERENCE = ROOT / "control-b"

    weights = np.r_[0., CAMBER[candidate], 0.]
    assert np.all(weights >= 0) and np.any(weights > 0)
    stored = json.loads((PREVIOUS/"aft-minus"/"modified"/"section-cst.json").read_text())
    base = (np.asarray(stored["upper"]) + stored["lower"]) / 2 - stored["shared_weight_increment"]
    prior.ALL_CANDIDATES[name] = tuple((weights - base)[1:-1])
    prior.joint.OUTPUT = directory.parent
    with prior.candidate_section(name):
        prior.joint.make_geometry("modified")
        _, _, section, *_ = prior.joint.section_geometry("modified", 55, 27)

    realized = (np.asarray(section.upper) + section.lower) / 2
    np.testing.assert_allclose(realized, weights, rtol=0, atol=1e-15)
    x = prior.joint.chord_stations(401)
    mounted = section.ordinates(x)
    ordinate = mounted + x * np.tan(np.deg2rad(section.incidence_deg))
    middle = ordinate.mean(axis=0)
    thickness = np.ptp(ordinate, axis=0)
    assert middle.min() >= -1e-15
    current = json.loads((directory / "geometry.json").read_text())["geometry"]
    reference = json.loads((prior.REFERENCE / "modified" / "geometry.json").read_text())["geometry"]
    assert abs(current["projected_exposed_wing_area_m2"] - reference["projected_exposed_wing_area_m2"]) < 1e-9
    peak_x = np.linspace(0, 1, 10001)
    basis = np.array([comb(5,i)*peak_x**i*(1-peak_x)**(5-i) for i in range(6)])
    camber = (weights @ basis) * np.sqrt(peak_x) * (1-peak_x)
    peak = int(camber.argmax())
    section_data = dict(upper=section.upper, lower=section.lower, mean_line_weights=weights.tolist(),
                        trailing_edge_gap=section.trailing_edge_gap, nose_scale=section.nose_scale,
                        incidence_increment_deg=section.incidence_deg,
                        maximum_camber_over_chord=float(camber[peak]), peak_x_over_chord=float(peak_x[peak]))
    (directory/"section-cst.json").write_text(json.dumps(section_data, indent=2), encoding="utf8")
    np.savetxt(directory/"section.csv", np.c_[x, ordinate.T, middle, thickness],
               delimiter=",", header="x_c,z_upper_c,z_lower_c,camber_c,thickness_c", comments="")
    matched.deform(name, LEVEL)

def solve(candidate, grid, angle):
    prior.ROOT = ROOT
    prior.solve(f"{candidate}-{grid}", MATCHED, angle)

def parallel(jobs):
    def job(arguments):
        phase, candidate, grid, *angle = arguments
        directory = ROOT / f"{candidate}-{grid}"
        directory.mkdir(exist_ok=True)
        label = "-".join((phase, *map(str, angle)))
        with (directory/f"{label}.log").open("w", encoding="utf8") as log:
            process = subprocess.run([sys.executable, "-B", __file__, *map(str, arguments)],
                                     stdout=log, stderr=subprocess.STDOUT)
        print(f"{candidate} {grid} {label} exit {process.returncode}", flush=True)
        return process.returncode
    with ThreadPoolExecutor(max_workers=6) as pool:
        return sum(code != 0 for code in pool.map(job, jobs))

def data():
    previous = read_csv(PREVIOUS/"polar.csv")
    rows = []
    for grid, original, original_level, negative_level in (
        ("a", "reference", LEVEL, MATCHED),
        ("b", "remeshed-reference", MATCHED, LEVEL+"-remeshed"),
    ):
        for row in previous:
            if (row["candidate"],row["level"]) in {(original,original_level),("aft-minus",negative_level)}:
                candidate = "original" if row["candidate"] == original else "negative"
                rows.append(dict(row, candidate=candidate, grid=grid))
        for candidate in CAMBER:
            directory = ROOT / f"{candidate}-{grid}"
            if not any(directory.glob("modified/*/*/result.json")):
                continue
            prior.postprocess.VARIANTS = ("modified",)
            prior.postprocess.OUTPUT = directory
            extracted, _ = prior.postprocess.extract()
            for row in extracted:
                assert row["level"] == MATCHED and row["flux"] == "HLLC" and row["order"] == 1
                passed = (
                    int(row["nonphysical_points"]) == 0 and float(row["log_rms_density"]) < -5
                    and float(row["last50_dcl"]) < 1e-4 and float(row["last50_dcd"]) < 1e-5
                    and abs(float(row["Cl_wall_integral_delta"])) < 1e-7
                    and abs(float(row["Cd_wall_integral_delta"])) < 1e-7
                )
                section = json.loads((directory/"modified"/"section-cst.json").read_text())
                rows.append(dict(row, candidate=candidate, grid=grid, screening_checks=passed,
                                 maximum_camber_over_chord=section["maximum_camber_over_chord"],
                                 peak_x_over_chord=section["peak_x_over_chord"]))
    base = {(r["grid"],float(r["alpha_deg"])):r for r in rows if r["candidate"] == "original"}
    for row in rows:
        ref = base[row["grid"],float(row["alpha_deg"])]
        for label,field in (("delta_Cl","Cl"),("delta_Cd",ESTIMATED_CD),("delta_LD",LD),
                            ("lift_gain_kN","lift_kN")):
            row[label] = float(row[field])-float(ref[field])
        row["comparison_reference"] = "original paired grid"
        print(row["candidate"],row["grid"],row["alpha_deg"],*(f"{float(row[key]):.7f}" for key in
              ("Cl","Cd_pressure",ESTIMATED_CD,LD,"lift_kN","lift_shortfall_kN","delta_Cl","delta_Cd","delta_LD")),
              row["screening_checks"])
    prior.postprocess.write_csv(ROOT/"polar.csv", rows)

def sweep():
    errors = parallel([("prepare", name, "a") for name in CAMBER
                       if not (ROOT/f"{name}-a"/"modified"/MATCHED/"mesh.json").exists()])
    errors += parallel([("solve", name, "a", 3) for name in CAMBER
                        if (ROOT/f"{name}-a"/"modified"/MATCHED/"mesh.json").exists()
                        and not list((ROOT/f"{name}-a"/"modified"/MATCHED).glob("m3.5-a+3-*/result.json"))])
    data()
    return errors != 0

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "solve", "sweep", "results", "refine"))
    parser.add_argument("candidate", nargs="?", choices=CAMBER)
    parser.add_argument("grid", nargs="?", choices=("a", "b"))
    parser.add_argument("angle", nargs="?", type=int, choices=(2,3,4))
    args = parser.parse_args()
    if args.phase == "prepare":
        prepare(args.candidate, args.grid)
    elif args.phase == "solve":
        solve(args.candidate, args.grid, args.angle)
    elif args.phase == "sweep":
        sys.exit(sweep())
    elif args.phase == "refine":
        name = args.candidate
        mesh = ROOT / f"{name}-b" / "modified" / MATCHED / "mesh.json"
        errors = 0 if mesh.exists() else parallel([("prepare", name, "b")])
        jobs = [("solve", name, "a", angle) for angle in (2,4)]
        if not errors:
            jobs.extend(("solve", name, "b", angle) for angle in (2,3,4))
        errors += parallel(jobs)
        data()
        sys.exit(errors != 0)
    else:
        data()

