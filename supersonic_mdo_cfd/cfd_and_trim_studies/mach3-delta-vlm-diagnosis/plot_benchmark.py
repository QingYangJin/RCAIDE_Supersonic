"""Draw the RCAIDE lattice and the Mach 3 benchmark receipts."""

import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
from matplotlib import font_manager
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib.lines import Line2D
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
import numpy as np

from benchmark import GRIDS, TARGET_CL, Vortex_Lattice_Method, vehicle_for
from RCAIDE.Library.Methods.Aerodynamics.Vortex_Lattice_Method.generate_vortex_distribution import (
    generate_aircraft_vortex_distribution,
)


HERE = Path(__file__).resolve().parent
INK = "#17293f"
FLAT = "#1a647e"
FOLD = "#ad4b21"
HINGE = "#843919"
FAMILIES = {0: ("平翼", FLAT), -60: ("翼尖下折 60°", FOLD)}


def setup_style():
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    font_manager.fontManager.addfont(str(font_path))
    family = font_manager.FontProperties(fname=str(font_path)).get_name()
    plt.rcParams.update({
        "font.family": family, "axes.unicode_minus": False, "text.color": INK,
        "axes.labelcolor": INK, "axes.titlecolor": INK, "axes.edgecolor": "#a9bac7",
        "xtick.color": INK, "ytick.color": INK, "font.size": 11,
        "axes.titlesize": 13, "figure.facecolor": "white", "grid.color": "#daE3eb",
        "axes.axisbelow": True,
    })


def lattice(fold):
    vehicle = vehicle_for(fold, 1.0)
    settings = Vortex_Lattice_Method().settings
    settings.number_of_spanwise_vortices, settings.number_of_chordwise_vortices = GRIDS[0]
    settings.floating_point_precision = np.float64
    vd = generate_aircraft_vortex_distribution(vehicle, settings)
    corners = [np.column_stack([vd[axis + corner] for axis in "XYZ"])
               for corner in ("A1", "B1", "B2", "A2")]
    panels = np.stack(corners, axis=1)
    assert panels.shape == (324, 4, 3)
    assert np.isclose(panels[:, :, 1].min(), -vehicle.wings.main_wing.spans.projected / 2)
    assert np.isclose(panels[:, :, 1].max(), vehicle.wings.main_wing.spans.projected / 2)
    assert np.isclose(panels[:, :, 2].min(), 1.5 * np.sin(np.radians(fold)))
    return panels


def geometry_figure():
    fig = plt.figure(figsize=(13.4, 8.65), layout="constrained")
    fig.suptitle("孤立三角翼的几何与面元", fontsize=22, weight="bold")
    grid = fig.add_gridspec(2, 3, width_ratios=(1.25, 1.08, 1.0))
    for row, (fold, (label, color)) in enumerate(FAMILIES.items()):
        panels = lattice(fold)
        face = [("#eab995" if fold and abs(p[:, 1].mean()) > 3.5 else "#d6e8ee")
                for p in panels]
        ax = fig.add_subplot(grid[row, 0], projection="3d", proj_type="ortho")
        ax.add_collection3d(Poly3DCollection(panels, facecolors=face, edgecolor=color, linewidth=0.28))
        ax.set(xlim=(0, 11), ylim=(-5, 5), zlim=(-1.5, 0.25))
        ax.set_box_aspect((11, 10, 1.75))
        ax.view_init(elev=32, azim=-57)
        ax.set_axis_off()
        ax.set_title(f"{label} / 三维视图", pad=0, weight="bold")
        for sign in (-1, 1):
            ax.plot([7.42, 11], [sign * 3.5] * 2, [0.006] * 2, color=HINGE, lw=1.7, zorder=5)

        ax = fig.add_subplot(grid[row, 1])
        ax.add_collection(PolyCollection(panels[:, :, [1, 0]], facecolors=face,
                                         edgecolors=color, linewidths=0.32))
        for sign in (-1, 1):
            ax.plot([sign * 3.5] * 2, [7.42, 11], color=HINGE, lw=1.7, zorder=5)
        ax.set(xlim=(-5.45, 5.45), ylim=(11.45, -0.45), xlabel="展向 y (m)", ylabel="流向 x (m)",
               xticks=(-5, -2.5, 0, 2.5, 5), yticks=(0, 2, 4, 6, 8, 10))
        ax.set_aspect("equal")
        ax.grid()
        ax.set_title("俯视 / 铰链位于 |y| = 3.50 m", weight="bold")

        ax = fig.add_subplot(grid[row, 2])
        half_span = 3.5 + 1.5 * np.cos(np.radians(fold))
        tip_z = 1.5 * np.sin(np.radians(fold))
        ax.plot([-3.5, 3.5], [0, 0], color=FLAT, lw=3)
        for sign in (-1, 1):
            ax.plot([sign * 3.5, sign * half_span], [0, tip_z], color=color, lw=3)
        ax.scatter([-3.5, 3.5], [0, 0], color=HINGE, s=24, zorder=3)
        ax.text(0.5, 0.79, f"投影翼展 {2 * half_span:.2f} m", ha="center", transform=ax.transAxes)
        ax.text(0.5, 0.10, f"翼尖 z = {tip_z:.2f} m", ha="center", transform=ax.transAxes)
        ax.set(xlim=(-5.45, 5.45), ylim=(-1.85, 0.80), xlabel="展向 y (m)", ylabel="垂向 z (m)",
               xticks=(-5, -2.5, 0, 2.5, 5), yticks=(-1.5, -1, -0.5, 0, 0.5))
        ax.set_aspect("equal")
        ax.grid()
        ax.set_title("沿流向观察", weight="bold")
    return fig


