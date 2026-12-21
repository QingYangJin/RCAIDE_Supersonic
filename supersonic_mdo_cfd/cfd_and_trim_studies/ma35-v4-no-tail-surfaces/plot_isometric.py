"""Render the exported CST mesh in a front-left orthographic isometric view."""

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import to_rgb
from matplotlib.font_manager import FontProperties
from matplotlib.patches import Patch
import numpy as np
from scipy.ndimage import binary_erosion


def unit(vector):
    return vector / np.linalg.norm(vector)


def rasterize(points, faces, colors, region_ids, width, height):
    depth = np.full((height, width), -np.inf)
    rgb = np.full((height, width, 3), 255, dtype=np.uint8)
    visible = np.full((height, width), -1, dtype=np.int8)
    for triangle, color, region_id in zip(points[faces], colors, region_ids):
        a, b, c = triangle
        lo = np.maximum(np.floor(triangle[:, :2].min(axis=0)).astype(int), 0)
        hi = np.minimum(np.ceil(triangle[:, :2].max(axis=0)).astype(int), [width, height])
        x = np.arange(lo[0], hi[0])[None, :] + 0.5 - a[0]
        y = np.arange(lo[1], hi[1])[:, None] + 0.5 - a[1]
        u, v = b - a, c - a
        determinant = u[0] * v[1] - u[1] * v[0]
        if abs(determinant) < 1e-10:
            continue
        s = (v[1] * x - v[0] * y) / determinant
        t = (u[0] * y - u[1] * x) / determinant
        z = a[2] + s * u[2] + t * v[2]
        rows, cols = slice(lo[1], hi[1]), slice(lo[0], hi[0])
        near = (s >= -1e-8) & (t >= -1e-8) & (s + t <= 1 + 1e-8) & (z > depth[rows, cols])
        depth[rows, cols][near] = z[near]
        rgb[rows, cols][near] = color
        visible[rows, cols][near] = region_id
    return rgb, visible


folder = Path(__file__).resolve().parent
receipt = json.loads((folder / "geometry_checks.json").read_text(encoding="utf-8"))
with np.load(folder / "airframe.npz") as mesh:
    vertices, faces, regions = (mesh[name] for name in ("vertices", "faces", "regions"))

camera = unit(np.array([-1., -1., 1.]))
right = unit(np.cross([0., 0., 1.], camera))
up = np.cross(camera, right)
rotation = np.column_stack((right, up, camera))
np.testing.assert_allclose(np.linalg.norm(rotation[:, :2], axis=1), np.sqrt(2 / 3))
view = vertices @ rotation

parts = (
    ("前体上表面（CST）", "forebody_upper", "#0072B2", "#63B9DC"),
    ("前体下表面", "forebody_lower", "#42637A", None),
    ("前体过渡段", "forebody_transition", "#D59B26", None),
    ("机身（CST）", "fuselage", "#9AAAB9", "#445F76"),
    ("翼身融合段", "wing_body_fairing", "#1C8872", None),
    ("主翼（CST 翼型）", "main_wing", "#41556D", "#72ADDA"),
)
part_ids = {region: index for index, (_, region, _, _) in enumerate(parts)}
face_ids = np.array([part_ids[region] for region in regions], dtype=np.int8)
base_colors = np.array([to_rgb(color) for _, _, color, _ in parts])[face_ids]
triangles = vertices[faces]
normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
normals /= np.linalg.norm(normals, axis=1)[:, None]
light = unit(np.array([-0.4, -0.7, 1.5]))
lighting = 0.63 + 0.37 * np.maximum(0, normals @ light)
colors = np.round(255 * base_colors * lighting[:, None]).astype(np.uint8)

view[:, :2] -= view[:, :2].min(axis=0)
width = 2000
view[:, :2] *= (width - 16) / np.ptp(view[:, 0])
view[:, :2] += 8
height = int(np.ceil(view[:, 1].max())) + 8
image, visible = rasterize(view, faces, colors, face_ids, width, height)
for index, (_, _, _, outline) in enumerate(parts):
    if outline:
        mask = visible == index
        border = mask & ~binary_erosion(mask, iterations=4)
        image[border] = np.round(255 * np.array(to_rgb(outline))).astype(np.uint8)

chinese_font = "C:/Windows/Fonts/msyh.ttc"
fig = plt.figure(figsize=(11, 6.0), facecolor="white")
ax = fig.add_axes([.075, .12, .85, .83])
ax.imshow(image, origin="lower", interpolation="antialiased")
ax.set_axis_off()

axes = fig.add_axes([.802, .15, .107, .15], aspect="equal", xlim=(-1, 1), ylim=(-.72, 1.04))
axes.set_axis_off()
for label, (x, y) in zip(("X", "Y", "Z"), rotation[:, :2]):
    axes.annotate("", xy=(x, y), xytext=(0, 0),
                  arrowprops=dict(arrowstyle="-|>", color="#41556D", lw=1.1))
    axes.text(x * 1.26, y * 1.20, label, ha="center", va="center", fontsize=9, color="#182638")

fig.legend(handles=[Patch(facecolor=color, edgecolor=outline or "none", linewidth=1.2, label=name)
                    for name, _, color, outline in parts],
           loc="lower center", bbox_to_anchor=(.5, .048), ncol=len(parts), frameon=False,
           borderaxespad=0, prop=FontProperties(fname=chinese_font, size=10.5),
           handlelength=1.15, columnspacing=1.55)
fig.savefig(folder / "ma35-v4-cst-isometric.png", dpi=220, metadata={
    "Description": "Ma35 v4 airframe without vertical tails or ventral fins. "
                   "Equal axis scale, orthographic projection, camera direction (-1,-1,1). "
                   "Visible boundaries of the CST forebody upper surface, fuselage, "
                   "and wing surfaces are outlined. "
                   f"Source: airframe.npz. Geometry hash {receipt['geometry_hash']}.",
})
plt.close(fig)
