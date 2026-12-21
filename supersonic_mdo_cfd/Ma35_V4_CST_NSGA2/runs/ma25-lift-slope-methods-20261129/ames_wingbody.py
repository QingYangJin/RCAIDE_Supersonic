"""Run NASA Ames WingBody on the Ma25 wing and an equivalent-area circular body."""
import math
import os
from pathlib import Path
import re
import subprocess

import numpy as np
from scipy.spatial import ConvexHull

from linear_surface import HERE, reference


def circular_body():
    mesh = HERE.parent / "ma25-wing-body-joint-20261129/baseline/airframe.npz"
    with np.load(mesh) as data:
        triangles = data["vertices"][data["faces"][data["regions"] != "main_wing"]]
    ends = triangles.min(axis=(0, 1))[0], triangles.max(axis=(0, 1))[0]
    edges = triangles[:, [0, 1, 2]].reshape(-1, 3), triangles[:, [1, 2, 0]].reshape(-1, 3)
    lower, upper = (np.where((edges[0][:, 0] <= edges[1][:, 0])[:, None], *order)
                    for order in (edges, edges[::-1]))
    xs = np.linspace(ends[0] + .02, ends[1] - .02, 41)
    radii, centers = [], []
    for x in xs:
        mask = (lower[:, 0] <= x) & (upper[:, 0] > x)
        start, end = lower[mask], upper[mask]
        fraction = (x - start[:, 0]) / (end[:, 0] - start[:, 0])
        section = start[:, 1:] + fraction[:, None] * (end - start)[:, 1:]
        hull = section[ConvexHull(section).vertices]
        nxt = np.roll(hull, -1, axis=0)
        cross = hull[:, 0] * nxt[:, 1] - hull[:, 1] * nxt[:, 0]
        radii.append(math.sqrt(cross.sum() / (2 * math.pi)))
        centers.append(np.dot(cross, hull[:, 1] + nxt[:, 1]) / (3 * cross.sum()))
    return xs, radii, centers


def deck(design, cols, rows, body_axial, body_circ, with_body=True):
    xyz, chord = reference.solver.wing_sections(design)[:2]
    xs, radii, centers = circular_body()
    numbers = lambda values: (","+chr(10)+" ").join(", ".join(f"{v:.7g}" for v in values[i:i+7]) for i in range(0, len(values), 7))
    lines = ["Ma25 Mach 3.5, equal convex-area circular body cross sections"]
    if with_body:
        lines.extend((
            f" &BODY BCODE=-1, NTAB={len(xs)},",
            f" X={numbers(xs)},",
            f" R={numbers(radii)},",
            f" Z={numbers(centers)},",
            f" XSTART={xyz[0, 0]:.7f}, NROWS={body_axial}, NB={body_circ},",
            " REFMOM=0., CBAR=22., SREF=1231., MACH=3.5, OC=0, RNL=0., /",
        ))
    camber_gradient = []
    for i, columns in enumerate(cols):
        a, b = xyz[i:i + 2]
        c, d = chord[i:i + 2]
        lines.extend((
            f" &WING TYPE=4, COLS={columns}, ROWS={rows}, SECT=1, OC=0,",
            " SREF=1231., CBAR=22., REFMOM=0., MACH=3.5,",
            f" ROOTLE={a[0]:.7f}, ROOTTE={a[0]+c:.7f}, ROOTY={a[1]:.7f}, ROOTZ={a[2]:.7f},",
            f" TIPLE={b[0]:.7f}, TIPTE={b[0]+max(d,.02):.7f}, TIPY={b[1]:.7f}, TIPZ={b[2]:.7f},",
            " TCROOT=.015, TCTIP=.015, /",
        ))
        xi = (np.arange(rows) + .95) / rows
        camber_at = lambda x: np.mean(design.airfoil.ordinates(x), axis=0)
        slope = (camber_at(xi + 1e-4) - camber_at(xi - 1e-4)) / 2e-4
        camber_gradient.extend(np.tile(slope, columns))
    lines.extend((
        " &AERO CASE=2, BODYCPEQ=1, WINGCPEQ=0, OC=0,",
        " /",
        " &INCR DELTA=2., OC=0, /",
        " &INCR DELTA=1., OC=0, /",
        " &INCR DELTA=1., OC=0, /",
    ))
    return "\n".join(lines) + "\n"


def main():
    receipt, *_ = reference.inputs()
    design = reference.design_at(receipt["point"])
    exe = HERE / "pdas/wingbody/wingbody.exe"
    libs = [HERE / "pdas/Library/mingw-w64/bin", "D:/Anaconda/Library/mingw-w64/bin"]
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([*(str(lib) for lib in libs), env["PATH"]])
    for label, cols, rows, axial, circum, with_body in (
            ("coupled-5", (3, 6, 2), 8, 7, 3, True),
            ("coupled-4", (3, 5, 2), 8, 6, 3, True),
            ("coupled-3", (3, 5, 2), 8, 7, 3, True)):
        target = HERE / ("ames-wingbody-" + label)
        target.mkdir(exist_ok=True)
        (target / "case.inp").write_text(deck(design, cols, rows, axial, circum, with_body))
        with (target / "log.txt").open("w") as f:
            subprocess.run([exe], input="case.inp\n", text=True, cwd=target, env=env,
                           stdout=f, stderr=subprocess.STDOUT, timeout=15, check=False)
        raw = (target / "wingbody.out").read_text(errors="replace")
        polar = [list(map(float, s.split())) for s in re.findall(r"Lift coeff[.]+([ \d.\-]+)", raw)]
        print(label, polar)
        if len(polar) == 4:
            print("slopes:", (np.array(polar[-1])-polar[1])/math.radians(2))


if __name__ == "__main__":
    main()

