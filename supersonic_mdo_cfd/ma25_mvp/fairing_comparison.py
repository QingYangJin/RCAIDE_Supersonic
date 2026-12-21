"""Compare two exported airframes with identical views and lighting."""

import argparse
import json
from pathlib import Path

import numpy as np


def _surface(ax, triangles, bounds, title):
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    sides = triangles[:, 1:] - triangles[:, :1]
    normals = np.cross(sides[:, 0], sides[:, 1])
    normals /= np.linalg.norm(normals, axis=1, keepdims=True)
    light = np.array([-.45, -.3, .84])
    shade = .31 + .62 * np.clip(normals @ light, 0, 1)
    colors = shade[:, None] * np.array([.91, .96, 1.])
    ax.add_collection3d(Poly3DCollection(triangles, facecolors=colors, edgecolors="none",
                                         antialiased=False))
    lo, hi = bounds
    ax.set(xlim=(lo[0], hi[0]), ylim=(lo[1], hi[1]), zlim=(lo[2], hi[2]), title=title)
    ax.set_box_aspect(hi - lo, zoom=1.18)
    ax.set_proj_type("ortho")
    ax.view_init(elev=37, azim=-128)
    ax.set_axis_off()


def _outline_edges(vertices, faces):
    """Find edges shared by the upper and lower skins of the wing and fairing."""
    xy = vertices[faces, :2]
    a, b = (xy[:, 1:] - xy[:, :1]).transpose(1, 0, 2)
    side = np.sign(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
    edges = faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2)
    unique, inverse, count = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True,
                                       return_counts=True)
    opposite = np.bincount(inverse, weights=np.repeat(side, 3)) == 0
    return vertices[unique[(count == 2) & opposite]]


def _edge_profile(edges, stations, edge):
    """Intersect projected outline edges at fixed lateral stations."""
    starts, ends = edges.transpose(1, 0, 2)
    limits = np.minimum(starts[:, 1], ends[:, 1]), np.maximum(starts[:, 1], ends[:, 1])
    profile = np.full(len(stations), np.nan)
    for i, y in enumerate(stations):
        select = (limits[0] <= y) & (limits[1] > y)
        a, b = starts[select], ends[select]
        if len(a):
            x = a[:, 0] + (y - a[:, 1]) / (b[:, 1] - a[:, 1]) * (b[:, 0] - a[:, 0])
            profile[i] = edge(x)
    return profile


def _render_leading_join(plt, before_path, after_path, output, guide):
    fig, (plan, detail) = plt.subplots(2, 1, figsize=(9, 8), layout="constrained")
    for path, label, linestyle, color in (
        (before_path, "Previous exterior", "--", "#4b5057"),
        (after_path, "Revised exterior", "-", "#0072b2"),
    ):
        with np.load(path) as mesh:
            outline = _outline_edges(mesh["vertices"], mesh["faces"])
        x = np.linspace(outline[..., 0].min(), outline[..., 0].max(), 2500, endpoint=False)
        edge = _edge_profile(outline[..., [1, 0, 2]], x, np.max)
        for side in (edge, -edge):
            plan.plot(x, side, linestyle, color=color, lw=1.7)
        detail.plot(x, edge, linestyle, color=color, lw=1.8, label=label)

    for side in (-1, 1):
        plan.plot(guide[:, 0], side * guide[:, 1], color="#d55e00", lw=2.6)
    detail.plot(guide[:, 0], guide[:, 1], color="#d55e00", lw=2.4,
                label="Tangent-matched fairing")
    for point, label, offset in ((guide[0], "Forebody tail", (-12, 22)),
                                 (guide[-1], "Main wing root", (15, -27))):
        detail.scatter(*point[:2], s=30, zorder=4, facecolors="white", edgecolors="#222222")
        detail.annotate(label, point[:2], xytext=offset, textcoords="offset points",
                        ha="right" if offset[0] < 0 else "left",
                        arrowprops={"arrowstyle": "-", "color": "#4b5057"}, fontsize=9)
    for ax in (plan, detail):
        ax.set(xlabel="X aft (m)", ylabel="Y right (m)")
        ax.set_aspect("equal", adjustable="box")
        ax.grid(alpha=.18)
    plan.set_title("Ma35 v4 planform")
    detail.set(xlim=(19, 39), ylim=(2.5, 8.7), title="Right leading-edge junction")
    detail.legend(loc="upper left", frameon=False, fontsize=9)
    fig.savefig(output, dpi=190, facecolor="white")
    plt.close(fig)


def render(before_path, after_path, output):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    checks = json.loads(after_path.with_name("geometry_checks.json").read_text())
    if "leading_edge_guide_m" in checks:
        _render_leading_join(plt, before_path, after_path, output,
                             np.asarray(checks["leading_edge_guide_m"]))
        return
    data = []
    for path in (before_path, after_path):
        with np.load(path) as mesh:
            vertices = mesh["vertices"]
            faces = mesh["faces"]
            mask = np.isin(mesh["regions"], ("main_wing", "wing_body_fairing"))
            data.append((vertices, vertices[faces], _outline_edges(vertices, faces[mask])))
    vertices = np.vstack([entry[0] for entry in data])
    bounds = vertices.min(axis=0), vertices.max(axis=0)
    root_y = checks["wing_root_le_m"][1]
    fig = plt.figure(figsize=(11, 6.8), layout="constrained")
    grid = fig.add_gridspec(2, 2, height_ratios=(1.35, 1))
    for i, title in enumerate(("Before", "Revised")):
        _surface(fig.add_subplot(grid[0, i], projection="3d"), data[i][1], bounds, title)

    for i, (title, edge, xlim, ylim) in enumerate((
        ("Leading edge", np.min, (28, 39), (3.5, 7.3)),
        ("Trailing edge", np.max, (80.5, 86.5), (1, 7.3)),
    )):
        ax = fig.add_subplot(grid[1, i])
        y = np.linspace(*ylim, 600)
        for entry, label, style, color in zip(data, ("Before", "Revised"),
                                               ("--", "-"), ("#30343b", "#0072b2")):
            profile = _edge_profile(entry[2], y, edge)
            profile[(profile < xlim[0] - .3) | (profile > xlim[1] + .3)] = np.nan
            ax.plot(profile, y, style, color=color, lw=1.8, label=label)
        ax.axhline(root_y, color="#999999", lw=.8, ls=":")
        ax.set(xlim=xlim, ylim=ylim, xlabel="X aft (m)", ylabel="Y right (m)",
               title=f"{title} | right wing root")
        ax.set_aspect("equal", adjustable="box")
        ax.grid(alpha=.18)
        ax.legend(loc="best", frameon=False, fontsize=9)
    fig.savefig(output, dpi=190, facecolor="white")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(args.before, args.after, args.output)


if __name__ == "__main__":
    main()
