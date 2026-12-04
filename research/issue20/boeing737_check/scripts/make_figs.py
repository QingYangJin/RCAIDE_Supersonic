# -*- coding: utf-8 -*-
"""生成 Issue #20 第二步要求的曲线图：高度–航程、质量–航程、累积油耗–航程 + 逐段油耗分布。"""
import json, os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import rcParams

rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
d = json.load(open(os.path.join(OUT, "baseline_segments.json"), encoding="utf-8"))
segs = d["segments"]

# 拼接全局轨迹
T, ALT, RNG, MASS, CUMF, V = [], [], [], [], [], []
for s in segs:
    for i in range(len(s["t"])):
        if T and abs(s["t"][i] - T[-1]) < 1e-9:
            continue  # 段边界重复点只保留一个
        T.append(s["t"][i]); ALT.append(s["altitude"][i]); RNG.append(s["range"][i] / 1000.0)
        MASS.append(s["mass"][i]); CUMF.append(s["cum_fuel"][i]); V.append(s["true_airspeed"][i])

tags = [s["tag"] for s in segs]
bounds = []
acc = 0
for s in segs:
    bounds.append((tags[len(bounds)], acc, acc + s["range"][-1] / 1000.0))
    acc = s["range"][-1] / 1000.0

fig, axes = plt.subplots(3, 1, figsize=(10.5, 11.0), sharex=True)

ax = axes[0]
ax.plot(RNG, ALT, "-", color="#1f77b4", lw=1.8)
ax.axhline(10972.8, ls="--", lw=0.9, color="gray")
ax.text(120, 11150, "巡航高度 36000 ft = 10972.8 m", fontsize=9, color="gray")
ax.set_ylabel("高度 [m]"); ax.set_title("(a) 高度–航程剖面（11 段，Boeing_737_800.py @ec65e5a9）")
ax.grid(alpha=0.3)

ax = axes[1]
ax.plot(RNG, [m / 1000.0 for m in MASS], "-", color="#d62728", lw=1.8)
ax.set_ylabel("全机质量 [t]"); ax.set_title("(b) 质量–航程（起飞 79.000 t → 落地 47.706 t，耗油 31.294 t）")
ax.grid(alpha=0.3)
ax.annotate("起飞 79.000 t", xy=(RNG[0], MASS[0] / 1000), xytext=(700, 74),
            fontsize=9, arrowprops=dict(arrowstyle="->", lw=0.8))
ax.annotate("落地 47.706 t", xy=(RNG[-1], MASS[-1] / 1000), xytext=(7900, 55),
            fontsize=9, arrowprops=dict(arrowstyle="->", lw=0.8))

ax = axes[2]
ax.plot(RNG, [c / 1000.0 for c in CUMF], "-", color="#2ca02c", lw=1.8)
ax.set_xlabel("航程 [km]"); ax.set_ylabel("累积油耗 [t]")
ax.set_title("(c) 累积油耗–航程（总计 31.294 t，巡航段占 68.1%）")
ax.grid(alpha=0.3)

for a in axes:
    for name, x0, x1 in bounds:
        a.axvline(x0, color="0.85", lw=0.6, zorder=0)
plt.tight_layout()
p1 = os.path.join(OUT, "fig_profile_vs_range.png")
fig.savefig(p1, dpi=160); plt.close(fig)

# 逐段油耗柱状图
fig, ax = plt.subplots(figsize=(11.5, 5.2))
rates = json.load(open(os.path.join(OUT, "report_metrics.json"), encoding="utf-8"))["segment_fuel_rates"]
labels = [r["tag"] for r in rates]
vals = [r["dMass_kg"] for r in rates]
colors = ["#d62728" if v > 1000 else "#1f77b4" for v in vals]
bars = ax.bar(range(len(labels)), vals, color=colors)
ax.set_xticks(range(len(labels)))
ax.set_xticklabels(labels, rotation=35, ha="right", fontsize=8.5)
ax.set_ylabel("该段耗油 [kg]")
ax.set_title("逐段耗油量（红=>1000 kg；巡航 21315.5 kg 占 68.1%，Landing 段 795.6 kg 数据不可信）")
for b, v in zip(bars, vals):
    ax.text(b.get_x() + b.get_width() / 2, v + 250, "%.0f" % v, ha="center", fontsize=7.5)
ax.grid(alpha=0.3, axis="y")
plt.tight_layout()
p2 = os.path.join(OUT, "fig_segment_fuel.png")
fig.savefig(p2, dpi=160); plt.close(fig)

print("saved", p1, os.path.getsize(p1))
print("saved", p2, os.path.getsize(p2))
print("total range km", RNG[-1], "mass", MASS[0], "->", MASS[-1], "fuel", CUMF[-1])
