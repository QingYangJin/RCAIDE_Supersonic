"""Run the Ma25 1.5% wing angle sweep on the two established grids."""
import argparse
import csv
import json
from dataclasses import asdict, replace
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
REFERENCE = ROOT.parent / "cruise-wing-thickness-2pct-20261129" / "recompute.py"
SPEC = spec_from_file_location("ma25_cruise_reference", REFERENCE)
reference = module_from_spec(SPEC)
SPEC.loader.exec_module(reference)

THICKNESS = .015
ANGLES = (0., 1., *(step / 4 for step in range(8, 21)), 6., 7., 8., 9., 10.,
          10.25, 10.5, 11., 12.)
GRIDS = ("fine", "search")


def run(fidelity):
    grid = reference.GRIDS[fidelity]
    receipt, *_ = reference.inputs()
    baseline = reference.design_at(receipt["point"])
    airfoil = reference.airfoil_with_thickness(baseline.airfoil, THICKNESS)
    design = replace(baseline, airfoil=airfoil)
    upper, lower = airfoil.ordinates(reference.X)
    base_upper, base_lower = baseline.airfoil.ordinates(reference.X)
    thickness = float((upper - lower).max())
    assert np.isclose(thickness, THICKNESS, rtol=0, atol=1e-12)
    assert np.allclose(upper + lower, base_upper + base_lower, rtol=0, atol=1e-14)

    destination = ROOT / fidelity
    coordinate_file = airfoil.coordinate_file(destination / "geometry")
    mesh = reference.forebody_grid(design, grid["forebody"])
    reference.solver.Flow = reference.cruise_flow
    rows = []
    for start in range(0, len(ANGLES), 10):
        batch = ANGLES[start:start + 10]
        rows.extend(reference.solver.high_speed(design, mesh, grid["high"], batch,
                                                destination / f"angles-{start // 10 + 1}"))
    assert tuple(row["alpha"] for row in rows) == ANGLES
    reference.force_columns(rows, design.reference.area_m2)
    target_cl = reference.WEIGHT / (reference.Q * design.reference.area_m2)
    for row in rows:
        row["lift_fraction_of_weight"] = row["cl"] / target_cl

    corridor = [row for row in rows if 2 <= row["alpha"] <= 4]
    summary = {
        "source_candidate": receipt["key"],
        "source_baseline_geometry_sha256": receipt["geometry"]["hash"],
        "fidelity": fidelity,
        "grid": {"wing": grid["high"], "forebody": grid["forebody"]},
        "mach": reference.MACH,
        "altitude_km": 26.,
        "dynamic_pressure_pa": reference.Q,
        "required_lift_n": reference.WEIGHT,
        "target_cl": target_cl,
        "reference": asdict(design.reference),
        "maximum_thickness_to_chord": thickness,
        "x_over_c_of_max_thickness": float(reference.X[(upper - lower).argmax()]),
        "airfoil_coordinates": str(coordinate_file.relative_to(ROOT)),
        "airfoil": asdict(airfoil),
        "peak": max(rows, key=lambda row: row["ld"]),
        "peak_within_2_to_4_deg": max(corridor, key=lambda row: row["ld"]),
        "max_cl_within_2_to_4_deg": max(row["cl"] for row in corridor),
        "angles_deg": list(ANGLES),
    }
    with (destination / "polar.csv").open("w", newline="", encoding="ascii") as stream:
        writer = csv.DictWriter(stream, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (destination / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf8")
    print(json.dumps({key: summary[key] for key in
                      ("fidelity", "peak", "peak_within_2_to_4_deg")}, indent=2))


def plot():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"font.family": ["Microsoft YaHei", "DejaVu Sans"],
                         "axes.spines.top": False, "axes.spines.right": False})
    figure, (ratio_axis, lift_axis) = plt.subplots(1, 2, figsize=(11, 4.15), layout="constrained")
    for fidelity, color, label in zip(GRIDS, ("#00786f", "#536882"), ("细网格", "另一档网格")):
        path = ROOT / fidelity
        with (path / "polar.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        summary = json.loads((path / "summary.json").read_text(encoding="utf8"))
        angles = [float(row["alpha"]) for row in rows]
        for axis, key in ((ratio_axis, "ld"), (lift_axis, "cl")):
            axis.plot(angles, [float(row[key]) for row in rows], ".-", label=label,
                      color=color, lw=1.7, ms=5)
        peak = summary["peak"]
        ratio_axis.scatter(peak["alpha"], peak["ld"], s=64, zorder=4,
                           facecolor=color, edgecolor="white")
    ratio_axis.set(ylabel="$L/D$", title="升阻比随迎角变化")
    lift_axis.set(ylabel="$C_L$", title="升力与平飞需求")
    lift_axis.axhline(summary["target_cl"], color="#a25131", ls="--", lw=1.4,
                      label="平飞所需升力")
    for axis in (ratio_axis, lift_axis):
        axis.axvspan(2, 4, alpha=.12, color="#42a894", label="巡航迎角范围")
        axis.set(xlim=(0, 12), xlabel="迎角 (°)")
        axis.grid(alpha=.22)
        axis.legend(frameon=False)
    figure.suptitle("Ma25 · 全翼相对厚度 1.5% · Ma 3.5 / 26 km", weight="bold")
    figure.savefig(ROOT / "angle_sweep.png", dpi=185, facecolor="white")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=(*GRIDS, "plot"))
    args = parser.parse_args()
    if args.action == "plot":
        plot()
    else:
        run(args.action)
