from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.ticker import FixedLocator

from plot_results import colors, names, save
from postprocess import extract, WEIGHT

rows, _ = extract()
fig, axes = plt.subplots(2, 2, figsize=(11.7, 7.8), layout="constrained")
for variant, color in colors.items():
    cases = sorted((r for r in rows if r["variant"] == variant and r["level"] == "half-param-fine"
                    and r["flux"] == "HLLC" and r["order"] == 1), key=lambda r: r["alpha_deg"])
    x = [r["alpha_deg"] for r in cases]
    def plot(ax, key, scale=1, **kwargs):
        ax.plot(x, [r[key] * scale for r in cases], color=color, **kwargs)
    plot(axes[0, 0], "Cl", marker="o", label=names[variant])
    plot(axes[0, 1], "Cd_pressure", marker="o")
    plot(axes[0, 1], "pressure_plus_friction_diagnostic", marker="s", linestyle="--", alpha=.8)
    plot(axes[1, 0], "pressure_only_ratio_diagnostic", marker="o")
    plot(axes[1, 0], "lift_to_estimated_drag_diagnostic", marker="s", linestyle="--", alpha=.8)
    plot(axes[1, 1], "lift_kN", scale=.001, marker="o")

for ax, ttl, ylabel in zip(axes.flat, ("升力系数", "阻力系数", "升阻比", "升力与平飞需求"),
                            ("$C_L$", "$C_D$", "$L/D$", "升力 (MN)")):
    ax.set(title=ttl, ylabel=ylabel, xlabel="机身迎角 (°)", xlim=(1.9, 4.10))
    ax.xaxis.set_major_locator(FixedLocator([2, 3, 4]))
    ax.grid(alpha=.23)
axes[0, 0].legend(frameon=False)
axes[1, 1].axhline(WEIGHT / 1e6, linewidth=1.3, color="#363636")
axes[1, 1].set_ylim(0, 4.05)
axes[1, 1].text(2.02, WEIGHT/1e6 + .08, f"平飞需求 {WEIGHT/1e6:.3f} MN", fontsize=10)
axes[0, 1].plot([], [], "k-o", label="Euler 压阻", lw=1)
axes[0, 1].plot([], [], "k--s", label="压阻 + 经验摩阻", lw=1)
axes[0, 1].legend(frameon=False, loc="upper left")
fig.suptitle("Ma25 乘波体翼身联合分析 | Ma 3.5 · 26 km", fontsize=16, fontweight="bold")
save(fig, "cruise-comparison")

