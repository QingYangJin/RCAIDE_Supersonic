"""Plot the positive-camber screen and the wing-body comparisons."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np

from positive_camber import CAMBER, LD, PREVIOUS, ROOT, read_csv

font = "C:/Windows/Fonts/msyh.ttc"
font_manager.fontManager.addfont(font)
plt.rcParams.update({"font.family": font_manager.FontProperties(fname=font).get_name(),
                     "axes.unicode_minus": False, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.titlelocation": "left",
                     "savefig.dpi": 175})

rows = read_csv(ROOT / "polar.csv")
base_path = next((PREVIOUS.parent / "ma25-wing-body-joint-20261129" / "modified" / "airfoils").glob("*.dat"))
raw = np.loadtxt(base_path, skiprows=1)
split = np.argmin(raw[:, 0])
upper, lower = raw[:split + 1][::-1], raw[split:]
np.testing.assert_allclose(upper[:, 0], lower[:, 0], atol=1e-12)
x = upper[:, 0]
original = (x, (upper[:, 1] + lower[:, 1])/2 + x*np.tan(np.deg2rad(1.)))

fig, axes = plt.subplots(2, 2, figsize=(10.7, 7.8), layout="constrained")
section, candidates, lift, ratio = axes.flat
colors = {"original": "#455c70", "negative": "#b15537", "weak": "#087e83"}
labels = {"original": "原翼型", "negative": "负弯度候选", "weak": "弱正弯度候选"}
for name, coords in (
    ("original", original),
    ("negative", np.loadtxt(PREVIOUS/"aft-minus/modified/section.csv", delimiter=",", skiprows=1).T[[0,3]]),
    ("weak", np.loadtxt(ROOT/"weak-a/modified/section.csv", delimiter=",", skiprows=1).T[[0,3]]),
):
    section.plot(100*coords[0], 100*coords[1], lw=1.8, c=colors[name], label=labels[name])

section.axhline(0, color="#858585", lw=.8)
section.set(title="对齐弦线后的中弧线", xlabel="弦向位置 x/c (%)", ylabel="中弧线高度 (% 弦长)")
section.legend(loc="lower right", frameon=False)

for row in rows:
    if row["grid"] != "a" or float(row["alpha_deg"]) != 3 or row["candidate"] not in CAMBER:
        continue
    name = row["candidate"]
    y = float(row["delta_LD"])
    x = float(row["maximum_camber_over_chord"])*100
    candidates.scatter(x, y, c=colors["weak"] if name == "weak" else "#72879b", s=30)
names = [("weak", "弱正弯度"), ("weak-aft", "弱后弯"), ("forward", "前段"),
         ("mid", "中段"), ("aft", "后段"), ("aft-strong", "较强后弯")]
cases = {r["candidate"]:r for r in rows if r["grid"] == "a" and float(r["alpha_deg"]) == 3}
for index, (name, label) in enumerate(names):
    row = cases[name]
    x = float(row["maximum_camber_over_chord"])*100
    y = float(row["delta_LD"])
    candidates.annotate(label, (x,y), xytext=(4, 8 if index % 2 == 0 else -13),
                        textcoords="offset points", fontsize=8, ha="left")
candidates.axhline(0, color="#858585", lw=.8)
candidates.margins(x=.17, y=.22)
candidates.set(title="正弯度候选筛选 | 3°", xlabel="最大弯度 (% 弦长)", ylabel="相对原翼型的升阻比变化")

for grid, style in (("a", "o-"), ("b", "s--")):
    for name, color in colors.items():
        points = sorted((r for r in rows if r["grid"] == grid and r["candidate"] == name),
                        key=lambda r: float(r["alpha_deg"]))
        for axis, key, scale in ((lift, "lift_kN", .001), (ratio, LD, 1.)):
            axis.plot([float(r["alpha_deg"]) for r in points], [float(r[key])*scale for r in points],
                      style, color=color, lw=1.35, ms=4, label=labels[name] if grid == "a" else None)
demand = float(rows[0]["lift_required_kN"])/1000
lift.axhline(demand, color="#353535", lw=1.)
lift.text(2., demand + .06, f"平飞需求 {demand:.3f} MN", fontsize=9)
lift.set(title="升力及平飞需求", ylabel="升力 (MN)", ylim=(.8,4.0))
ratio.set(title="估算升阻比", ylabel="L/D")
ratio.text(.04,.08,"实线为网格 A，虚线为网格 B", transform=ratio.transAxes, fontsize=9)
for axis in (lift, ratio):
    axis.set(xlabel="机身迎角 (°)", xticks=(2,3,4), xlim=(1.88,4.12))
for axis in axes.flat:
    axis.grid(alpha=.22)
fig.suptitle("Ma25 翼身联合计算 | Ma 3.5 · 26 km", fontsize=15, weight="bold")
for extension in ("png", "svg"):
    fig.savefig(ROOT / f"positive-camber-comparison.{extension}", facecolor="white")

