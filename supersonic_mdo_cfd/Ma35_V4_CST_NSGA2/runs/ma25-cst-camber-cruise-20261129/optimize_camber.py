"""Screen common wing CST camber on the Ma 3.5 forebody-wing Euler model."""
import argparse
import csv
import json
from pathlib import Path
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch
import subprocess

import numpy as np

ROOT = Path(__file__).resolve().parent
REFERENCE = ROOT.parent / "ma25-wing-body-joint-20261129"
sys.path.insert(0, str(REFERENCE))

import joint
import half_mesh
import half_solver
import postprocess

# Changes to weights 1 through 4 of both surfaces. Weights 0 and 5 are fixed.
CANDIDATES = {
    "flatten": (0.010, 0.002, -0.009, -0.010),
    "front-plus": (0.028, 0.013, 0., 0.),
    "front-minus": (-0.028, -0.013, 0., 0.),
    "aft-plus": (0., 0., 0.018, 0.025),
    "aft-minus": (0., 0., -0.018, -0.025),
    "forward": (0.028, 0.018, -0.010, -0.020),
    "rearward": (-0.028, -0.018, 0.010, 0.020),
    "full-plus": (0.028, 0.013, 0.018, 0.025),
}

LOCAL_CANDIDATES = {
    "combined": (-0.021, -0.00975, -0.0135, -0.01875),
}
LEVELS = {"half-param": (0.67, 155), "half-param-fine": (0.49, 180),
          "half-param-matched": (0.67, 155), "half-param-fine-matched": (0.49, 180),
          "half-param-fine-remeshed": (0.49, 180)}
ALL_CANDIDATES = CANDIDATES | LOCAL_CANDIDATES


@contextmanager
def candidate_section(candidate):
    displacement = np.r_[0., ALL_CANDIDATES[candidate], 0.]
    original = joint.MountedSection
    def adjust(upper, lower, **kwargs):
        reference = original(upper, lower, **kwargs)
        section = original(tuple(np.asarray(upper) + displacement),
                           tuple(np.asarray(lower) + displacement), **kwargs)
        x = np.linspace(0, 1, 10001)
        before = reference.ordinates(x)
        after = section.ordinates(x)
        np.testing.assert_allclose(np.diff(before, axis=0), np.diff(after, axis=0),
                                   atol=2e-15, rtol=0)
        return section

    with patch.object(joint, "MountedSection", adjust):
        yield


def geometry(candidate):
    with candidate_section(candidate):
        joint.make_geometry("modified")
        x = joint.chord_stations(401)
        _, _, foil, *_ = joint.section_geometry("modified", 55, 27)
        case = ROOT / candidate / "modified"
        cst = dict(upper=foil.upper, lower=foil.lower, shared_weight_increment=displacement.tolist(),
                   incidence_increment_deg=foil.incidence_deg, nose_scale=foil.nose_scale,
                   trailing_edge_gap=foil.trailing_edge_gap)
        (case / "section-cst.json").write_text(json.dumps(cst, indent=2), encoding="utf8")
        mounted = foil.ordinates(x)
        unmounted = mounted + x * np.tan(np.deg2rad(foil.incidence_deg))
        with (case / "section-unmounted.dat").open("w", encoding="ascii") as stream:
            stream.write(f"Ma25 {candidate} CST with nose shaping, without incidence increment\n")
            np.savetxt(stream, np.vstack((np.c_[x, unmounted[0]][::-1], np.c_[x, unmounted[1]][1:])),
                       fmt="%.12g")
        np.savetxt(case / "section.csv", np.c_[x, unmounted.T, unmounted.mean(axis=0),
                                              unmounted[0] - unmounted[1]],
                   delimiter=",", header="x_c,z_upper_c,z_lower_c,camber_c,thickness_c", comments="")


