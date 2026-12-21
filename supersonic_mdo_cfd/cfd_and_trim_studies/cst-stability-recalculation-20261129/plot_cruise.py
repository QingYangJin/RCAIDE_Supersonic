"""Plot the first cruise sweep and show the sensitivity to the CG station."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

from solve import HERE, CONDITIONS, REF
from postprocess import STATION_SCALE

font_path=Path("C:/Windows/Fonts/msyh.ttc")
if font_path.is_file():
    font_manager.fontManager.addfont(str(font_path))
    plt.rcParams.update({"font.family":font_manager.FontProperties(fname=str(font_path)).get_name(),
                         "axes.unicode_minus":False})
plt.rcParams.update({"font.size":11, "axes.spines.top":False, "axes.spines.right":False,
                     "axes.edgecolor":"#8191a0", "axes.labelcolor":"#26354a",
                     "xtick.color":"#344760","ytick.color":"#344760"})
data=json.loads((HERE/"results.json").read_text())
rows=[p for p in data["cases"] if p["state"]=="C" and p["iterations"]>=30 and p["exit_code"]==0
      and p["order"]==1 and p["level"]=="coarse"]
selected=[d for d in data["static_derivatives"] if d["state"]=="C" and d["order"]==1
          and d["alpha"]==4.6 and d["step_deg"]==1 and d["axis"]=="a" and d["exit_all_zero"]]
colors={"with-v-tail":"#155e75","without-v-tail":"#a24d28"}
labels={"with-v-tail":"有 V 尾","without-v-tail":"无 V 尾"}

fig, ax=plt.subplots(2,2,figsize=(11.3,7.0),layout="constrained")
fig.patch.set_facecolor("#f8fafc")
fig.suptitle("巡航静稳定性｜马赫 3.5 · 高度 26 km",fontweight="bold",fontsize=18,color="#17283d")
report_cl=CONDITIONS["C"]["mass"]*9.80665/(CONDITIONS["C"]["dynamic_pressure"]*REF["area"])
ax[0,0].axhline(report_cl,ls=":",color="#62758b",label="按重量换算的平飞升力")
ax[0,0].axvline(4.6,ls=":",color="#9aabb8",linewidth=.8)
ax[0,1].axhline(0,ls=":",color="#8191a0")
ax[1,0].axvline(0,ls=":",color="#8191a0")
ax[1,0].axhline(0,ls=":",color="#8191a0")

for variant in colors:
    subset=[r for r in rows if r["variant"]==variant]
    longitudinal=sorted((r for r in subset if r["beta"]==0),key=lambda r:r["alpha"])
    lateral=sorted((r for r in subset if r["alpha"]==4.6),key=lambda r:r["beta"])
    color=colors[variant]
    if longitudinal:
        ax[0,0].plot([r["alpha"] for r in longitudinal],[r["CL"] for r in longitudinal],
                     "o-",lw=1.4,ms=5,color=color,label=labels[variant])
        ax[0,1].plot([r["alpha"] for r in longitudinal],[r["Cm"] for r in longitudinal],
                     "o-",lw=1.4,ms=5,color=color,label=labels[variant])
    if lateral:
        ax[1,0].plot([r["beta"] for r in lateral],[r["Cn"] for r in lateral],
                     "o-",lw=1.4,ms=5,color=color,label=labels[variant])

cg=CONDITIONS["C"]["cg"]
ax[1,1].axvline(cg,ls=":",color="#64748b",label="报告重心数值直接代入")
ax[1,1].axvline(cg*STATION_SCALE,ls="--",color="#466182",label="按机长比例映射重心")
for i,d in enumerate(sorted(selected,key=lambda d:d["variant"])):
    color=colors[d["variant"]]
    ax[1,1].scatter(d["neutral_point_x_m"],i,s=65,color=color,zorder=3)
    ax[1,1].text(d["neutral_point_x_m"]+.24,i,f'{d["neutral_point_x_m"]:.2f} m',
                 color=color,ha="left",va="center",fontsize=9)
ax[1,1].set_xlim(42.5,61.5)
ax[1,1].set_ylim(-.6,1.6)
ax[1,1].set_yticks(range(len(selected)),[labels[d["variant"]] for d in sorted(selected,key=lambda d:d["variant"])])
ax[1,1].legend(loc="lower left",fontsize=8,frameon=False)
ax[1,1].set(xlabel="从机头向后的位置（m）",title="迎角 4.6° 的局部中立点")

ax[0,0].set(xlabel="迎角（°）",ylabel="$C_L$",title="升力与飞行重量")
ax[0,1].set(xlabel="迎角（°）",ylabel="$C_m$",title="俯仰力矩（参考站位 44.816 m）")
ax[1,0].set(xlabel="侧滑角（°）",ylabel="$C_n$",title="迎角 4.6° 的偏航力矩")
ax[0,0].legend(loc="best",fontsize=8,frameon=False)
for panel in ax.flat:
    panel.grid(alpha=.16,axis="both")
    panel.set_axisbelow(True)
    panel.title.set_color("#26354a")
fig.savefig(HERE/"cruise-static-stability.png",dpi=190)
fig.savefig(HERE/"cruise-static-stability.pdf")


