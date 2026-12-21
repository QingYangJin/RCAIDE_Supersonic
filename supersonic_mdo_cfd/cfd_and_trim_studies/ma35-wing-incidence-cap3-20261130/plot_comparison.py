"""Plot the selected candidate against the current cruise baseline."""
import csv
from pathlib import Path
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.interpolate import PchipInterpolator

HERE = Path(__file__).resolve().parent
BASELINE = HERE.parents[3] / "docs" / "ma25-analysis-baseline"
sys.path.insert(0, str(BASELINE))
import export_baseline as export


def load_data(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def main():
    export.setup_plot()
    summary = export.read_json(HERE / "result.json")
    selected = summary["best_lift_candidate"]
    winner = summary["candidates"][selected]
    candidate_rows = load_data(HERE / "direct-results.csv")
    baseline = load_data(BASELINE / "aero-vs-alpha.csv")
    chosen = [r for r in candidate_rows if r["candidate"] == selected]
    targets = [r["cl_required"] for r in summary["targets"]]
    y = np.array(winner["section_y_m"])
    sample = np.linspace(y[0], y[-1], 200)
    fig, axes = plt.subplots(1, 3, figsize=(13.6, 4.55), layout="constrained")
    fig.suptitle("Ma 3.5 巡航优化｜局部机翼安装角上限 3°", fontsize=17)
    for rows, section, color, label in (
        (baseline, summary["baseline"]["sections_deg"], "#697d91", "当前基准"),
        (chosen, winner["section_incidence_deg"], "#126586", "优化候选"),
    ):
        axes[0].plot(sample, PchipInterpolator(y, section)(sample),
                     color=color, label=label, linewidth=2)
        axes[0].scatter(y, section, color=color, s=20, zorder=3)
        values = {k: [float(r[k]) for r in rows] for k in ("alpha_deg", "cl", "cd_p")}
        axes[1].plot(values["alpha_deg"], values["cl"], "o-", color=color, markersize=4)
        axes[2].plot(values["cl"], values["cd_p"], "o-", color=color, markersize=4)
    axes[0].set(title="主翼实际安装角", xlabel="半翼展向位置 y（m）",
                ylabel="安装角（°）", xticks=[y[0], y[1], y[-2], y[-1]])
    axes[0].set_xticklabels([f"{x:.2f}" for x in y], fontsize=8)
    axes[0].legend(frameon=False, loc="lower left")
    axes[0].set_ylim(-1.45, 3.55)
    axes[1].axvline(4.5, color="#8695a4", ls=":", linewidth=1)
    axes[1].set(title="迎角与升力", xlabel="机体迎角 α（°）", ylabel=r"$C_L$")
    axes[2].set(title="等升力下的压力阻力", xlabel=r"$C_L$", ylabel=r"$C_{D,p}$")
    for target, label, color in zip(targets, ("名义", "重载"), ("#b87028", "#a94d4d")):
        axes[1].axhline(target, color=color, linewidth=.8, linestyle="--")
        axes[1].annotate(label, xy=(.025, target), xycoords=("axes fraction", "data"),
                         xytext=(0, 4), textcoords="offset points", color=color, fontsize=8)
        axes[2].axvline(target, color=color, linewidth=.8, linestyle="--")
    for ax in axes:
        ax.grid(alpha=.2)
        ax.set_axisbelow(True)
    fig.savefig(HERE / "cruise-comparison.png", dpi=190, facecolor="white")
    fig.savefig(HERE / "cruise-comparison.pdf", dpi=190, facecolor="white")


if __name__ == "__main__":
    main()

