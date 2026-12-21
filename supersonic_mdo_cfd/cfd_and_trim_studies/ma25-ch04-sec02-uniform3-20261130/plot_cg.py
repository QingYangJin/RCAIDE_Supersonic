from pathlib import Path
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np

out = Path(__file__).resolve().parent
j = json.loads((out / "cg-focus-evidence.json").read_text(encoding="utf-8"))
cases = {e["label"]:e for e in j["cases"]}
row = cases["C_nominal"]
xcg, f, cp = row["xcg_m"], j["focus"]["x_m"], row["x_cp_z0_m"]
mac, xle = j["mac_m"], j["mac_le_m"]
target = j["nominal_x_for_8pct_margin_m"]
with np.load(out / "tagged-source-surface.npz") as data:
    points = data["points"]
font_path = Path("C:/Windows/Fonts/msyh.ttc")
font_manager.fontManager.addfont(font_path)
plt.rcParams.update({"font.family":font_manager.FontProperties(fname=font_path).get_name(),
                     "axes.unicode_minus":False, "pdf.fonttype":42,
                     "axes.spines.top": False, "axes.spines.right":False,
                     "font.size":11})
navy, blue, orange, burgundy = "#18334a", "#176783", "#bb6226", "#8e3254"
fig, (ax, b) = plt.subplots(2,1, figsize=(10,7.2), layout="constrained",
                           gridspec_kw={"height_ratios":[1.03,1]})
fig.suptitle("Ma 3.5 巡航重心、焦点与配平力矩",fontsize=17,color=navy)
# The upper panel uses exact stations as markers on the same aircraft scale.
ax.scatter(points[::6,0], points[::6,1], s=1.5, alpha=.28, color="#7092a6",lw=0)
ax.set(xlim=(0,91),ylim=(-28,30),xlabel="纵向站位 x（m，向后为正）",ylabel="展向坐标 y（m）")
ax.plot([xle,xle+mac],[-18,-18],color=navy,lw=2.2)
ax.text(xle+mac*.72,-22,f"平均气动弦 {mac:.2f} m",ha="center",color=navy,fontsize=9)
for x, color, label, xytext, valign in [
        (xcg,blue, f"巡航重心 {xcg:.2f} m",(25,22),"center"),
        (f,orange, f"气动焦点 {f:.2f} m",(79,22),"center"),
        (cp,burgundy, f"零压力力矩站位 {cp:.2f} m",(78,-8),"center")]:
    ax.scatter([x],[0],s=67,color=color,zorder=4, linewidth=1.,edgecolors="white")
    ax.annotate(label, (x,0), xytext=xytext, ha="center", va=valign, color=color,
                arrowprops={"arrowstyle":"-","color":color,"lw":1.2})
ax.grid(alpha=.16)
stations = np.linspace(42., 61., 181)
moment = row["per_m_cg_mnm"] * (stations-cp)
b.plot(stations,moment,color=navy,lw=2)
b.axhline(0,color="#667d8c",lw=1)
b.axvspan(cases["C_front"]["xcg_m"], cases["C_aft"]["xcg_m"], alpha=.12, color=blue,
          label="试算货位 54–68 m 的重心范围")
b.scatter([xcg,f,cp], row["per_m_cg_mnm"]*(np.array([xcg,f,cp])-cp),
          color=[blue,orange,burgundy], zorder=5, s=56)
b.annotate(f"名义重心 {row['pitch_moment_cg_mnm']:.1f} MN·m",
           (xcg,row["pitch_moment_cg_mnm"]),xytext=(48.,-50),color=blue,
           arrowprops={"arrowstyle":"-","color":blue})
b.axvline(target,color="#657d8a",linestyle="--",lw=1.2,label="静裕度 8% 对应站位")
b.axvline(f,color=orange,linestyle=":",lw=1.2)
b.set(xlim=(42,61),ylim=(-62,9),ylabel="气动俯仰力矩（MN·m）",
      xlabel=f"重心站位 x（m）  |  等升力迎角 {row['alpha_deg']:.2f}°，z = 0")
b.legend(loc="upper left",frameon=False)
b.grid(alpha=.18)
fig.savefig(out/"cruise-cg-focus.png",dpi=180)
fig.savefig(out/"cruise-cg-focus.pdf")
