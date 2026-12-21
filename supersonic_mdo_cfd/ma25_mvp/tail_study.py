"""Screen rounded-tail shapes using the full airframe's Mach-plane areas."""

import argparse
import csv
from dataclasses import asdict, replace
from itertools import product
import json
from pathlib import Path

import numpy as np

from .airframe import BodyCST, Junction, generate_airframe, vsp_references
from .airframe_cli import export_airframe
from .area_rule import curvature_rms, mach_plane_areas
from .geometry import GeometryConfig
from .wing import WingPlanform
from .wing_cst import WingCST


def _plot(path, baseline, revised, stations, azimuths, areas):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (tail, area) = plt.subplots(2, 1, figsize=(9, 6.7), layout="constrained")
    colors = ("#805017", "#005B8A")
    styles = ("--", "-")
    for model, values, name, color, style in zip(
            (baseline, revised), areas, ("Pointed baseline", "Rounded tail"),
            colors, styles):
        roof = model.centerline_roof("fuselage")
        body = model.vertices[np.unique(model.faces[model.regions == "fuselage"])]
        center = body[np.isclose(body[:, 1], 0, atol=1e-9, rtol=0)]
        x, index = np.unique(center[:, 0], return_inverse=True)
        floor = np.full(len(x), np.inf)
        np.minimum.at(floor, index, center[:, 2])
        tail.plot(roof[:, 0], roof[:, 1], linestyle=style, color=color, label=name)
        tail.plot(x, floor, linestyle=style, color=color)
        area.plot(stations, values.mean(axis=0), linestyle=style, color=color, label=name)
    tail.set(xlim=(59, 73.4), xlabel="Longitudinal station X (m)", ylabel="Height Z (m)",
             title="Aft fuselage at the symmetry plane")
    tail.set_aspect("equal", adjustable="box")
    tail.axvspan(59, 61, color="#e3e8eb", label="Cargo envelope extent")
    area.set(xlabel="Mach-plane intercept on X axis (m)", ylabel="Projected area (m²)",
             title=f"Ma 3.5 projected Mach-plane sections, mean over {len(azimuths)} azimuths",
             ylim=(0, None))
    for ax in (tail, area):
        ax.grid(axis="y", alpha=0.25)
        ax.legend(frameon=False)
    fig.savefig(path, dpi=200, facecolor="white")
    plt.close(fig)


def run(vsp, baseline_directory, output):
    parameters = json.loads((baseline_directory / "parameters.json").read_text())
    baseline_record = json.loads((baseline_directory / "geometry_checks.json").read_text())
    envelope, cargo, _ = vsp_references(vsp)
    cargo = replace(cargo, clearance_m=parameters["cargo_clearance_m"])
    forebody = GeometryConfig(**parameters["forebody"], vertical_envelope=envelope)
    original_body = BodyCST(**parameters["fuselage"])
    junction = Junction(**parameters["junction"])
    wing = WingCST(**parameters["wing_cst"])
    planform = WingPlanform(**parameters["wing_planform"])

    def generate(body):
        return generate_airframe(forebody, cargo, body, junction, wing, wing_planform=planform,
                                 airfoil_directory=output)[0]

    baseline = generate(original_body)
    if baseline.geometry_hash != baseline_record["geometry_hash"]:
        raise ValueError("Replayed baseline does not match its recorded geometry")
    spacing = 1.
    stations = np.arange(-20., 141., spacing)
    azimuths = np.arange(0., 360., 22.5)
    mach = 3.5
    rows = []
    accepted = []
    for start, (radius, angle, cone_length), (width, height) in product(
            (63., 64., 64.75, 65.5),
            ((.4, 18., 1.2), (.25, 16., .75), (.15, 12., .45), (.10, 10., .25)),
            ((0., 0.), (-.10, .08), (.12, -.035))):
        body = replace(original_body, taper_start_m=start, tail_cap_radius_m=radius,
                       tail_cone_angle_deg=angle, tail_cone_length_m=cone_length,
                       waist_width_delta_m=width, waist_height_delta_m=height)
        row = {key: getattr(body, key) for key in
               ("taper_start_m", "tail_cap_radius_m", "tail_cone_angle_deg", "tail_cone_length_m",
                "waist_width_delta_m", "waist_height_delta_m")}
        try:
            model = generate(body)
        except ValueError as error:
            row["rejected"] = str(error)
        else:
            if model.cargo_vertical_margin_m < baseline.cargo_vertical_margin_m - 1e-7:
                row["rejected"] = "Vertical cargo margin lower than the baseline"
            else:
                score = curvature_rms(mach_plane_areas(model.vertices, model.faces, stations,
                                                        mach, azimuths), spacing)
                row.update(curvature_rms=score, cargo_vertical_margin_m=model.cargo_vertical_margin_m,
                           geometry_hash=model.geometry_hash)
                accepted.append((score, body, model))
        rows.append(row)
    if not accepted:
        raise ValueError("No rounded-tail geometry passed the constraints")
    _, body, revised = min(accepted, key=lambda item: item[0])
    parameters["fuselage"] = asdict(body)
    result = export_airframe(vsp, output, parameters)
    if result["geometry_hash"] != revised.geometry_hash:
        raise ValueError("Export did not reproduce the selected geometry")

    comparisons = {}
    for spacing, step in ((2., 45.), (1., 22.5), (.5, 15.)):
        stations = np.arange(-20., 141., spacing)
        azimuths = np.arange(0., 360., step)
        areas = [mach_plane_areas(m.vertices, m.faces, stations, mach, azimuths)
                 for m in (baseline, revised)]
        comparisons[str(spacing)] = {"azimuth_count": len(azimuths),
                                     "curvature_rms": [curvature_rms(a, spacing) for a in areas]}
    with (output / "mach_plane_areas.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("azimuth_deg", "x_intercept_m", "baseline_area_m2", "rounded_area_m2"))
        for i, phi in enumerate(azimuths):
            writer.writerows(zip(np.full(len(stations), phi), stations, areas[0][i], areas[1][i]))
    _plot(output / "tail_area_comparison.png", baseline, revised, stations, azimuths, areas)
    receipt = {"mach": mach, "baseline": str(baseline_directory.resolve()),
               "baseline_geometry_hash": baseline.geometry_hash, "selected_geometry_hash": revised.geometry_hash,
               "curvature_method": "Unweighted RMS of centered second differences of YZ-projected areas",
               "comparisons_baseline_then_rounded": comparisons, "candidates": rows}
    (output / "tail_study.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(comparisons, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vsp-baseline", required=True, type=Path)
    parser.add_argument("--pointed-baseline", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    run(args.vsp_baseline, args.pointed_baseline, args.output)


if __name__ == "__main__":
    main()
