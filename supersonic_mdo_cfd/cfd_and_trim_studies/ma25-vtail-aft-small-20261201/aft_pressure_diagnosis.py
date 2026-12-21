"""Split aft pressure loads into upper/lower wall and axial/vertical moment."""
import csv
import struct

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np

from station_compare import AFT_SMALL, BASE_SMALL, Q, ROOT, XCG, read_json, wall_loads

EDGES = np.array([-1, 28.5, 40, 55, 65, 70, 73, 75, 78, 80, 82, 85, 87, 91])
COMPONENTS = ("forebody", "wing", "fuselage", "fins", "vtail")
SIDES = ("upper", "lower")
VARIABLES = ("area_projected_m2", "cp_area_m2", "fz_kn", "pitch_fz_mnm", "pitch_fx_mnm")
REGIONS = ("forebody", "main_wing", "fuselage", "ventral_fin", "vertical_tail")
STATIONS = (BASE_SMALL, AFT_SMALL)


def load_case(folder, mach, cg):
    mesh_path = folder.parent / "fluid.su2"
    with (folder / "restart.dat").open("rb") as stream:
        magic, fields, nodes, _, _ = struct.unpack("<5i", stream.read(20))
        labels = [stream.read(33).split(b"\0", 1)[0].decode() for _ in range(fields)]
        if magic != 535532 or labels[3:] != ["Density", "Momentum_x", "Momentum_y", "Momentum_z", "Energy"]:
            raise ValueError(f"Unexpected SU2 restart format in {folder}")
        values = np.fromfile(stream, dtype="<f8", count=fields * nodes).reshape(nodes, fields)
    faces = wall_loads.wall_triangles(mesh_path)
    vertices = values[faces, :3]
    centers = vertices.mean(axis=1)
    normals = np.cross(vertices[:, 1] - vertices[:, 0], vertices[:, 2] - vertices[:, 0]) / 2
    volume = np.einsum("ij,ij->", centers, normals) / 3
    if abs(volume) < 1e-6:
        raise ValueError(f"Indeterminate orientation in {folder}")
    normals *= np.sign(volume)
    pressure = (wall_loads.GAMMA - 1) * (
        values[:, 7] - np.einsum("ij,ij->i", values[:, 4:7], values[:, 4:7]) / (2 * values[:, 3])
    )
    cp_vertices = 2 * (pressure[faces] - 1 / (wall_loads.GAMMA * mach**2))
    cp_mean = cp_vertices.mean(axis=1)
    lever = vertices - [cg, 0, 0]
    cp_lever = (np.einsum("ij,ijk->ik", cp_vertices, lever)
                + cp_vertices.sum(axis=1)[:, None] * lever.sum(axis=1)) / 12
    force_z = -Q * normals[:, 2] * cp_mean
    moment_zload = Q * cp_lever[:, 0] * normals[:, 2]
    moment_xload = -Q * cp_lever[:, 2] * normals[:, 0]
    tree, regions = wall_loads.region_tree(folder.parents[2].name)
    region = regions[tree.query(centers)[1]]
    groups = [np.char.startswith(region, prefix) for prefix in REGIONS]
    groups[1] |= np.char.startswith(region, "wing_body")
    if not np.all(np.sum(groups, axis=0) == 1):
        raise ValueError(f"Unmapped wall in {folder}")
    station = np.searchsorted(EDGES, centers[:, 0], side="right") - 1
    if not np.all((station >= 0) & (station < len(EDGES) - 1)):
        raise ValueError(f"Wall outside stations in {folder}")
    side = normals[:, 2] < 0
    projection = np.abs(normals[:, 2])
    fields = np.column_stack([projection, cp_mean * projection, force_z / 1e3,
                              moment_zload / 1e6, moment_xload / 1e6])
    result = np.zeros((len(COMPONENTS), 2, len(EDGES) - 1, len(VARIABLES)))
    for index, mask in enumerate(groups):
        np.add.at(result[index], (side[mask].astype(int), station[mask]), fields[mask])
    return result


def lerp(first, second, fraction):
    if not 0 <= fraction <= 1:
        raise ValueError(f"Requested state outside pressure bracket ({fraction})")
    return first + fraction * (second - first)


