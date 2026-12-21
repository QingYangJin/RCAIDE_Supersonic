"""Verify the adopted CFD inputs and export the geometry views and angle sweeps."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager
from matplotlib.collections import PolyCollection
from matplotlib.lines import Line2D
import matplotlib.pyplot as plt
import numpy as np
from scipy.interpolate import PchipInterpolator


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
COLOR = {3.5: "#136487", 0.2: "#16816c"}
ACCENT = "#bd592f"
PROPERTIES = ("cl", "cd_p", "ld_p", "cm")
ORIGINAL_ANGLES = {3.5: (3., 4., 5.), .2: (3., 6.5, 10.)}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def verify_inputs():
    for name, expected in BASELINE["sha256"].items():
        actual = hashlib.sha256((CASE / name).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"Input SHA-256 mismatch: {name}")
    metadata = read_json(CASE / "geometry.json")
    if metadata["geometry"]["geometry_hash"] != BASELINE["geometry_hash"]:
        raise ValueError("Geometry signature mismatch")
    return metadata["geometry"]


def collect():
    rows = []
    reference = BASELINE["coefficient_reference"]
    for path in sorted(GRID.glob("M*/result.json")):
        result = read_json(path)
        if not result["stable"] or result["exit_code"] != 0:
            print(f"Excluded by case convergence screen: {path.parent.name}")
            continue
        if result["mesh"] != "coarse" or result["order"] != 1:
            continue
        cfg = {}
        for line in path.with_name("case.cfg").read_text().splitlines():
            key, eq, value = line.partition("=")
            if eq:
                cfg[key.strip()] = value.strip()
        mach, alpha = result["mach"], result["alpha_deg"]
        condition = BASELINE["flow_conditions"][str(mach)]
        numeric = dict(MACH_NUMBER=mach, AOA=alpha, SIDESLIP_ANGLE=reference["sideslip_deg"],
                       REF_AREA=reference["area_m2"], REF_LENGTH=reference["length_m"])
        numeric.update({f"REF_ORIGIN_MOMENT_{axis}": val for axis, val in
                        zip("XYZ", reference["moment_origin_xyz_m"])})
        if mach == 3.5:
            numeric.update(FREESTREAM_PRESSURE=condition["static_pressure_pa"],
                           FREESTREAM_TEMPERATURE=condition["temperature_k"])
            q = condition["dynamic_pressure_pa"]
        else:
            velocity = condition["speed_mps"]
            density = condition["density_kg_m3"]
            numeric.update(INC_DENSITY_INIT=density, REF_VELOCITY=velocity,
                           INC_TEMPERATURE_INIT=condition["reference_temperature_k"])
            q = .5 * density * velocity**2
            a = math.radians(alpha)
            expected = (velocity * math.cos(a), 0., velocity * math.sin(a))
            actual = [float(x) for x in cfg["INC_VELOCITY_INIT"].strip("() ").split(",")]
            if not np.allclose(expected, actual, rtol=1e-12, atol=1e-12):
                raise ValueError(f"Incoming velocity mismatch: {path}")
        if (not all(math.isclose(float(cfg[k]), v, rel_tol=1e-12, abs_tol=1e-12)
                    for k, v in numeric.items()) or
                cfg["SOLVER"] != condition["solver"] or cfg["MUSCL_FLOW"] != "NO" or
                cfg["MARKER_MONITORING"] != "( airframe )" or
                (path.parent / cfg["MESH_FILENAME"]).resolve() != GRID / "fluid.su2"):
            raise ValueError(f"Settings mismatch: {path}")
        with path.with_name("history.csv").open(newline="") as stream:
            reader = csv.reader(stream, skipinitialspace=True)
            columns = [field.strip() for field in next(reader)]
            history = [dict(zip(columns, values)) for values in reader]
        last = {key: float(value) for key, value in history[-1].items()}
        samples = {k: np.array([float(row[k]) for row in history[-30:]])
                   for k in ("CL", "CD", "CMy")}
        for key, source, span_key in zip(("cl", "cd_p", "cm"), samples,
                                          ("cl_span", "cd_span", "cm_span")):
            if (not np.isclose(result[key], samples[source].mean(), rtol=1e-11, atol=1e-12)
                    or not np.isclose(result[span_key], np.ptp(samples[source]), atol=1e-12)):
                raise ValueError(f"Coefficient history mismatch: {path} {key}")
        if not math.isclose(result["ld_p"], result["cl"] / result["cd_p"], rel_tol=1e-12):
            raise ValueError(f"Pressure lift to drag ratio mismatch: {path}")
        q_s = q * reference["area_m2"]
        rms_name = "rms[Rho]" if mach == 3.5 else "rms[P]"
        residual_drop = float(history[0][rms_name]) - last[rms_name]
        if (not math.isclose(residual_drop, result["residual_drop"], abs_tol=1e-12) or
                len(history) != result["iterations"] or residual_drop < 2 or
                max(result["cl_span"], result["cd_span"]) > 3e-4):
            raise ValueError(f"Convergence history mismatch: {path}")
        rows.append(dict(mach=mach, alpha_deg=alpha,
                         source="added_cfd" if "adopted_comparison" in BASELINE and
                         alpha not in ORIGINAL_ANGLES[mach] else "original_cfd",
                         **{key: result[key] for key in PROPERTIES},
                         q_pa=q, lift_kn=q_s * result["cl"] / 1000,
                         pressure_drag_kn=q_s * result["cd_p"] / 1000,
                         moment_y_kn_m=q_s * reference["length_m"] * result["cm"] / 1000,
                         iterations=result["iterations"], residual_log10_drop=result["residual_drop"],
                         final_log10_rms=last[rms_name],
                         cl_last30_span=result["cl_span"], cd_p_last30_span=result["cd_span"],
                         cm_last30_span=result["cm_span"],
                         cfx=float(np.mean([float(row["CFx"]) for row in history[-30:]])),
                         cfz=float(np.mean([float(row["CFz"]) for row in history[-30:]])),
                         case_dir=path.parent.relative_to(ROOT).as_posix()))
    rows.sort(key=lambda row: (row["mach"], row["alpha_deg"]))
    return rows


def comparison(rows):
    cruise = {row["alpha_deg"]: row for row in rows if row["mach"] == 3.5}
    lo, hi = cruise[4.], cruise[5.]
    basis = BASELINE["adopted_comparison"]
    q = BASELINE["flow_conditions"]["3.5"]["dynamic_pressure_pa"]
    sref = BASELINE["coefficient_reference"]["area_m2"]
    targets = [("original_4p5", .5, ""),
               *((label, (mass * basis["gravity_mps2"] / (q * sref) - lo["cl"]) /
                   (hi["cl"] - lo["cl"]), mass) for label, mass in zip(
                       ("nominal_level_lift", "heavy_level_lift"),
                       basis["level_flight_reference_masses_kg"]))]
    interpolated = []
    for label, fraction, mass in targets:
        values = {key: lo[key] + fraction * (hi[key] - lo[key])
                  for key in ("cl", "cd_p", "cm")}
        interpolated.append(dict(point=label, mach=3.5, mass_kg=mass, bracket_low_deg=4.,
                                 bracket_high_deg=5., alpha_deg=4 + fraction,
                                 **values, ld_p=values["cl"] / values["cd_p"]))
    return interpolated


def setup_plot():
    font = Path("C:/Windows/Fonts/msyh.ttc")
    if font.is_file():
        font_manager.fontManager.addfont(font)
        plt.rcParams["font.family"] = font_manager.FontProperties(fname=font).get_name()
    plt.rcParams.update({"axes.unicode_minus": False, "axes.spines.top": False,
                         "axes.spines.right": False, "text.color": "#20354a",
                         "axes.labelcolor": "#20354a", "axes.titlecolor": "#20354a",
                         "axes.edgecolor": "#a9b7c5", "xtick.color": "#425970",
                         "ytick.color": "#425970", "pdf.fonttype": 42})


def save(fig, name):
    fig.savefig(OUT / f"{name}.png", dpi=180, facecolor="white")
    fig.savefig(OUT / f"{name}.pdf", dpi=180, facecolor="white")
    plt.close(fig)


def plot_polars(rows, interpolated):
    mach_numbers = sorted({r["mach"] for r in rows}, reverse=True)
    fig, axes = plt.subplots(4, len(mach_numbers), squeeze=False,
                             figsize=(6.0 * len(mach_numbers), 12.0), layout="constrained")
    fig.suptitle("基准构型气动极线　|　侧滑角 0°，未配平", fontsize=19)
    names = ("升力系数", "压力阻力系数", "压力升阻比", "俯仰力矩系数")
    labels = (r"$C_L$", r"$C_{D,p}$", r"$L/D_p$", r"$C_{m,y}$")
    for col, mach in enumerate(mach_numbers):
        series = [row for row in rows if row["mach"] == mach]
        alpha = [row["alpha_deg"] for row in series]
        for row, (key, name, label) in enumerate(zip(PROPERTIES, names, labels)):
            ax = axes[row, col]
            ax.grid(color="#d7e1e9", linewidth=.65)
            ax.set_axisbelow(True)
            ax.plot(alpha, [r[key] for r in series], color=COLOR[mach], lw=1.55)
            for source, marker in (("original_cfd", "o"), ("added_cfd", "s")):
                points = [r for r in series if r["source"] == source]
                ax.scatter([r["alpha_deg"] for r in points], [r[key] for r in points],
                           s=38, marker=marker, color=COLOR[mach], zorder=4)
            if mach == 3.5:
                for r, marker in zip(interpolated[1:], ("D", "^")):
                    ax.scatter(r["alpha_deg"], r[key], s=60, marker=marker, facecolors="white",
                               edgecolors=ACCENT, linewidths=1.6, zorder=5)
                    if key == "cl":
                        ax.axhline(r["cl"], color=ACCENT, alpha=.35, linewidth=.75, ls="--")
                    if key == "ld_p":
                        offset = (8, 12) if marker == "D" else (-8, -17)
                        ax.annotate(f'{r["alpha_deg"]:.2f}° / {r[key]:.2f}',
                                    (r["alpha_deg"], r[key]), xytext=offset,
                                    textcoords="offset points", ha="left" if marker == "D" else "right",
                                    color=ACCENT, fontsize=8)
            ax.set(ylabel=label, xticks=alpha, xlim=(min(alpha) - .22, max(alpha) + .22))
            if row == 0:
                ax.set_title(f"Ma {mach:g}　|　{name}", fontsize=13)
            else:
                ax.set_title(name, fontsize=11)
            if row == 3:
                ax.set_xlabel("机体迎角 α（°）")
    handles = [Line2D([], [], marker=mark, color=col, ls="None",
                      mfc="white" if col == ACCENT else col, label=label)
               for mark, col, label in (
                   ("o", COLOR[3.5], "原始 CFD"),
                   ("s", COLOR[3.5], "补充 CFD"),
                   ("D", ACCENT, "名义等升力点（原插值）"),
                   ("^", ACCENT, "重载等升力点（原插值）"))]
    if not interpolated:
        handles = handles[:1]
    fig.legend(handles=handles, loc="outside lower center", ncols=len(handles), frameon=False)
    save(fig, "aero-vs-alpha")


def plot_geometry():
    from matplotlib.colors import to_rgb
    import plotly.graph_objects as go
    import pyvista as pv
    from scipy.spatial import cKDTree

    with np.load(CASE / "tagged-source-surface.npz") as source:
        points, faces, regions = (source[k] for k in ("points", "triangles", "regions"))
    cells = np.column_stack((np.full(len(faces), 3), faces)).ravel()
    mesh = pv.PolyData(points, cells).decimate(.90, volume_preservation=True)
    vertices, faces_display = np.asarray(mesh.points), mesh.faces.reshape(-1, 4)[:, 1:]
    polygons = vertices[faces_display]
    tags = regions[cKDTree(points[faces].mean(axis=1)).query(polygons.mean(axis=1))[1]]
    colors = np.full(len(polygons), "#8095a9", dtype="U7")
    colors[np.char.startswith(tags, "forebody")] = "#ab684d"
    colors[tags == "main_wing"] = "#256c87"
    colors[tags == "wing_body_fairing"] = "#a8997d"
    colors[np.char.startswith(tags, "vertical_tail")] = "#455f82"
    normals = np.cross(polygons[:, 1] - polygons[:, 0], polygons[:, 2] - polygons[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    light = np.array((-.42, -.32, .85))
    rgb = np.array([to_rgb(value) for value in colors])
    rgb *= (.68 + .31 * np.maximum(normals @ light, 0))[:, None]

    fig = plt.figure(figsize=(12, 7.4), layout="constrained")
    fig.suptitle("Ma25 后续分析基准　|　外形与主翼剖面安装角", fontsize=18)
    grid = fig.add_gridspec(3, 2, height_ratios=(1.5, .65, .65))
    direction = np.array((-.58, -.94, .78))
    direction /= np.linalg.norm(direction)
    horizontal = np.cross((0, 0, 1), direction)
    horizontal /= np.linalg.norm(horizontal)
    up = np.cross(direction, horizontal)
    views = (
        (grid[0, 0], (1, 0, 0), (0, 1, 0), (0, 0, 1), "俯视", "x（m）", "y（m）"),
        (grid[0, 1], horizontal, up, direction, "前斜视", "", ""),
        (grid[1, 0], (1, 0, 0), (0, 0, 1), (0, -1, 0), "侧视", "x（m）", "z（m）"),
        (grid[1, 1], (0, -1, 0), (0, 0, 1), (-1, 0, 0), "前视", "", "z（m）"),
    )
    for pos, right, top, outward, title, xlabel, ylabel in views:
        ax = fig.add_subplot(pos)
        xy = polygons @ np.column_stack((right, top))
        order = np.argsort(polygons.mean(axis=1) @ outward)
        ax.add_collection(PolyCollection(xy[order], facecolors=rgb[order],
                                         edgecolors="face", linewidth=.20, rasterized=True))
        ax.autoscale()
        ax.set_aspect("equal")
        ax.set(title=title, xlabel=xlabel, ylabel=ylabel)
        if title == "前斜视":
            ax.set_axis_off()
        if title == "前视":
            ax.set_xlabel("−y（m）")
    design = BASELINE["design"]
    y = np.asarray(design["section_y_m"])
    theta = np.asarray(design["section_incidence_deg"])
    span = np.linspace(y[0], y[-1], 240)
    chord_view = grid[2, :].subgridspec(1, 3, width_ratios=(1, 3, 1))
    ax = fig.add_subplot(chord_view[0, 1])
    ax.plot(span, PchipInterpolator(y, theta)(span), color=COLOR[3.5], lw=2)
    ax.scatter(y, theta, color=COLOR[3.5], s=35, zorder=4)
    ax.axhline(0, color="#a9b7c5", linewidth=1)
    ax.set(xticks=y, xticklabels=[f"{v:.2f}" for v in y], ylim=(theta.min() - .7, theta.max() + 1.2),
           xlabel="半翼展向坐标 y（m）", ylabel="安装角（°）", title="主翼展向安装角")
    for x, angle, label, offset, align in zip(
            y, theta, ("翼根", "kink", "外翼末站", "翼尖"),
            ((0, 8), (0, 8), (-4, 8), (4, 8)), ("center", "center", "right", "left")):
        angle_label = f"{angle:+g}°".replace("-", "−")
        ax.annotate(f"{label} {angle_label}", (x, angle), xytext=offset,
                    textcoords="offset points", ha=align, fontsize=9, color=COLOR[3.5])
    ax.set_xlim(y[0] - 1, y[-1] + 2.7)
    ax.grid(alpha=.18)
    save(fig, "geometry")

    model = go.Figure(go.Mesh3d(
        x=vertices[:, 0], y=vertices[:, 1], z=vertices[:, 2],
        i=faces_display[:, 0], j=faces_display[:, 1], k=faces_display[:, 2],
        facecolor=colors, hoverinfo="skip",
    ))
    model.update_layout(title="Ma25 后续分析基准外形", margin=dict(l=0, r=0, t=50, b=0),
                        scene=dict(aspectmode="data", xaxis_title="x（m）",
                                   yaxis_title="y（m）", zaxis_title="z（m）",
                                   camera=dict(eye=dict(x=-1.45, y=-1.65, z=.95),
                                               projection=dict(type="orthographic"))))
    model.write_html(OUT / "geometry-3d.html", include_plotlyjs=True,
                     config={"displaylogo": False, "scrollZoom": True})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aero-only", action="store_true")
    parser.add_argument("--manifest", type=Path, default=HERE / "baseline.json")
    args = parser.parse_args()
    global BASELINE, CASE, GRID, OUT
    BASELINE = read_json(args.manifest)
    CASE = ROOT / BASELINE["case_root"]
    GRID = CASE / "with-v-tail" / "coarse"
    OUT = ROOT / BASELINE.get("artifacts_root",
                              "Softwares/RCAIDE/outputs/current-analysis-baseline-20261130")
    verify_inputs()
    OUT.mkdir(parents=True, exist_ok=True)
    setup_plot()
    if not args.aero_only:
        plot_geometry()
    rows = collect()
    if rows:
        interpolated = comparison(rows) if "adopted_comparison" in BASELINE else []
        write_csv(args.manifest.parent / "aero-vs-alpha.csv", rows)
        if interpolated:
            write_csv(args.manifest.parent / "original-interpolation.csv", interpolated)
        plot_polars(rows, interpolated)
        print(f"{len(rows)} CFD points and {len(interpolated)} historical interpolation points")
    elif args.aero_only:
        parser.exit(1, f"No usable CFD results for {CASE}\n")
    print(OUT)


if __name__ == "__main__":
    main()

