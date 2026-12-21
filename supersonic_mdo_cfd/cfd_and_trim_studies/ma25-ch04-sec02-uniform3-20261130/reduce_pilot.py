"""Summarize the Ma 3.5 pressure-polar pilot against the accepted geometry."""
import csv
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
CAP = OUT / "ma35-wing-incidence-cap3-20261130"
GEOMETRY = CAP / "cases/fore-0.5_wing+3.0"
GRID = HERE / "with-v-tail/coarse"
ORIGINAL_GRID = GEOMETRY / "with-v-tail/coarse"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def reduce_case(path, order):
    with (path / "history.csv").open(newline="") as stream:
        reader = csv.reader(stream, skipinitialspace=True)
        columns = [value.strip() for value in next(reader)]
        history = np.asarray(list(reader), dtype=float)

    cfg = dict(tuple(part.strip() for part in line.split("=", 1))
               for line in (path / "case.cfg").read_text().splitlines() if "=" in line)
    reference = {"mach": 3.5, "area_m2": 1200., "length_m": 34.8472212710228,
                 "moment_x_m": 44.816, "dynamic_pressure_pa": 18462.7}
    keys = ("MACH_NUMBER", "REF_AREA", "REF_LENGTH", "REF_ORIGIN_MOMENT_X")
    assert all(float(cfg[key]) == reference[name]
               for key, name in zip(keys, list(reference)[:4]))
    assert cfg["SOLVER"] == "EULER" and cfg["SIDESLIP_ANGLE"] == "0.0"
    assert cfg["MUSCL_FLOW"] == {1: "NO", 2: "YES"}[order]
    assert np.isclose(.5 * 1.4 * 3.5**2 * float(cfg["FREESTREAM_PRESSURE"]),
                      reference["dynamic_pressure_pa"])
    saved = read(path / "result.json")
    assert saved["exit_code"] == 0 and len(history) == saved["iterations"]
    assert saved["mach"] == reference["mach"] and saved["alpha_deg"] == float(cfg["AOA"])
    assert np.isfinite(history).all()
    result = {"alpha_deg": saved["alpha_deg"], "spatial_order": order,
              "iterations": len(history), "iteration_screen_pass": saved["stable"]}
    for name, field in (("cl", "CL"), ("cd_p", "CD"), ("cm", "CMy"), ("cfz", "CFz")):
        values = history[-30:, columns.index(field)]
        result[name] = float(values.mean())
        result[f"{name}_last30_span"] = float(np.ptp(values))
        if name != "cfz":
            assert np.isclose(saved[name], result[name])
    result["ld_p"] = result["cl"] / result["cd_p"]
    residual = history[:, columns.index("rms[Rho]")]
    result["final_log10_rms_density"] = float(residual[-1])
    result["rms_density_drop_decades"] = float(residual[0] - residual[-1])
    result["case_dir"] = path.relative_to(OUT).as_posix()
    return result, reference


def main():
    candidate = read(CAP / "result.json")["candidates"]["uniform3"]
    geometry = read(GEOMETRY / "geometry.json")
    surface = GEOMETRY / "with-v-tail.stl"
    assert candidate["geometry_hash"] == geometry["geometry"]["geometry_hash"]
    assert candidate["mesh"]["source_sha256"] == digest(surface)
    assert candidate["mesh"]["fluid_sha256"] == digest(GRID / "fluid.su2")
    assert candidate["mesh"]["fluid_sha256"] == digest(ORIGINAL_GRID / "fluid.su2")
    with np.load(GEOMETRY / "tagged-source-surface.npz") as data:
        surface_regions = np.unique(data["regions"]).tolist()

    records = []
    for alpha in (3.5, 4., 4.5, 5., 5.5):
        row, reference = reduce_case(ORIGINAL_GRID / f"M3.5-a{alpha:+05.2f}", 1)
        records.append(row)
    for alpha, order in ((-3., 1), (-2., 1), (0., 1), (4.5, 2)):
        suffix = "-m2" if order == 2 else ""
        row, _ = reduce_case(GRID / f"M3.5-a{alpha:+05.2f}{suffix}", order)
        records.append(row)
    records.sort(key=lambda row: (row["spatial_order"], row["alpha_deg"]))

    results = {
        "report_section": "4.2",
        "geometry_source": GEOMETRY.relative_to(OUT).as_posix(),
        "geometry_hash": candidate["geometry_hash"],
        "surface_sha256": candidate["mesh"]["source_sha256"],
        "fluid_grid_sha256": candidate["mesh"]["fluid_sha256"],
        "surface_regions": surface_regions,
        "design": {
            "section_y_m": candidate["section_y_m"],
            "section_incidence_deg": candidate["section_incidence_deg"],
            "forebody_incidence_deg": candidate["forebody_deg"],
            "main_wing_exposed_projected_area_m2": candidate["exposed_wing_area_m2"],
            "airframe_wetted_area_m2": geometry["geometry"]["wet_area_m2"],
        },
        "volume_cells": candidate["mesh"]["volume_elements"],
        "solver_reference": reference,
        "report_area_m2": 1231.,
        "coefficient_area_scale_at_fixed_load": 1200. / 1231.,
        "results": records,
    }
    local = [row for row in records if (row["spatial_order"] == 1 and
                                       3.5 <= row["alpha_deg"] <= 5.5)]
    assert all(row["iteration_screen_pass"] for row in local)
    inputs = [np.radians(row["alpha_deg"]) for row in local]
    cl = [row["cl"] for row in local]
    slope = float(np.polyfit(inputs, cl, 1)[0])
    results["cruise_lift_slope_per_rad"] = slope
    results["cruise_lift_slope_on_report_area_per_rad"] = slope * 1200. / 1231.

    zeros = {row["alpha_deg"]: row for row in records
             if row["alpha_deg"] in (-3., -2., 0.) and row["iteration_screen_pass"]}
    if {-3., -2.} <= zeros.keys():
        left, right = zeros[-3.], zeros[-2.]
        assert left["cl"] < 0. < right["cl"]
        weight = -left["cl"] / (right["cl"] - left["cl"])
        results["zero_lift_interpolation"] = {
            name: left[name] + weight * (right[name] - left[name])
            for name in ("alpha_deg", "cd_p")
        }
        results["zero_lift_interpolation"]["alpha_bracket_deg"] = [-3., -2.]

    first, second = [row for row in records if row["alpha_deg"] == 4.5]
    if second["iteration_screen_pass"]:
        results["change_order2_minus_order1_at_4p5"] = {
            key: second[key] - first[key] for key in ("cl", "cd_p", "cm", "ld_p")
        }

    (HERE / "evidence.json").write_text(json.dumps(results, indent=2) + "\n",
                                       encoding="utf-8")
    with (HERE / "pressure-polar.csv").open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    main()
