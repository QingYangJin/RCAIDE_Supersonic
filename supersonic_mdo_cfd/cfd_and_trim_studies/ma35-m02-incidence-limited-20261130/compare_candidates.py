"""Compare the two candidates with complete coarse-grid SU2 polars."""
import json

import matplotlib.pyplot as plt
import numpy as np
import plotly.graph_objects as go
import pyvista as pv
from matplotlib.collections import PolyCollection
from matplotlib.colors import to_rgb
from plotly.subplots import make_subplots
from scipy.interpolate import PchipInterpolator
from scipy.spatial import cKDTree

from figures import collect, direct_polar
from report import render, table
from search import CUTOFF_HEAVY, CUTOFF_NOMINAL, write_csv
from study import HERE, root

DESIGNS = ((-.5, 2., .7, .3), (-.5, 2., 3., 3.))
LABELS = ("折中构型", "升力优先构型")
COLORS = ("#146c88", "#bc592f")
OUTPUT = HERE / "candidate-comparison"


def skin(design):
    folder = root(design[1:], design[0])
    with np.load(folder / "tagged-source-surface.npz") as source:
        points, faces, regions = (source[k] for k in ("points", "triangles", "regions"))
    cells = np.column_stack((np.full(len(faces), 3), faces)).ravel()
    mesh = pv.PolyData(points, cells).decimate(.93, volume_preservation=True)
    vertices = np.asarray(mesh.points)
    triangles = mesh.faces.reshape(-1, 4)[:, 1:]
    centers = vertices[triangles].mean(axis=1)
    tags = regions[cKDTree(points[faces].mean(axis=1)).query(centers)[1]]
    color = np.full(len(triangles), "#8c9ead", dtype="U7")
    color[np.isin(tags, ("main_wing", "wing_tip", "wing_trailing_edge"))] = "#26617c"
    color[np.isin(tags, ("forebody_upper", "forebody_lower"))] = "#ad6a52"
    color[np.isin(tags, ("wing_body_fairing", "fairing_trailing_edge"))] = "#aa9d85"
    return vertices, triangles, color


def project(mesh, side, above, toward):
    points, faces, color = mesh
    polygons = points[faces]
    edge1 = polygons[:, 1] - polygons[:, 0]
    edge2 = polygons[:, 2] - polygons[:, 0]
    normals = np.cross(edge1, edge2)
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    light = np.array((-.43, -.31, .85))
    shade = .65 + .33 * np.maximum(normals @ light, 0)
    rgb = np.array([to_rgb(value) for value in color]) * shade[:, None]
    order = np.argsort(polygons.mean(axis=1) @ toward)
    uv = polygons @ np.column_stack((side, above))
    return uv[order], rgb[order]


def plot_geometry(meshes, metadata):
    fig = plt.figure(figsize=(11, 8.5), layout="constrained")
    grid = fig.add_gridspec(3, 2, height_ratios=(1.05, 1, .8))
    fig.suptitle("折中构型与升力优先构型 | 同一尺度", fontsize=18)
    perspective = np.array((-.62, -.89, .70))
    perspective /= np.linalg.norm(perspective)
    side = np.cross((0, 0, 1), perspective)
    side /= np.linalg.norm(side)
    above = np.cross(perspective, side)
    views = [
        (np.array((1., 0, 0)), np.array((0, 1., 0)), np.array((0, 0, 1.)), "俯视"),
        (side, above, perspective, "前斜视"),
    ]
    for row, (right, up, toward, view) in enumerate(views):
        projected = [project(mesh, right, up, toward) for mesh in meshes]
        xy = np.concatenate([p.reshape(-1, 2) for p, _ in projected])
        low, high = xy.min(axis=0) - 2.5, xy.max(axis=0) + 2.5
        for col, (polygons, rgb) in enumerate(projected):
            ax = fig.add_subplot(grid[row, col])
            ax.add_collection(PolyCollection(polygons, facecolors=rgb, edgecolors="face", lw=.12))
            ax.set(xlim=(low[0], high[0]), ylim=(low[1], high[1]), aspect="equal")
            ax.set_axis_off()
            ax.set_title(f"{LABELS[col]} · {view}" if row == 0 else view, color=COLORS[col], fontsize=12)
            if row == 0 and col == 0:
                x, y = 2, -24
                ax.plot((x, x + 10), (y, y), color="#243549", lw=2)
                ax.text(x + 5, y + 1.1, "10 m", ha="center", fontsize=8)

    ax = fig.add_subplot(grid[2, :])
    for (f, incidence, t1, t2), label, color, meta in zip(DESIGNS, LABELS, COLORS, metadata):
        y = np.asarray(meta["geometry"]["wing"]["leading"])[:, 1]
        angles = (incidence, incidence + t1, incidence + t2, incidence + t2)
        span = np.linspace(y[0], y[-1], 200)
        ax.plot(span, PchipInterpolator(y, angles)(span), color=color, label=label)
        ax.plot(y, angles, "o", color=color)
    ax.set(xlabel="半翼展向位置 y（m）", ylabel="局部剖面安装角（°）",
           title="主翼展向安装角", ylim=(1.8, 5.35))
    ax.set_xticks(y, ["4.65\n翼根", "10.50\n内外翼交界", "24.98\n外翼末站", "26.98\n翼尖"])
    ax.grid(alpha=.25)
    ax.legend(frameon=False, loc="center right")
    fig.savefig(OUTPUT / "geometry-comparison.png", dpi=170)
    plt.close(fig)