def prepare(candidate, level):
    case = ROOT / candidate / "modified"
    joint.OUTPUT = case.parent
    if not (case / "section.csv").exists():
        geometry(candidate)
    current = json.loads((case / "geometry.json").read_text())["geometry"]
    reference = json.loads((REFERENCE / "modified" / "geometry.json").read_text())["geometry"]
    assert abs(current["projected_exposed_wing_area_m2"] - reference["projected_exposed_wing_area_m2"]) < 1e-9
    with candidate_section(candidate):
        half_mesh.halve("modified", level, 24660, LEVELS[level][0])
    mesh_file = case / level / "mesh.json"
    mesh = json.loads(mesh_file.read_text())
    from matched_mesh import verify_remeshed_wall
    mesh["max_wall_mapping_error_m"] = verify_remeshed_wall(candidate, case / level / "fluid.su2")
    mesh["candidate_wall_applied"] = True
    mesh_file.write_text(json.dumps(mesh, indent=2), encoding="utf8")


def solve(candidate, level, alpha):
    half_solver.OUTPUT = REFERENCE  # Use the existing template for the same AoA.
    joint.OUTPUT = ROOT / candidate
    mesh = json.loads((joint.OUTPUT / "modified" / level / "mesh.json").read_text())
    if candidate != "reference" and not mesh.get("candidate_wall_applied"):
        raise ValueError(f"{candidate} {level}: candidate wall has not been verified")
    half_solver.solve("modified", alpha, level, LEVELS[level][1], 2, 1, 3., "HLLC")


def run_reference():
    previous = REFERENCE / "modified"
    directory = ROOT / "reference" / "modified"
    level = "half-param"
    (directory / level).mkdir(parents=True, exist_ok=True)
    for name in ("geometry.json", "airframe.npz", f"{level}/fluid.su2", f"{level}/mesh.json"):
        shutil.copy2(previous / name, directory / name)
    solve("reference", level, 3)


def run_parallel(jobs):
    def run(job):
        phase, candidate, *details = job
        directory = ROOT / candidate
        directory.mkdir(exist_ok=True)
        label = "-".join((phase, *map(str, details)))
        with (directory / f"{label}.log").open("w", encoding="utf8") as log:
            result = subprocess.run([sys.executable, "-B", __file__, phase, candidate, *map(str, details)],
                                    stdout=log, stderr=subprocess.STDOUT)
        print(f"{candidate} {label}: exit {result.returncode}", flush=True)
        return result.returncode
    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(run, jobs))
    return sum(code != 0 for code in codes)


