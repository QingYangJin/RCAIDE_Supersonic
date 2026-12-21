"""Render the same tagged surfaces used to measure the projected areas."""
import json
from pathlib import Path

from matplotlib import font_manager
import matplotlib
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib.patches import Patch
import numpy as np

HERE = Path(__file__).resolve().parent
font = Path("C:/Windows/Fonts/msyh.ttc")
if font.is_file():
    font_manager.fontManager.addfont(font)
    matplotlib.rcParams["font.family"] = font_manager.FontProperties(fname=font).get_name()
    matplotlib.rcParams["axes.unicode_minus"] = False

colors = {"wing": "#4482b8", "fairing": "#e3a444", "body": "#dae0e6"}
records = json.loads((HERE / "geometry_comparison.json").read_text())
fig, axes = plt.subplots(1, 2, figsize=(8.2, 7.3), layout="constrained", sharex=True, sharey=True)
for name, title, ax in zip(("baseline", "enlarged"), ("原算例", "修改后"), axes):
    with np.load(HERE / name / "tagged-source-surface.npz") as data:
        xyz = data["points"][data["triangles"]]
        regions = data["regions"]
    z_normal = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])[:, 2]
    labels = np.where(regions == "main_wing", "wing",
                      np.where(regions == "wing_body_fairing", "fairing", "body"))
    for key in ("body", "fairing", "wing"):
        polygons = xyz[(labels == key) & (z_normal > 0)][:, :, [1, 0]]
        ax.add_collection(PolyCollection(polygons, facecolors=colors[key], edgecolors=colors[key],
                                         linewidths=.14))
    areas = records[name]["areas"]
    exposed = areas["main_wing"]["projected_skin_area_m2"]
    fairing = areas["wing_body_fairing"]["projected_skin_area_m2"]
    ax.set_title(f"{title}\n外露主翼 {exposed:,.1f} m²  ·  融合段 {fairing:,.1f} m²")
    ax.set(xlim=(-31, 31), ylim=(93, -3), aspect="equal", xlabel="横向站位（m）")
    ax.grid(alpha=.18, zorder=0)
axes[0].set_ylabel("距机头的纵向站位（m）")
fig.legend(handles=[Patch(color=colors[name], label=label) for name, label in
                     (("wing", "外露主翼"), ("fairing", "翼身融合段"), ("body", "机身与尾翼"))],
           loc="outside lower center", ncols=3, frameon=False)
fig.savefig(HERE / "planform_comparison.png", dpi=170)