def interactive(meshes):
    fig = make_subplots(rows=1, cols=2, specs=[[{"type":"scene"}, {"type":"scene"}]],
                        subplot_titles=LABELS, horizontal_spacing=.025)
    for col, (points, faces, color) in enumerate(meshes, start=1):
        fig.add_trace(go.Mesh3d(
            x=points[:,0], y=points[:,1], z=points[:,2],
            i=faces[:,0], j=faces[:,1], k=faces[:,2],
            facecolor=color, hoverinfo="skip",
        ), row=1, col=col)
    fig.update_scenes(
        xaxis=dict(title="x（m）", range=[-2, 92]),
        yaxis=dict(title="y（m）", range=[-28, 28]),
        zaxis=dict(title="z（m）", range=[-6, 8]),
        aspectmode="data",
        camera=dict(eye=dict(x=-1.35, y=-1.65, z=.95),
                    projection=dict(type="orthographic")),
    )
    fig.update_layout(height=525, paper_bgcolor="#fcfdff", margin=dict(l=8,r=8,b=8,t=46))
    sync = """
    const view = document.getElementById('{plot_id}');
    let syncing = false;
    view.on('plotly_relayout', evt => {
        if (syncing) return;
        const scene = evt['scene.camera'] ? 'scene' : evt['scene2.camera'] ? 'scene2' : null;
        if (!scene) return;
        const peer = scene === 'scene' ? 'scene2' : 'scene';
        syncing = true;
        Plotly.relayout(view, {[peer + '.camera']: evt[scene + '.camera']})
          .finally(() => { syncing = false; });
    });
    """
    fig.write_html(OUTPUT / "geometry-3d-comparison.html", include_plotlyjs=True, post_script=sync)


def plot_polars(rows):
    panels = [
        (3.5, "ld_p", "巡航压力升阻比", r"$L/D_p$"),
        (3.5, "cl", "巡航升力系数", r"$C_L$"),
        (3.5, "cd_p", "巡航压力阻力系数", r"$C_{D,p}$"),
        (.2, "cl", "低速升力系数", r"$C_L$"),
    ]
    fig, axes = plt.subplots(2, 2, figsize=(11, 7.3), layout="constrained")
    fig.suptitle("整机 CFD 气动曲线 | Ma 3.5 巡航与 Ma 0.2 低速", fontsize=17)
    for ax, (mach, key, title, ylabel) in zip(axes.flat, panels):
        for label, color in zip(LABELS, COLORS):
            series = [r for r in rows if r["candidate"] == label and r["mach"] == mach]
            ax.plot([r["alpha_deg"] for r in series], [r[key] for r in series],
                    "o-", color=color, label=label, ms=5, lw=2)
        if mach == 3.5:
            ax.set_xticks([3, 4, 4.5, 5])
        else:
            ax.set_xticks([3, 6.5, 10])
        if mach == 3.5 and key == "cl":
            for ref, label, pattern in ((CUTOFF_NOMINAL, "名义平飞参考", "--"),
                                         (CUTOFF_HEAVY, "重载平飞参考", ":")):
                ax.axhline(ref, color="#687686", ls=pattern, lw=1.1, label=label)
        ax.set(xlabel="机体迎角 α（°）", ylabel=ylabel, title=title)
        ax.grid(alpha=.22)
        ax.legend(frameon=False, fontsize=9)
    fig.savefig(OUTPUT / "polars-comparison.png", dpi=170)
    plt.close(fig)


def main():
    OUTPUT.mkdir(exist_ok=True)
    rows = []
    for label, design in zip(LABELS, DESIGNS):
        for (x, mach, alpha), entry in sorted(collect("coarse").items()):
            if x == design:
                rows.append(dict(candidate=label, mach=mach, alpha_deg=alpha,
                                 **{key: float(entry[key]) for key in ("cl", "cd_p", "ld_p", "cm")}))
    write_csv(OUTPUT / "cfd-points.csv", rows)
    metadata = [json.loads((root(x[1:], x[0]) / "geometry.json").read_text()) for x in DESIGNS]
    meshes = [skin(x) for x in DESIGNS]
    plot_geometry(meshes, metadata)
    interactive(meshes)
    plot_polars(rows)
    direct_polar()
    render()
    report = HERE / "optimization-report.html"
    report_text = report.read_text(encoding="utf-8")
    original = '<img src="geometry.png" alt="折中构型三维视图">'
    comparison = """<img src="candidate-comparison/geometry-comparison.png" alt="同尺度外形及翼段安装角比较">
    <p><a href="candidate-comparison/geometry-3d-comparison.html">双构型交互三维</a> ·
    <a href="candidate-comparison/cfd-points.csv">双构型 CFD 数据</a></p>
    <img src="candidate-comparison/polars-comparison.png" alt="双构型收敛工况气动曲线">"""
    report.write_text(report_text.replace(original, comparison, 1), encoding="utf-8")


if __name__ == "__main__":
    main()