def run():
    reference = read_json(ROOT / "station-compare.json")
    equal_lift = {}
    common_alpha = {}
    variants = tuple(dict.fromkeys((*STATIONS, *(name for pair in reference["trim_brackets"].values() for name in pair))))
    for variant in variants:
        files = sorted((ROOT / variant / "airframe" / "coarse").glob("M3.5-a*/result.json"))
        first, second = (read_json(path) for path in files)
        if not (first["stable"] and second["stable"]):
            raise ValueError(f"Unsteady pressure solution in {variant}")
        a, b = (load_case(path.parent, reference["mach"], XCG) for path in files)
        common_alpha[variant] = lerp(a, b, (5.5 - first["alpha_deg"]) / (second["alpha_deg"] - first["alpha_deg"]))
        equal_lift[variant] = lerp(a, b, (reference["target_cl"] - first["cl"]) / (second["cl"] - first["cl"]))
    trim = {}
    for variant, (first, second) in reference["trim_brackets"].items():
        low, high = (reference["equal_lift"][name]["incidence_deg"] for name in (first, second))
        incidence = reference["trim"][variant]["incidence_deg"]
        trim[variant] = lerp(equal_lift[first], equal_lift[second], (incidence - low) / (high - low))
    groups = {"alpha_5.5": common_alpha, "trim": trim}
    rows = []
    for condition, cases in groups.items():
        reference_key = "common_alpha" if condition == "alpha_5.5" else "trim"
        for variant in STATIONS:
            data = cases[variant]
            for index, component in enumerate(COMPONENTS):
                moment = data[index, :, :, 3:].sum()
                np.testing.assert_allclose(moment, reference[reference_key][variant][component+"_moment_mnm"], atol=1e-8)
                for side_index, side in enumerate(SIDES):
                    for station, (start, end) in enumerate(zip(EDGES, EDGES[1:])):
                        values = dict(zip(VARIABLES, data[index, side_index, station]))
                        cp = values["cp_area_m2"] / values["area_projected_m2"] if values["area_projected_m2"] else ""
                        rows.append(dict(condition=condition, case=variant, component=component, side=side,
                                         x_start_m=start, x_end_m=end, cp_projected_mean=cp, **values))
    with (ROOT / "aft-pressure-diagnosis.csv").open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    for condition, cases in groups.items():
        delta = cases[AFT_SMALL] - cases[BASE_SMALL]
        print(condition)
        for index in (1, 2):
            for side_index, side in enumerate(SIDES):
                print(COMPONENTS[index], side, "x=73..91",
                      delta[index, side_index, EDGES[:-1] >= 73].sum(axis=0).round(5))
    plot(groups)


def plot(groups):
    font_manager.fontManager.addfont(r"C:\Windows\Fonts\simhei.ttf")
    plt.rcParams.update({"font.family": ["SimHei", "DejaVu Sans"], "axes.unicode_minus": False,
                         "axes.spines.top": False, "axes.spines.right": False})
    show = EDGES[:-1] >= 70
    x = (EDGES[:-1] + EDGES[1:]) / 2
    width = np.diff(EDGES)
    figure, (ax0, ax1) = plt.subplots(2, 1, figsize=(10.0, 7.0), sharex=True, layout="constrained")
    before = groups["alpha_5.5"][BASE_SMALL]
    after = groups["alpha_5.5"][AFT_SMALL]
    for side_index, (name, color) in enumerate((("机身上表面", "#126f72"), ("机身下表面", "#ac5523"))):
        a, b = before[2, side_index, show], after[2, side_index, show]
        ax0.plot(x[show], b[:, 1] / b[:, 0] - a[:, 1] / a[:, 0],
                 marker="o", color=color, label=name)
    ax0.set(title="同迎角、同安装角下后移 5 m 的机身压力变化",
            ylabel=r"平均 $\Delta C_p$")
    ax0.legend(loc="best", frameon=False)
    delta = groups["trim"][AFT_SMALL] - groups["trim"][BASE_SMALL]
    body = delta[2, :, :, 3:].sum(axis=(0, 2))
    wing = delta[1, :, :, 3:].sum(axis=(0, 2))
    ax1.bar(x[show] - width[show] * 0.18, body[show], width[show] * 0.34,
            color="#126f72", label="机身")
    ax1.bar(x[show] + width[show] * 0.18, wing[show], width[show] * 0.34,
            color="#617896", label="主翼及翼身融合段")
    ax1.set(title="各自配平时后移 5 m 的分站位俯仰压力矩变化",
            xlabel="机鼻后站位 / m", ylabel=r"$\Delta M_y$ / (MN·m)")
    ax1.legend(loc="best", frameon=False)
    for ax in (ax0, ax1):
        ax.axhline(0, color="#43505b", linewidth=0.8)
        ax.axvspan(73, 85, color="#717e89", alpha=0.08)
        ax.grid(alpha=0.2, axis="y")
    figure.savefig(ROOT / "aft-pressure-diagnosis.png", dpi=180)
    plt.close(figure)


if __name__ == "__main__":
    run()
