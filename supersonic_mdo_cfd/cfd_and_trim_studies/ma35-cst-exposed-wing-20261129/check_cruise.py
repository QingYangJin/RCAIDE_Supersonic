"""Use the same mesh and Euler setup as the existing with-V-tail cases."""
import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
import json
from math import cos, radians, sin
from pathlib import Path
import shutil
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
REFERENCE = HERE.parent / "cst-stability-recalculation-20261129"
sys.path.insert(0, str(REFERENCE))

import solve

VARIANT = "with-v-tail"
LEVEL = "coarse"
AREA_FACTOR = solve.REF["area"] / 1200.


def mesh_geometry():
    import mesh

    mesh.HERE, mesh.SOURCE = HERE / "enlarged", HERE / "enlarged"
    mesh.build(VARIANT, LEVEL)


def case_name(alpha):
    return f"C-a{alpha:+.3f}-b+0.000-o1"


def result(base, alpha, geometry):
    path = base / VARIANT / LEVEL / case_name(alpha)
    with (path / "history.csv").open(newline="") as stream:
        reader = csv.reader(stream, skipinitialspace=True)
        columns = [item.strip() for item in next(reader)]
        indexes = [columns.index(name) for name in ("CL", "CD", "CMy", "rms[Rho]")]
        samples = np.asarray([[float(row[i]) for i in indexes] for row in reader])
    cl, cd, cm, rms = samples.T
    return dict(geometry=geometry, alpha_deg=alpha, iterations=len(samples),
                cl=float(cl[-30:].mean() * AREA_FACTOR),
                cd_pressure=float(cd[-30:].mean() * AREA_FACTOR),
                cm=float(cm[-30:].mean() * AREA_FACTOR),
                density_log_residual=float(rms[-1]),
                density_log_drop=float(rms[0] - rms[-1]),
                cl_last30_span=float(np.ptp(cl[-30:]) * AREA_FACTOR),
                cd_last30_span=float(np.ptp(cd[-30:]) * AREA_FACTOR))


def equal_lift_comparison(rows):
    pressure = solve.CONDITIONS["C"]["dynamic_pressure"]
    maximum_span = 3e-4 * AREA_FACTOR
    results = []
    for mass in (351238, 366238):
        cl_target = mass * solve.GRAVITY / (pressure * 1200.)
        for geometry in ("baseline", "enlarged"):
            polar = sorted((row for row in rows if row["geometry"] == geometry),
                           key=lambda row: row["alpha_deg"])
            for lower, upper in zip(polar, polar[1:]):
                if lower["cl"] <= cl_target < upper["cl"]:
                    fraction = (cl_target - lower["cl"]) / (upper["cl"] - lower["cl"])
                    alpha, cd, cm = (lower[k] + fraction * (upper[k] - lower[k])
                                     for k in ("alpha_deg", "cd_pressure", "cm"))
                    passed = all(row["density_log_drop"] >= 2 and
                                 max(row["cl_last30_span"], row["cd_last30_span"]) <= maximum_span
                                 for row in (lower, upper))
                    results.append(dict(geometry=geometry, mass_kg=mass, cl=cl_target,
                                        alpha_deg=alpha, cd_pressure=cd,
                                        drag_pressure_kN=cd * pressure * 1200 / 1000,
                                        cm=cm, lift_drag_pressure_only=cl_target / cd,
                                        bracketing_lift_drag_stable=passed))
                    break
    return results


def save_results(output, name, rows):
    if rows:
        with (output / name).open("w", newline="") as stream:
            writer = csv.DictWriter(stream, rows[0])
            writer.writeheader()
            writer.writerows(rows)


def component_result(base, alpha, geometry):
    from scipy.spatial import cKDTree
    import wall_loads

    with np.load(HERE / geometry / "tagged-source-surface.npz") as data:
        centers = data["points"][data["triangles"]].mean(axis=1)
        tree, regions = cKDTree(centers), data["regions"]
    wall_loads.HERE = base
    wall_loads.region_tree = lambda variant: (tree, regions)
    path = base / VARIANT / LEVEL / case_name(alpha)
    condition = json.loads((path / "condition.json").read_text())
    wind_angle = radians(alpha)
    return [
        dict(geometry=geometry, alpha_deg=alpha, region=row["region"],
             cl=AREA_FACTOR * (row["CFz_up"] * cos(wind_angle) - row["CFx"] * sin(wind_angle)),
             cd_pressure=AREA_FACTOR * (row["CFx"] * cos(wind_angle) + row["CFz_up"] * sin(wind_angle)))
        for row in wall_loads.integrate(path, condition)
    ]


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--mesh", action="store_true")
    args.add_argument("--summarize-only", action="store_true")
    args.add_argument("--hllc", action="store_true")
    args.add_argument("--angle", type=float, nargs="+", default=[4.6, 7.35, 8.35, 9.35])
    options = args.parse_args()
    if options.mesh:
        mesh_geometry()
    root = HERE / "hllc" if options.hllc else HERE
    bases = {"baseline": REFERENCE, "enlarged": HERE / "enlarged"}
    if options.hllc:
        for name, original in tuple(bases.items()):
            bases[name] = root / name
            folder = bases[name] / VARIANT / LEVEL
            folder.mkdir(parents=True, exist_ok=True)
            if not (folder / "fluid.su2").exists():
                shutil.copyfile(original / VARIANT / LEVEL / "fluid.su2", folder / "fluid.su2")
        original_configure = solve.configure

        def configure(*job):
            folder, cmd = original_configure(*job)
            path = folder / "case.cfg"
            cfg = path.read_text().replace("CONV_NUM_METHOD_FLOW= ROE", "CONV_NUM_METHOD_FLOW= HLLC")
            cfg = cfg.replace("CFL_NUMBER= 4", "CFL_NUMBER= 3").replace("CFL_ADAPT= YES", "CFL_ADAPT= NO")
            path.write_text(cfg)
            return folder, cmd

        solve.configure = configure
    if not options.summarize_only:
        names = ("baseline", "enlarged") if options.hllc else ("enlarged",)
        for name in names:
            solve.HERE = bases[name]
            jobs = [("C", VARIANT, angle, 0., LEVEL, 250, 1, 4 if options.hllc else 2)
                    for angle in options.angle]
            with ThreadPoolExecutor(max_workers=4 if options.hllc else 3) as pool:
                statuses = list(pool.map(solve.solve, jobs))
            if any(statuses):
                raise SystemExit(1)
    rows = [result(base, alpha, geometry)
            for geometry, base in bases.items()
            for alpha in options.angle]
    save_results(root, "cruise_comparison.csv", rows)
    save_results(root, "cruise_equal_lift.csv", equal_lift_comparison(rows))
    if options.hllc:
        regions = [row for geometry, base in bases.items() for alpha in options.angle
                   for row in component_result(base, alpha, geometry)]
        save_results(root, "cruise_components.csv", regions)


if __name__ == "__main__":
    main()
