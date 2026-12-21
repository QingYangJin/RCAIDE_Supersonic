"""Plot the sectional design and paired aerodynamic results for the selected candidate."""
import argparse
import csv

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np

from optimize_camber import ROOT, REFERENCE, ALL_CANDIDATES

font = "C:/Windows/Fonts/msyh.ttc"
font_manager.fontManager.addfont(font)
plt.rcParams.update({"font.family": font_manager.FontProperties(fname=font).get_name(),
                     "axes.unicode_minus": False, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.titlelocation": "left",
                     "axes.titleweight": "bold", "savefig.dpi": 180})
BLUE, ORANGE = "#26628d", "#ba4b2b"
LABELS = {"flatten": "减弱反弯", "front-plus": "前段上移", "front-minus": "前段下移",
          "aft-plus": "后段上移", "aft-minus": "后段下移", "forward": "前移弯度",
          "rearward": "后移弯度", "full-plus": "前后上移"}
LD = "lift_to_estimated_drag_diagnostic"
CD = "pressure_plus_friction_diagnostic"


def save(fig, name):
    for extension in ("png", "svg"):
        fig.savefig(ROOT / f"{name}.{extension}", facecolor="white")
    plt.close(fig)


def baseline_section():
    folder = REFERENCE / "modified" / "airfoils"
    path, = folder.glob("*.dat")
    raw = np.loadtxt(path, skiprows=1)
    split = np.argmin(raw[:, 0])
    upper = raw[:split + 1][::-1]
    lower = raw[split:]
    np.testing.assert_allclose(upper[:, 0], lower[:, 0], atol=1e-12)
    x = upper[:, 0]
    shift = x * np.tan(np.deg2rad(1.))
    zu, zl = upper[:, 1] + shift, lower[:, 1] + shift
    return x, zu, zl, (zu + zl) / 2


def section_figure(candidate):
    file = ROOT / candidate / "modified" / "section.csv"
    selected = np.loadtxt(file, delimiter=",", skiprows=1).T[:4]
    fig, (ax, mid) = plt.subplots(2, 1, figsize=(9, 6.5), layout="constrained", sharex=True)
    for label, color, line, (x, upper, lower, camber) in (
        ("现有翼型", BLUE, "--", baseline_section()),
        ("优化候选", ORANGE, "-", selected),
    ):
        ax.plot(100*x, 100*upper, line, color=color, label=label, linewidth=1.7)
        ax.plot(100*x, 100*lower, line, color=color, linewidth=1.7)
        mid.plot(100*x, 100*camber, line, color=color, linewidth=1.8)
    for axis in (ax, mid):
        axis.grid(alpha=.23)
        axis.axhline(0, linewidth=.7, color="#787878")
        axis.set(ylabel="高度 z/c (%)", xlim=(0, 100))
    ax.set_title("翼型截面")
    mid.set(title="中弧线", xlabel="弦向位置 x/c (%)")
    ax.legend(frameon=False)
    fig.suptitle("Ma25 CST 翼型对比 | 对齐弦线", fontsize=15, weight="bold")
    save(fig, "section-comparison")


def screen_figure(rows, selected):
    fig, ax = plt.subplots(figsize=(9.3, 5.5), layout="constrained")
    points = [r for r in rows if float(r["alpha_deg"]) == 3 and
              (r["level"] == "half-param-fine-matched" and r["candidate"] != "remeshed-reference" or
               (r["level"] == "half-param-fine" and r["candidate"] == "reference"))]
    ax.axhline(0, color="#909090", lw=.8)
    ax.axvline(0, color="#909090", lw=.8)
    for number, r in enumerate(points):
        name = r["candidate"]
        x, y = 1000*float(r["delta_Cl"]), float(r["delta_LD"])
        color = ORANGE if name == selected else BLUE
        marker = "x" if name == "reference" else "o"
        ax.scatter(x, y, s=33, color=color, marker=marker, zorder=3)
        ax.annotate(LABELS.get(name, "现有翼型"), (x, y), textcoords="offset points",
                    xytext=(5, (-1)**number * 7), color=color, fontsize=9)
    ax.set(xlabel=r"$\Delta C_L$ ($10^{-3}$)", ylabel=r"$\Delta(L/D)$")
    ax.margins(x=.22, y=.17)
    ax.grid(alpha=.2)
    fig.suptitle("CST 弯度筛选 | 迎角 3° | 共用加密网格", fontsize=15, weight="bold")
    save(fig, "candidate-screening")


def fine_figure(rows, selected):
    fig, axes = plt.subplots(2, 2, figsize=(10.5, 7.3), layout="constrained")
    series = (
        ("reference", "half-param-fine", BLUE, "现有翼型 · 网格 A", "o-"),
        (selected, "half-param-fine-matched", ORANGE, "候选翼型 · 网格 A", "o-"),
        ("remeshed-reference", "half-param-fine-matched", BLUE, "现有翼型 · 网格 B", "s--"),
        (selected, "half-param-fine-remeshed", ORANGE, "候选翼型 · 网格 B", "s--"),
    )
    for name, grid, color, label, style in series:
        points = sorted((r for r in rows if r["level"] == grid and r["candidate"] == name),
                        key=lambda r: float(r["alpha_deg"]))
        if not points:
            continue
        x = [float(r["alpha_deg"]) for r in points]
        for ax, quantity in zip(axes.flat, ("Cl", CD, LD, "lift_kN")):
            y = [float(r[quantity])/(1000 if quantity == "lift_kN" else 1) for r in points]
            ax.plot(x, y, style, color=color, lw=1.6, label=label)
    weight_mn = float(rows[0]["lift_required_kN"])/1000
    axes[1, 1].axhline(weight_mn, linewidth=1, color="#393939", linestyle="--")
    axes[1, 1].text(2, weight_mn+.08, f"平飞需求 {weight_mn:.3f} MN")
    axes[1, 1].set_ylim(0, 4.05)
    for ax, label in zip(axes.flat, ("升力系数 $C_L$", "含经验摩阻的 $C_D$",
                                    "估算升阻比 $L/D$", "升力 (MN)")):
        ax.set(xlabel="机身迎角 (°)", ylabel=label, xticks=(2, 3, 4), xlim=(1.88, 4.12))
        ax.grid(alpha=.23)
    axes[0, 0].legend(frameon=False)
    fig.suptitle("乘波体翼身联合复算 | Ma 3.5 · 26 km | 加密网格", fontsize=15, weight="bold")
    save(fig, "cruise-polar")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", choices=tuple(ALL_CANDIDATES))
    args = parser.parse_args()
    with (ROOT / "polar.csv").open(encoding="utf-8-sig") as file:
        rows = list(csv.DictReader(file))
    section_figure(args.candidate)
    screen_figure(rows, args.candidate)
    fine_figure(rows, args.candidate)