def load_receipts():
    with (HERE / "mach3_delta.csv").open(encoding="utf-8", newline="") as source:
        rows = [{key: (value if key == "case" else float(value)) for key, value in row.items()}
                for row in csv.DictReader(source)]
    assert len(rows) == 28
    return rows


def results_figure(rows):
    fig, axes = plt.subplots(2, 2, figsize=(13.4, 9.1), layout="constrained")
    fig.suptitle("Mach 3 气动力结果", fontsize=22, weight="bold")
    ax = axes[0, 0]
    ax.axvline(TARGET_CL, color="#abb7c0", lw=1, ls=":")
    for fold, (label, color) in FAMILIES.items():
        fine = sorted([r for r in rows if r["fold_deg"] == fold and r["nspan"] == 60],
                      key=lambda r: r["cl"])
        ax.plot([r["cl"] for r in fine], [1e4 * r["cd_total"] for r in fine], "o--",
                color=color, lw=1.3, ms=5, label=label)
        target = next(r for r in fine if r["case"] == "matched_cl")
        ax.scatter([target["cl"]], [1e4 * target["cd_total"]], color=color, marker="D", s=50, zorder=3)
    ax.set(xlabel="$C_L$", ylabel=r"总 $C_D$ ($\times 10^{-4}$)", title="60 × 30 网格的极线采样")
    ax.legend(loc="upper left", frameon=False)
    ax.text(0.035, 0.70, "菱形为同升力点\n虚线连接计算点", transform=ax.transAxes,
            fontsize=10, color="#425366")

    ax = axes[0, 1]
    components = (("cd_parasite", "寄生阻力", "#83b6aa"), ("cd_induced", "诱导阻力（含黏性修正）", "#347fa1"),
                  ("cd_wave_lift", "升致波阻", "#e3a45f"), ("cd_misc", "杂项", "#8d99aa"))
    for index, (fold, (label, _)) in enumerate(FAMILIES.items()):
        target = next(r for r in rows if r["fold_deg"] == fold and r["case"] == "matched_cl" and r["nspan"] == 60)
        bottom = 0
        for key, name, color in components:
            value = 1e4 * target[key]
            ax.bar(index, value, bottom=bottom, color=color, width=0.46, label=name if index == 0 else None)
            if value > 5:
                ax.text(index, bottom + value / 2, f"{value:.1f}", ha="center", va="center",
                        color="white" if key == "cd_induced" else INK, weight="bold")
            bottom += value
        ax.text(index, bottom + 2.0, f"L/D = {target['ld_total']:.2f}", ha="center", weight="bold")
    ax.set(ylabel=r"$C_D$ 分项 ($\times 10^{-4}$)", title="相同 $C_L = 0.092$ 的阻力分解",
           ylim=(0, 120), xticks=(0, 1), xticklabels=[v[0] for v in FAMILIES.values()])
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 0.89), frameon=False,
              ncols=2, fontsize=9, borderaxespad=0.0)

    ax = axes[1, 0]
    for fold, (label, color) in FAMILIES.items():
        matched = sorted([r for r in rows if r["fold_deg"] == fold and r["case"] == "matched_cl"],
                         key=lambda r: r["nspan"])
        ax.plot(range(4), [r["ld_total"] for r in matched], "o-", color=color, label=label)
    ax.set(ylabel="总升阻比 $L/D$", title="同升力下的网格收敛",
           xticks=range(4), xticklabels=[f"{i} × {j}" for i, j in GRIDS], ylim=(9.5, 10.55))
    ax.legend(loc="center left", frameon=False)
    ax.set_xlabel("每侧展向 × 弦向面元数")

    ax = axes[1, 1]
    keys = ("cl", "cd_parasite", "cd_trefftz", "cd_wave_lift")
    labels = ["升力", "寄生阻力", "无黏诱导阻力", "升致波阻"]
    indices = np.arange(len(keys))
    base = next(r for r in rows if r["fold_deg"] == -60 and r["nspan"] == 30
                and r["alpha_deg"] == 3 and r["case"] == "angle")
    doubled = next(r for r in rows if r["fold_deg"] == -60 and r["case"] == "double_ref")
    ratios = [doubled[k] / base[k] for k in keys]
    ax.bar(indices, ratios, color=[FLAT, FLAT, FOLD, FOLD], width=0.52)
    ax.axhline(0.5, ls="--", lw=1.65, color="#344558")
    for i, value in enumerate(ratios):
        ax.text(i, value + 0.035, f"{value:.2f}", ha="center", weight="bold")
    ax.legend(handles=[Line2D([0], [0], ls="--", color="#344558", label="系数应变为原来的 0.50")],
              loc="upper left", frameon=False, fontsize=9)
    ax.set(ylabel="参考面积加倍后 / 加倍前", title="固定几何、固定迎角的参考面积试验",
           ylim=(0, 1.18), xticks=indices, xticklabels=labels)
    for ax in axes.flat:
        ax.grid(axis="y")
        ax.spines[["top", "right"]].set_visible(False)
    return fig


if __name__ == "__main__":
    setup_style()
    for filename, figure in (("geometry", geometry_figure()), ("results", results_figure(load_receipts()))):
        figure.savefig(HERE / f"{filename}.png", dpi=180)
        plt.close(figure)
