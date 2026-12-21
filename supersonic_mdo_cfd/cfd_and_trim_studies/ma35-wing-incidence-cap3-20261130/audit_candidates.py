"""Audit wing-cap candidates and compare with the active cruise baseline."""
import csv
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import sys

import numpy as np
import pyvista as pv
from scipy.interpolate import PchipInterpolator
from scipy.spatial import cKDTree

import run_candidates as run

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
BASELINE_DIR = ROOT / "docs" / "ma25-analysis-baseline"
sys.path.insert(0, str(BASELINE_DIR))
import export_baseline as export

CANDIDATES = {
    "uniform3": (3., 0., 0.),
    "outer2p8": (3., 0., -.2),
    "outer2": (3., 0., -1.),
    "root2p5": (2.5, .5, .5),
    "root2": (2., 1., 1.),
}


def audit_wall(grid, source):
    mesh = export.read_json(grid / "mesh.json")
    skin = mesh["geometry"]
    assert skin["source_sha256"] == sha256(source.read_bytes()).hexdigest()
    assert skin["closed"] and skin["self_intersecting_triangles"] == 0
    assert mesh["nonpositive_volume"] == mesh["nonpositive_minSICN"] == 0
    with (grid / "fluid.su2").open() as file:
        for line in file:
            if line.startswith("NPOIN="):
                count = int(line.split("=")[1])
                nodes = np.array([[float(v) for v in row.split()[:3]]
                                  for row in islice(file, count)])
                break
        for line in file:
            if line.strip() == "MARKER_TAG= airframe":
                count = int(next(file).split("=")[1])
                faces = np.array([[int(v) for v in row.split()[1:4]]
                                  for row in islice(file, count)])
                break
    wall = pv.read(grid / "skin.stl")
    distance, indices = cKDTree(nodes).query(wall.points)
    stl_faces = indices[wall.faces.reshape(-1, 4)[:, 1:]]

    def canonical(f):
        s = np.sort(f, axis=1)
        return s[np.lexsort(s.T[::-1])]

    assert distance.max() < 1e-7 and np.array_equal(canonical(faces), canonical(stl_faces))
    return dict(volume_elements=mesh["volume_elements"], wall_triangles=len(faces),
                wall_point_error_m=float(distance.max()),
                box=mesh["farfield_box_m"], min_sicn=mesh["minimum_signed_inverse_condition_number"],
                fluid_sha256=sha256((grid / "fluid.su2").read_bytes()).hexdigest(),
                source_sha256=skin["source_sha256"])


def evaluate_cap(meta):
    y = np.array(meta["geometry"]["wing"]["leading"])[:, 1]
    i, t1, t2 = map(meta.get, ("wing_deg", "t1_deg", "t2_deg"))
    incidence = np.array([i, i + t1, i + t2, i + t2])
    p = PchipInterpolator(y, incidence)
    roots = p.derivative().roots(extrapolate=False)
    samples = p(np.r_[y, roots[np.isfinite(roots)]])
    assert np.max(np.abs(samples)) <= 3. + 1e-12
    return y.tolist(), incidence.tolist(), float(np.max(abs(samples)))


def equal_lift(sets, targets):
    cl = np.array([float(a["cl"]) for a in sets])
    assert np.all(np.diff(cl) > 0)
    mapping = {name: [float(a[name]) for a in sets] for name in ("alpha_deg", "cd_p", "cm")}
    return [dict(cl=target, **{k: float(np.interp(target, cl, v)) for k, v in mapping.items()})
            if cl[0] <= target <= cl[-1] else None for target in targets]


def main():
    config = export.read_json(BASELINE_DIR / "baseline.json")
    prior = export.read_json(BASELINE_DIR / "cruise-lift-and-ac.json")
    targets = [r["cl_required"] for r in prior["lift_checks"]]
    q_area = prior["q_pa"] * config["coefficient_reference"]["area_m2"]
    with (BASELINE_DIR / "aero-vs-alpha.csv").open(newline="", encoding="utf-8") as file:
        baseline = list(csv.DictReader(file))
    results, rows = {}, []
    for key, design in CANDIDATES.items():
        folder = run.study.root(design)
        meta = export.read_json(folder / "geometry.json")
        assert meta["status"] == "passed"
        y, angles, maximum = evaluate_cap(meta)
        grid = folder / "with-v-tail" / "coarse"
        mesh = audit_wall(grid, folder / "with-v-tail.stl")
        export.BASELINE = config
        export.CASE, export.GRID = folder, grid
        cases = export.collect()
        point = next(r for r in cases if r["alpha_deg"] == 4.5)
        result = dict(section_y_m=y, section_incidence_deg=angles, max_abs_incidence_deg=maximum,
                      forebody_deg=meta["forebody_deg"], relative_twists_deg=design[1:],
                      geometry_hash=meta["geometry"]["geometry_hash"],
                      exposed_wing_area_m2=meta["projected_area_m2"], mesh=mesh,
                      direct_at_4p5=point, cl_margins=[point["cl"]-v for v in targets],
                      lift_margins_kn=[(point["cl"]-v)*q_area/1000 for v in targets],
                      cases=len(cases), equal_lift=equal_lift(cases, targets))
        if key == "uniform3":
            fit = [r for r in cases if 4. <= r["alpha_deg"] <= 5.]
            x, cm, cfz = np.array([[r[c] for c in ("alpha_deg", "cm", "cfz")] for r in fit]).T
            c = config["coefficient_reference"]["length_m"]
            x_ref = config["coefficient_reference"]["moment_origin_xyz_m"][0]
            x_ac = x_ref - c*np.polyfit(x, cm, 1)[0]/np.polyfit(x, cfz, 1)[0]
            result["aerodynamic_center_x_m"] = float(x_ac)
            result["aerodynamic_center_aft_of_nose_m"] = float(x_ac - meta["geometry"]["bounds_m"][0][0])
        rows += [dict(candidate=key, **r) for r in cases]
        results[key] = result
    best = max(results, key=lambda k: results[k]["direct_at_4p5"]["cl"])
    summary = dict(best_lift_candidate=best, targets=prior["lift_checks"],
                   baseline=dict(sections_deg=config["design"]["section_incidence_deg"],
                                 direct_at_4p5=prior["direct_at_4p5"],
                                 equal_lift=equal_lift(baseline, targets)),
                   candidates=results)
    export.write_csv(HERE / "direct-results.csv", rows)
    (HERE / "result.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    for key, info in results.items():
        print(key, info["section_incidence_deg"], info["direct_at_4p5"]["cl"],
              info["direct_at_4p5"]["cd_p"], info["direct_at_4p5"]["ld_p"])
    print("Winner:", best, results[best]["equal_lift"])


if __name__ == "__main__":
    main()

