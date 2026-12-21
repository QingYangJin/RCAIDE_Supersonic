"""Plot the saved fine-grid Ma 3.5 thickness comparison."""
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np

from recompute import OUTPUT, airfoil_with_thickness, design_at, inputs


def main():
    data = json.loads((OUTPUT / "fine" / "results.json").read_text(encoding="utf8"))
    cases = data["results"]
    receipt, *_ = inputs()
    baseline = design_at(receipt["point"]).airfoil
    thin = airfoil_with_thickness(baseline, .02)

    fonts = {font.name for font in font_manager.fontManager.ttflist}
    font = next(name for name in ("Microsoft YaHei", "SimHei", "DengXian") if name in fonts)
    plt.rcParams.update({"font.family": [font, "DejaVu Sans"], "axes.unicode_minus": False,
                         "axes.spines.top": False, "axes.spines.right": False})
    fig, axes = plt.subplots(2, 2, figsize=(11, 7.5), layout="constrained")
    geometry, polar, ratio, breakdown = axes.flat
    colors = ("#46546b", "#007a72")
    labels = ("4% 基准", "2% 薄翼")
    x = np.linspace(0, 1, 1001)
    for case, airfoil, color, label in zip(cases.values(), (baseline, thin), colors, labels):
        upper, lower = airfoil.ordinates(x)
        geometry.plot(x, upper, color=color, label=label)
        geometry.plot(x, lower, color=color)
        rows = case["polar"]
        cruise = case["cruise"]
        lift = [row["cl"] for row in rows]
        for axis, key in ((polar, "cd"), (ratio, "ld")):
            axis.plot(lift, [row[key] for row in rows], ".-", color=color, label=label)
            axis.scatter(cruise["cl"], cruise[key], color=color, edgecolor="white", zorder=5,
                         s=75)
    geometry.plot(x, (upper + lower) / 2, "--", color="#777777", linewidth=1.1,
                  label="共同弯度线")
    geometry.set(title="翼型截面", xlabel="$x/c$", ylabel="$z/c$")
    geometry.legend(frameon=False, loc="upper right")
    for axis, title, ylabel in ((polar, "阻力极线", "$C_D$"), (ratio, "升阻比", "$L/D$")):
        axis.axvline(data["target_cl"], linestyle="--", linewidth=1.1, color="#8793a6",
                     label="巡航目标升力")
        axis.set(title=title, xlabel="$C_L$", ylabel=ylabel)
    polar.legend(frameon=False)
    ratio.legend(frameon=False, loc="lower right")

    parts = (("wing_cd_pressure", "主翼压阻", "#007a72"),
             ("forebody_cd_pressure", "前体压阻", "#6483ad"),
             ("wing_cd_friction", "主翼摩阻", "#c6882e"),
             ("forebody_cd_friction", "前体摩阻", "#9a6d83"))
    totals = np.zeros(len(cases))
    for key, label, color in parts:
        values = np.array([case["cruise"][key] for case in cases.values()])
        breakdown.bar(labels, values, bottom=totals, color=color, width=.5, label=label)
        totals += values
    for index, total in enumerate(totals):
        breakdown.text(index, total + .0008, f"{total:.5f}", ha="center")
    breakdown.set(title="同升力巡航点阻力分项", ylabel="$C_D$", ylim=(0, .059))
    breakdown.legend(frameon=False, ncols=2, loc="upper right")
    for axis in axes.flat:
        axis.grid(axis="y", alpha=.24)
        axis.set_axisbelow(True)
    fig.suptitle("Ma25 翼型厚度对巡航气动的影响 · Ma 3.5 · 细网格", fontsize=17)
    fig.savefig(OUTPUT / "thickness_comparison.png", dpi=180, facecolor="white")


if __name__ == "__main__":
    main()
