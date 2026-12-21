"""Draw the geometry comparison and the measured aerodynamic coefficients."""
import csv
import json

import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.collections import PolyCollection
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import FixedLocator
import numpy as np

from joint import OUTPUT, Q, WEIGHT
from postprocess import skin_friction

font = "C:/Windows/Fonts/msyh.ttc"
font_manager.fontManager.addfont(font)
plt.rcParams.update({"font.family": font_manager.FontProperties(fname=font).get_name(),
                     "axes.unicode_minus": False, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.titlelocation": "left",
                     "axes.titleweight": "bold", "font.size": 11,
                     "savefig.dpi": 200, "svg.fonttype": "path"})
colors = {"baseline": "#245c8f", "modified": "#af4c27"}
names = {"baseline": "基准 1.5%", "modified": "改型 1.5%"}
regions = {"forebody_lower": "#1d7e83", "forebody_upper": "#1d7e83",
           "forebody_transition": "#5ba4ac", "fuselage": "#b6c3cf",
           "main_wing": "#e4a65e", "wing_body_fairing": "#8a89a9"}


def save(figure, stem):
    figure.savefig(OUTPUT / f"{stem}.png", facecolor="white")
    figure.savefig(OUTPUT / f"{stem}.svg", facecolor="white")
    plt.close(figure)


def geometry():
    fig = plt.figure(figsize=(13, 7), layout="constrained")
    gs = fig.add_gridspec(2, 2, width_ratios=[1.16, 1])
    ax = fig.add_subplot(gs[:, 0])
    original = np.load(OUTPUT / "modified" / "airframe.npz")
    xyz = original["vertices"][original["faces"]]
    order = np.argsort(xyz[:, :, 2].mean(axis=1))
    collection = PolyCollection(xyz[order][:, :, :2], facecolors=[regions[r] for r in original["regions"][order]],
                                edgecolors="face", linewidths=.1, rasterized=True)
    ax.add_collection(collection)
    ax.autoscale_view()
    ax.set(aspect="equal", xlabel="机身轴向站位 (m)", ylabel="展向站位 (m)",
           title="主蒙皮俯视图")
    ax.axhline(0, color="white", linewidth=.7, alpha=.65)
    ax.legend(handles=[Patch(color=regions[r], label=l) for r, l in
                       [("forebody_upper","乘波体前体"),("forebody_transition","前体过渡"),
                        ("fuselage","机身"),("wing_body_fairing","翼身融合面"),("main_wing","外露主翼")]],
              loc="lower center", bbox_to_anchor=(.52, -.34), ncols=3, frameon=False)
    foil = fig.add_subplot(gs[0, 1])
    nose = fig.add_subplot(gs[1, 1])
    for variant in ("baseline", "modified"):
        data = np.loadtxt(next((OUTPUT / variant / "airfoils").glob("*.dat")), skiprows=1)
        foil.plot(data[:, 0] * 100, data[:, 1] * 100, c=colors[variant], lw=2, label=names[variant])
        ordinate = data[:, 1].copy()
        if variant == "modified":
            ordinate += data[:, 0] * np.tan(np.deg2rad(1.))
        nose.plot(data[:, 0] * 100, ordinate * 100, c=colors[variant], lw=2)
    foil.set(xlabel="弦向位置 x/c (%)", ylabel="截面高度 z/c (%)", title="截面对照（含安装角变化）")
    foil.legend(frameon=False)
    nose.set(xlim=(0, 6), ylim=(-.55, .56), xlabel="弦向位置 x/c (%)", ylabel="截面高度 z/c (%)",
             title="前缘局部（对齐截面弦线）")
    for plot in (foil, nose):
        plot.grid(alpha=.23)
    fig.suptitle("Ma25 乘波体翼身联合构型和翼型修改", fontsize=17, fontweight="bold")
    save(fig, "geometry-comparison")


def polar():
    with (OUTPUT / "polar-and-lift-balance.csv").open(encoding="utf-8-sig") as stream:
        cases = list(csv.DictReader(stream))
    sets = [("medium", "1", "整模中网格一阶", "--", "x"),
            ("fine", "1", "整模细网格一阶", ":", "^"),
            ("fine", "2", "整模细网格二阶", "-", "d"),
            ("half-param", "1", "半模一阶", "-.", "s"),
            ("half-param", "2", "半模二阶", "-", "o"),
            ("half", "1", "半模原壁面一阶", "-", "v"),
            ("half-param-fine", "1", "半模加密一阶", "-", "P"),
            ("half-param-fine", "2", "半模加密二阶", "-", "*")]
    fig, axs = plt.subplots(2, 2, figsize=(13.2, 9.2))
    fig.subplots_adjust(left=.095, right=.97, bottom=.17, top=.90, hspace=.33, wspace=.30)
    ax_lift, ax_drag, ax_ratio, ax_balance = axs.flat
    for level, order, _, style, marker in sets:
        for variant in ("baseline", "modified"):
            rows = sorted((r for r in cases if (r["variant"],r["level"],r["order"],r["flux"]) == (variant,level,order,"ROE")),
                          key=lambda r: float(r["alpha_deg"]))
            if not rows:
                continue
            angles = [float(r["alpha_deg"]) for r in rows]
            styles = dict(color=colors[variant], linestyle=style, linewidth=1.2,
                          marker=marker, markersize=5, alpha=.75)
            ax_lift.plot(angles, [float(r["Cl"]) for r in rows], **styles)
            ax_drag.plot(angles, [float(r["Cd_pressure"]) for r in rows], **styles)
            ax_balance.plot(angles, [float(r["lift_kN"])/1000 for r in rows], **styles)
            ratio = [float(r["pressure_only_ratio_diagnostic"]) if
                     float(r["Cd_pressure"]) >= .0005 else np.nan for r in rows]
            ax_ratio.plot(angles, ratio, **styles)
    ax_lift.set(title="升力系数", ylabel="$C_L$")
    ax_drag.set(title="压力阻力系数", ylabel="$C_{D,p}$")
    ax_drag.axhline(0, color="#707070", lw=.8)
    ax_ratio.set(title="仅计压阻的升阻比（诊断值）", ylabel="$C_L / C_{D,p}$")
    ax_balance.set(title="气动升力与平飞需求", ylabel="升力 (MN)", ylim=(0, 4.05))
    ax_balance.axhline(WEIGHT/1e6, color="#363636", lw=1.3)
    ax_balance.text(2.02, WEIGHT/1e6+.1, f"平飞需求 {WEIGHT/1e6:.3f} MN", fontsize=10)
    for ax in axs.flat:
        ax.set(xlabel="机身迎角 (°)", xlim=(1.90, 4.10))
        ax.xaxis.set_major_locator(FixedLocator([2, 3, 4]))
        ax.grid(alpha=.24)
    handles = [Line2D([], [], color=colors[v], lw=2, label=names[v]) for v in colors]
    handles += [Line2D([], [], color="gray", linestyle=s, marker=m, label=label) for level,o,label,s,m in sets
                if any((r["level"],r["order"]) == (level,o) for r in cases)]
    fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(.5,.075), ncols=4, frameon=False)
    fig.text(.095,.032, "压阻比值图省略 CD,p < 0.0005 的分母过小点。算例均为未配平 Euler 计算。", fontsize=10)
    fig.suptitle("Ma25 乘波体翼身联合气动对照 | Ma 3.5 · 26 km", fontsize=16, fontweight="bold")
    save(fig, "joint-aero-and-lift")


if __name__ == "__main__":
    geometry()
    polar()


