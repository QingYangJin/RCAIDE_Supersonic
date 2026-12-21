import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

root = Path(__file__).resolve().parent
cases = json.loads((root / "fine" / "results.json").read_text(encoding="utf8"))["cases"]
baseline = cases["baseline"]
wing = baseline["geometry"]
cruise = baseline["cruise"]
plt.rcParams.update({"font.family": ["Microsoft YaHei", "DejaVu Sans"], "font.size": 10,
                    "axes.spines.top": False, "axes.spines.right": False,
                    "axes.unicode_minus": False})
fig, (left, right) = plt.subplots(1, 2, figsize=(11.8, 4.6), layout="constrained",
                                  gridspec_kw={"width_ratios": [1.05, 1.15]})
le = np.asarray(wing["leading_m"])
chords = np.asarray(wing["chords_m"])
colors = ("#5d8eaa", "#b74f37", "#7a858c")
for i, (key, label, color) in enumerate(zip(("inner", "outer", "tip"),
                                      ("内翼", "外翼", "下折翼尖"), colors)):
    a, b = le[i:i + 2]
    x = [a[0], b[0], b[0] + chords[i + 1], a[0] + chords[i]]
    y = [a[1], b[1], b[1], a[1]]
    share = (cruise[f"wing_{key}_upper_cd"] + cruise[f"wing_{key}_lower_cd"]) / cruise["wing_cd"]
    left.fill(x, y, color=color, edgecolor="white", linewidth=1.4,
              label=f"{label} {share:.0%}")
left.set(xlabel="纵向 x (m)", ylabel="展向 y (m)", title="半翼俯视与主翼压阻份额")
left.set_aspect("equal")
left.set_xlim(29, 85)
left.set_ylim(4, 29)
left.legend(loc="lower left", bbox_to_anchor=(0, -0.53), frameon=False, ncol=3)
left.grid(alpha=.17)
rows = [
    ("基准", "baseline"),
    ("外翼减薄", "outer_thin"),
    ("外翼减薄并修形", "outer_thin_nose"),
    ("全翼前缘修形", "nose_radius_only"),
    ("全翼减薄", "all_thin"),
    ("全翼减薄并修形", "thin_and_nose"),
]
labels = [name for name, _ in rows]
vals = [cases[k]["cruise"]["ld"] for _, k in rows]
y = np.arange(len(rows))
right.scatter(vals, y, s=48, color=["#596575", *["#217788"] * (len(rows) - 1)], zorder=3)
right.hlines(y, 3.40, vals, color="#c5d7da", lw=2)
right.set(yticks=y, yticklabels=labels, xlabel="达到相同升力时的升阻比",
          title="等面积修改结果", xlim=(3.40, 4.02))
right.invert_yaxis()
right.grid(axis="x", alpha=.23)
for yy, value in zip(y, vals):
    right.text(value + .023, yy, f"{value:.2f}", va="center")
fig.suptitle("Ma25 候选构型  |  Ma 3.5，26 km，未配平", fontsize=14, fontweight="bold")
fig.savefig(root / "pressure-and-geometry.png", dpi=170)

