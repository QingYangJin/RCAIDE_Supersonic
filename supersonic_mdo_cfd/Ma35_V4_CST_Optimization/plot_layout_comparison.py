"""Compare the archived v4 airframe with a replayed Pareto design."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
import numpy as np

from ma25_mvp.wing_cst import WingCST


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_mesh(path, expected_hash):
    with np.load(path, allow_pickle=False) as mesh:
        vertices, faces, regions = (mesh[field] for field in ("vertices", "faces", "regions"))
    digest = sha256(vertices.astype("<f8").tobytes() + faces.astype("<i8").tobytes()
                    + regions.astype("S32").tobytes()).hexdigest()
    if digest != expected_hash:
        raise ValueError(f"Geometry hash mismatch for {path}")
    return vertices, faces, regions


def plan_halfwidth(mesh, stations):
    vertices, faces, _ = mesh
    edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    start, stop = vertices[np.unique(edges, axis=0), :2].transpose(1, 0, 2)
    lo, hi = np.minimum(start[:, 0], stop[:, 0]), np.maximum(start[:, 0], stop[:, 0])
    halfwidth = []
    for x in stations:
        intersects = (lo <= x) & (hi >= x)
        a, b = start[intersects], stop[intersects]
        dx = b[:, 0] - a[:, 0]
        fraction = np.divide(x - a[:, 0], dx, out=np.zeros(len(dx)), where=dx != 0)
        ys = a[:, 1] + fraction * (b[:, 1] - a[:, 1])
        halfwidth.append(max(np.abs(ys).max(), np.abs(b[dx == 0, 1]).max(initial=0.0)))
    return np.asarray(halfwidth)


def forebody_centerline(mesh, skin):
    vertices, faces, regions = mesh
    points = vertices[np.unique(faces[regions == f"forebody_{skin}"])]
    points = points[np.abs(points[:, 1]) < 1e-8]
    return points[np.argsort(points[:, 0])][:, [0, 2]]


def exposed_stations(full_stations, root):
    return np.vstack((root, np.asarray(full_stations)[1:]))


def draw(baseline_mesh, run, candidate_id):
    baseline = Path(__file__).resolve().parent / "baseline"
    checks = read_json(baseline / "geometry_checks.json")
    baseline_params = read_json(baseline / "parameters.json")
    candidate = next(record for record in read_json(run / "pareto_parameters.json")
                     if record["id"] == candidate_id)
    replay_mesh = run / "replay" / str(candidate_id) / "airframe.npz"
    meshes = (load_mesh(baseline_mesh, checks["geometry_hash"]),
              load_mesh(replay_mesh, candidate["geometry"]["geometry_hash"]))
    alignment = checks["vsp_v4_alignment"]
    leading = [np.asarray(alignment["generated_exposed_wing_le_m"]),
               exposed_stations(candidate["resolved_design"]["wing"]["leading"],
                                checks["wing_root_le_m"])]
    chords = np.asarray(alignment["generated_exposed_wing_chords_m"])
    upper = [forebody_centerline(mesh, "upper") for mesh in meshes]
    lower = [forebody_centerline(mesh, "lower") for mesh in meshes]
    airfoils = [WingCST(**params) for params in
                (baseline_params["wing_cst"], candidate["resolved_design"]["airfoil"])]
    chord_fraction = np.linspace(0.0, 1.0, 1001)
    yz = [airfoil.ordinates(chord_fraction) for airfoil in airfoils]
    camber = [100 * np.mean(ordinates, axis=0) for ordinates in yz]
    shifts = leading[1] - leading[0]
    sweep = [float(np.degrees(np.arctan2(*(points[2] - points[1])[:2]))) for points in leading]
    upper_change = upper[1][:, 1] - upper[0][:, 1]
    lower_change = lower[1][:, 1] - lower[0][:, 1]
    assert np.allclose(upper[1][:, 0], upper[0][:, 0], atol=1e-9, rtol=0)
    assert np.allclose(lower[1], lower[0], atol=1e-9, rtol=0)
    assert np.allclose(np.diff(yz[0], axis=0), np.diff(yz[1], axis=0), atol=1e-12, rtol=0)

    font = Path(matplotlib.get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"
    chinese = Path("C:/Windows/Fonts/msyh.ttc")
    if chinese.is_file():
        font = chinese
    font_manager.fontManager.addfont(font)
    plt.rcParams.update({"font.family": font_manager.FontProperties(fname=font).get_name(),
                         "axes.unicode_minus": False})
    baseline_style = {"color": "#204768", "linestyle": "--", "linewidth": 1.8}
    optimized_style = {"color": "#B74716", "linestyle": "-", "linewidth": 1.9}
    styles = (baseline_style, optimized_style)
    fig = plt.figure(figsize=(13, 8), facecolor="white", layout="constrained")
    grid = fig.add_gridspec(3, 2, width_ratios=(1.6, 1), height_ratios=(0.22, 1, 1))
    banner = fig.add_subplot(grid[0, :])
    banner.set_axis_off()
    banner.text(0.0, .76, "Ma35 v4 优化前后布局对照", fontsize=21, weight="bold",
                color="#162332", transform=banner.transAxes, va="center")
    banner.legend([Line2D([], [], **style) for style in styles],
                  ["原始 v4", f"候选 {candidate_id}"], loc="lower left",
                  bbox_to_anchor=(0, -0.15), ncol=2, frameon=False, borderaxespad=0.)
    plan = fig.add_subplot(grid[1, 0])
    wing = fig.add_subplot(grid[2, 0])
    forebody = fig.add_subplot(grid[1, 1])
    profile = fig.add_subplot(grid[2, 1])
    for ax in (plan, wing, forebody, profile):
        ax.set_axisbelow(True)
        ax.grid(color="#e7edf2", linewidth=0.7)
        ax.spines[["top", "right"]].set_visible(False)

    x = np.linspace(0, 90, 721)
    widths = [plan_halfwidth(mesh, x) for mesh in meshes]
    for width, style in zip(widths[::-1], styles[::-1]):
        for sign in (-1, 1):
            plan.plot(x, sign * width, **style)
    cargo = checks["cargo_envelope"]
    plan.add_patch(Rectangle((cargo["x_min_m"], cargo["y_min_m"]), cargo["length_m"],
                             cargo["width_m"], facecolor="#EBEFF3", edgecolor="#667482",
                             linestyle=":", zorder=0))
    plan.text(63, 0, "货舱", fontsize=8, ha="center", va="center", color="#39495A")
    plan.set(xlim=(-3, 93), ylim=(-30, 30), xlabel="纵向 X (m)", ylabel="横向 Y (m)")
    plan.set_aspect("equal", adjustable="box")
    plan.set_title("俯视外包络", loc="left")

    for points, style in zip(leading[::-1], styles[::-1]):
        wing.plot(points[:, 0], points[:, 1], **style)
        wing.plot(points[:, 0] + chords, points[:, 1], **style)
    wing.scatter(leading[0][1, 0], leading[0][1, 1], color="#202A34", s=16, zorder=3)
    wing.text(leading[0][1, 0] - 0.35, leading[0][1, 1] + 0.65, "折点",
              fontsize=9, ha="right")
    for points, marker, style in zip(leading, ("o", "D"), styles):
        wing.scatter(points[-1, 0], points[-1, 1], marker=marker, s=21,
                     color=style["color"], zorder=4)
    wing.annotate(f"翼尖后移 {shifts[-1, 0]:.2f} m", xy=leading[1][-1, :2],
                  xytext=(65, 31.5), ha="center", fontsize=9,
                  arrowprops={"arrowstyle": "->", "color": "#495766"})
    wing.set(xlim=(47, 83), ylim=(7, 34), xlabel="纵向 X (m)", ylabel="横向 Y (m)")
    wing.set_aspect("equal", adjustable="box")
    wing.set_title("右外翼前缘与后缘", loc="left")

    for curve, style in zip(upper[::-1], styles[::-1]):
        forebody.plot(*curve.T, **style)
    forebody.plot(*lower[0].T, color="#4C5660", linewidth=1.1)
    forebody.text(12, -.98, "重合的下表面", color="#4C5660", fontsize=9, ha="center")
    forebody.set(xlim=(0, 24), xlabel="纵向 X (m)", ylabel="垂向 Z (m)")
    forebody.set_title("乘波体前体中心线", loc="left")
    for values, style in zip(camber[::-1], styles[::-1]):
        profile.plot(chord_fraction, values, **style)
    profile.set(xlim=(0, 1), ylim=(-.01, .20), xlabel="弦向位置 x/c", ylabel="中弧线高度 (% 弦长)")
    profile.set_title("主翼 CST 翼型中弧线", loc="left")

    destination = run / f"layout_comparison_{candidate_id}"
    fig.savefig(destination.with_suffix(".png"), dpi=200, facecolor="white")
    plt.close(fig)
    height_index = int(np.argmin(upper_change))
    results = {
        "candidate": candidate_id,
        "source_meshes": [str(baseline_mesh), str(replay_mesh)],
        "geometry_hashes": [checks["geometry_hash"], candidate["geometry"]["geometry_hash"]],
        "exposed_leading_edge_m": [array.tolist() for array in leading],
        "exposed_chords_m": chords.tolist(),
        "main_outer_le_sweep_deg": sweep,
        "forebody_upper_centerline_min_dz_m": float(upper_change[height_index]),
        "forebody_upper_centerline_min_dz_x_m": float(upper[0][height_index, 0]),
        "forebody_lower_centerline_max_abs_dz_m": float(np.max(np.abs(lower_change))),
        "camber_max_change_percent_chord": float(np.max(camber[1] - camber[0])),
        "outer_width_m": [float(np.ptp(mesh[0][:, 1])) for mesh in meshes],
    }
    destination.with_suffix(".json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-mesh", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--id", type=int, default=283)
    args = parser.parse_args()
    draw(args.baseline_mesh.resolve(), args.run.resolve(), args.id)