def results():
    postprocess.VARIANTS = ("modified",)
    rows_by_candidate, regions_by_candidate = [], []
    for name in ("reference", *ALL_CANDIDATES, "remeshed-reference"):
        directory = REFERENCE if name == "reference" else ROOT / name
        if not (directory / "modified" / "geometry.json").exists():
            continue
        postprocess.OUTPUT = directory
        if name == "reference":
            with (REFERENCE / "polar-and-lift-balance.csv").open(encoding="utf-8-sig") as stream:
                rows = list(csv.DictReader(stream))
            with (REFERENCE / "pressure-by-region-diagnostic.csv").open(encoding="utf-8-sig") as stream:
                regions = list(csv.DictReader(stream))
            postprocess.OUTPUT = ROOT / "reference"
            rows_new, regions_new = postprocess.extract()
            rows.extend(rows_new)
            regions.extend(regions_new)
        elif any(directory.glob("modified/half-param*/*/result.json")):
            rows, regions = postprocess.extract()
        else:
            continue
        verified_levels = set(LEVELS) if name == "reference" else {
            path.parent.name for path in (directory / "modified").glob("*/mesh.json")
            if json.loads(path.read_text()).get("candidate_wall_applied")
        }
        for row in rows:
            if (row["variant"] == "modified" and row["flux"] == "HLLC"
                    and int(row["order"]) == 1 and row["level"] in verified_levels):
                rows_by_candidate.append(dict(candidate=name, **row))
        for row in regions:
            if row["flux"] == "HLLC" and int(row["order"]) == 1 and row["level"] in verified_levels:
                regions_by_candidate.append(dict(candidate=name, **row))
    refs = {(row["level"], float(row["alpha_deg"])): row for row in rows_by_candidate
            if row["candidate"] == "reference"}
    ratio = "lift_to_estimated_drag_diagnostic"
    for row in rows_by_candidate:
        reference = refs.get((row["level"].removesuffix("-matched").removesuffix("-remeshed"), float(row["alpha_deg"])))
        if reference is None:
            raise ValueError(f"Missing corresponding reference for {row['level']}, AoA {row['alpha_deg']}")
        if row["level"] == "half-param-fine-remeshed":
            matched_reference = next((r for r in rows_by_candidate
                                      if r["candidate"] == "remeshed-reference"
                                      and float(r["alpha_deg"]) == float(row["alpha_deg"])), None)
            if matched_reference:
                reference = matched_reference
                row["comparison_reference"] = "remeshed-reference"
            else:
                row["comparison_reference"] = "reference (different mesh topology)"
        else:
            row["comparison_reference"] = "reference"
        row["delta_Cl"] = float(row["Cl"]) - float(reference["Cl"])
        row["delta_Cd_pressure"] = float(row["Cd_pressure"]) - float(reference["Cd_pressure"])
        row["delta_Cm_y_origin"] = float(row["Cm_y_origin"]) - float(reference["Cm_y_origin"])
        row["delta_LD"] = float(row[ratio]) - float(reference[ratio])
        row["screening_checks"] = (
            int(row["nonphysical_points"]) == 0 and float(row["log_rms_density"]) < -5
            and float(row["last50_dcl"]) < 1e-4 and float(row["last50_dcd"]) < 1e-5
            and abs(float(row["Cl_wall_integral_delta"])) < 1e-7
            and abs(float(row["Cd_wall_integral_delta"])) < 1e-7
        )
        print(f"{row['candidate']:12} {row['level']:16} {float(row['alpha_deg']):g} deg "
              f"CL={float(row['Cl']):.6f} CDp={float(row['Cd_pressure']):.6f} "
              f"L/D={float(row[ratio]):.4f} dCL={row['delta_Cl']:+.6f} "
              f"dL/D={row['delta_LD']:+.4f} checks={row['screening_checks']}")
    postprocess.write_csv(ROOT / "polar.csv", rows_by_candidate)
    if regions_by_candidate:
        postprocess.write_csv(ROOT / "pressure-by-region.csv", regions_by_candidate)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "solve", "screen", "refine", "results", "reference", "match"))
    parser.add_argument("candidate", nargs="?", choices=(*ALL_CANDIDATES, "remeshed-reference"))
    parser.add_argument("level", nargs="?", choices=tuple(LEVELS))
    parser.add_argument("alpha", nargs="?", type=int, choices=(2, 3, 4))
    args = parser.parse_args()
    if args.phase == "reference":
        run_reference()
    elif args.phase == "prepare":
        prepare(args.candidate, args.level)
    elif args.phase == "solve":
        solve(args.candidate, args.level, args.alpha)
    elif args.phase == "screen":
        reference_case = ROOT / "reference/modified/half-param/m3.5-a+3-m1-wing-body-hllc/result.json"
        if not reference_case.exists():
            run_reference()
        level = "half-param-fine"
        names = [name for name in ALL_CANDIDATES
                 if not (ROOT / name / "modified" / f"{level}-matched" / "mesh.json").exists()]
        failures = run_parallel([("match", name, level) for name in names])
        jobs = [("solve", name, f"{level}-matched", 3) for name in names
                if (ROOT / name / "modified" / f"{level}-matched" / "mesh.json").exists()]
        failures += run_parallel(jobs)
        results()
        sys.exit(int(failures != 0))
    elif args.phase == "match":
        from matched_mesh import deform
        deform(args.candidate, args.level)
    elif args.phase == "refine":
        level = "half-param-fine-remeshed"
        failures = run_parallel([("prepare", args.candidate, level)])
        if not failures:
            failures = run_parallel([("solve", args.candidate, level, alpha) for alpha in (2, 3, 4)])
        results()
        sys.exit(int(failures != 0))
    else:
        results()

