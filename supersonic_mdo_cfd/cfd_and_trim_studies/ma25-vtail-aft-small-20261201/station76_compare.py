"""Compare the 76 m V-tail station with the 73 m and 78 m cruise references."""
import json

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

from aft_pressure_diagnosis import EDGES, lerp, load_case
from station_compare import (
    AFT_SMALL, BASE_SMALL, C_REF, Q, ROOT, S, TARGET_CL, XCG, X_REF,
    at_value, case_states, interpolate, read_csv, read_json, write_csv,
)
from sweep import MAC

MIDDLE = "area-165-aft-3"
STATIONS = ((73, BASE_SMALL), (76, MIDDLE), (78, AFT_SMALL))


def case_files(name):
    return sorted((ROOT / name / "airframe" / "coarse").glob("M3.5-a*/result.json"))


def middle_cases():
    variants = [MIDDLE, *(path.name for path in sorted(ROOT.glob(MIDDLE + "-inc-*")))]
    valid = []
    for name in variants:
        states = case_states(name, XCG)
        if len(states) < 2:
            continue
        point = at_value(states, "cl", TARGET_CL)
        if point is not None:
            valid.append((name, point))
    return sorted(valid, key=lambda pair: pair[1]["incidence_deg"])


def neutral_point(name):
    force_moment = []
    for path in case_files(name):
        case = read_json(path)
        if not case["stable"]:
            raise ValueError(f"Unstable solution {path}")
        history = read_csv(path.with_name("history.csv"))[-30:]
        normal_coeff = sum(float(value) for row in history
                           for key, value in row.items() if key.strip() == "CFz") / len(history)
        force_moment.append((normal_coeff, case["cm"]))
    (f0, m0), (f1, m1) = force_moment
    return X_REF - C_REF * (m1 - m0) / (f1 - f0)


def pressure_bands(name, lift_matched):
    paths = case_files(name)
    a, b = (read_json(path) for path in paths)
    if not a["stable"] or not b["stable"]:
        raise ValueError(f"Unstable solution in {name}")
    key, target = ("cl", TARGET_CL) if lift_matched else ("alpha_deg", 5.5)
    return lerp(*(load_case(path.parent, 3.5, XCG) for path in paths),
                (target - a[key]) / (b[key] - a[key]))


def aft_cp(pressure):
    upper_fuselage = pressure[2, 0]
    bands = (EDGES[:-1] >= 78) & (EDGES[1:] <= 85)
    area, cp_area, *_ = upper_fuselage[bands].sum(axis=0)
    return cp_area / area


def run():
    previous = read_json(ROOT / "station-compare.json")
    trim = previous["trim"].copy()
    brackets = previous["trim_brackets"].copy()
    intermediate = middle_cases()
    print("76 m pressure cases", [(name, p["incidence_deg"], p["residual_mnm"]) for name, p in intermediate])
    for (name_a, a), (name_b, b) in zip(intermediate, intermediate[1:]):
        point = interpolate(a, b, "residual_mnm", 0.0)
        if point is not None:
            trim[MIDDLE] = point
            brackets[MIDDLE] = [name_a, name_b]
            break
    if MIDDLE not in trim:
        raise ValueError("76 m trim not bracketed")

    comparison = []
    common_profiles = []
    trim_profiles = []
    for station, name in STATIONS:
        solution = trim[name]
        first, second = brackets[name]
        inc_a, inc_b = (read_json(ROOT / variant / "design.json")["incidence"] for variant in (first, second))
        trim_fraction = (solution["incidence_deg"] - inc_a) / (inc_b - inc_a)
        both_trimmed = lerp(pressure_bands(first, True), pressure_bands(second, True), trim_fraction)
        if abs(solution["cl"] - TARGET_CL) > 1e-9 or abs(solution["residual_mnm"]) > 1e-9:
            raise ValueError(f"Invalid equilibrium for {station} m")
        wingbody = both_trimmed[:4, :, :, 3:].sum()
        np.testing.assert_allclose(wingbody, solution["non_vtail_moment_mnm"], atol=1e-8)
        common = pressure_bands(name, False)
        root = read_json(ROOT / name / "geometry.json")["installed_surfaces"]["vertical_tail"]
        neutral = lerp(neutral_point(first), neutral_point(second), trim_fraction)
        comparison.append(dict(
            root_station_m=station, reference_inc_lever_m=root["lift_x_m"] - XCG,
            trim_incidence_deg=solution["incidence_deg"], trim_alpha_deg=solution["alpha_deg"],
            trim_downforce_kn=-solution["vtail_lift_kn"],
            trim_vtail_moment_mnm=solution["vtail_moment_mnm"],
            trim_fuselage_moment_mnm=solution["fuselage_moment_mnm"],
            trim_other_moment_mnm=solution["non_vtail_moment_mnm"],
            trim_pressure_drag_kn=solution["cd_pressure"] * Q * S / 1000,
            trim_cd_pressure=solution["cd_pressure"],
            trim_neutral_point_m=neutral, trim_static_margin_pct=100 * (neutral - XCG) / MAC,
            cp_78_85_trim=aft_cp(both_trimmed), cp_78_85_same_alpha_inc=aft_cp(common),
        ))
        common_profiles.append(common[2, 0])
        trim_profiles.append(both_trimmed)
    write_csv(ROOT / "station76-comparison.csv", comparison)
    print(json.dumps(comparison, indent=2, ensure_ascii=False))
    plot(comparison, common_profiles, trim_profiles)


def plot(comparison, common_profiles, trim_profiles):
    font_manager.fontManager.addfont(r"C:\Windows\Fonts\simhei.ttf")
    plt.rcParams.update({"font.family": ["SimHei", "DejaVu Sans"], "axes.unicode_minus": False,
                         "axes.spines.top": False, "axes.spines.right": False})
    fig, (ax_cp, ax_moment) = plt.subplots(2, 1, figsize=(10, 7.2),
                                          sharex=True, layout="constrained")
    mask = EDGES[:-1] >= 70
    x = ((EDGES[1:] + EDGES[:-1]) / 2)[mask]
    for row, common, trimmed, color in zip(
            comparison, common_profiles, trim_profiles, ("#657996", "#167a73", "#a25125")):
        label = f"V 尾根部 {row['root_station_m']} m"
        ax_cp.plot(x, common[mask, 1] / common[mask, 0], marker="o", color=color, label=label)
        body = trimmed[2, :, :, 3:].sum(axis=(0, 2))
        ax_moment.plot(x, body[mask], marker="o", color=color, label=label)
    ax_cp.set(title="后机身上表面压力（迎角 5.50°，V 尾安装角 −19°）", ylabel=r"平均 $C_p$")
    ax_moment.set(title="各自配平时的机身俯仰压力矩", xlabel="机鼻后站位 / m",
                  ylabel="分段压力矩 / (MN·m)")
    for ax in (ax_cp, ax_moment):
        ax.axhline(0, color="#43505b", linewidth=.7)
        ax.axvspan(78, 85, color="#738196", alpha=.10)
        ax.grid(alpha=.21, axis="y")
        ax.legend(frameon=False)
    fig.savefig(ROOT / "station76-pressure-comparison.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    run()
