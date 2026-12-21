import csv
import itertools
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT.parents[1]))

from check_compromise import inputs
from ma25_mvp.wing_cst import WingCST
from nsga2.high_speed import vorlax, wing_sections
from nsga2.model import GRIDS, design_at

ANGLE_GRID = (0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13)
LIFT_POINTS = (.092, .092 * 57 / 54.015, .11867755019608726 * 1231 / 805.346768334757)
DESIGN = design_at(inputs()[0]["point"])
LE_MA, CHORD_MA, X, *_ = wing_sections(DESIGN)
LE_DELTA = np.array([[0., 0., 0.], [7.42, 3.5, 0.], [10.60, 4.25, -1.5*np.sin(np.pi/3)]])
CHORD_DELTA = np.array([11., 3.58, .40])

def run_case(geometry, mach, thickness, fidelity):
    leading, chord = (LE_MA, CHORD_MA) if geometry.startswith("ma25") else (LE_DELTA, CHORD_DELTA)
    area = float(np.sum(np.diff(leading[:, 1]) * (chord[:-1] + chord[1:])))
    if geometry == "ma25_original" or geometry.startswith("ma25_sweep_"):
        sections = wing_sections(DESIGN)
        if geometry.startswith("ma25_sweep_"):
            sweep_deg = float(geometry.removeprefix("ma25_sweep_"))
            leading = leading.copy()
            dx, dy, _ = leading[2] - leading[1]
            leading[2:, 0] += dy * np.tan(np.deg2rad(sweep_deg)) - dx
            sections = (leading, *sections[1:])
    else:
        # Same symmetric CST thickness distribution on both planforms.
        upper, lower = WingCST().ordinates(X)
        ratio = thickness / .04
        radius = .5 * WingCST().upper[0]**2 * ratio**2
        sections = leading, chord, X, upper*ratio, lower*ratio, np.array([radius, radius])
    reference = (area, np.sum(np.diff(leading[:, 1]) * (chord[:-1]**2 +
                  chord[:-1]*chord[1:] + chord[1:]**2)) * 2/3 / area,
                 2*leading[-1, 1], (0., 0., 0.))
    tag = f"{geometry}-m{mach:g}-t{100*thickness:g}"
    rows = vorlax(sections, reference, GRIDS[fidelity]["high"], ANGLE_GRID,
                  OUT / fidelity / tag, mach)
    pressure_zero = next(row["cd_pressure"] for row in rows if row["alpha"] == 0)
    result = []
    for cl in LIFT_POINTS:
        pairs = [(a, b) for a, b in zip(rows, rows[1:])
                 if min(a["cd_pressure"], b["cd_pressure"]) > 0
                 and a["cl"] <= cl <= b["cl"]]
        if not pairs:
            print(f"NO VALID BRACKET: {tag} at CL={cl:.5f}", file=sys.stderr)
            continue
        lo, hi = pairs[0]
        abscissa = (cl-lo["cl"]) / (hi["cl"]-lo["cl"])
        alpha = lo["alpha"] + abscissa*(hi["alpha"]-lo["alpha"])
        pressure = lo["cd_pressure"] + abscissa*(hi["cd_pressure"]-lo["cd_pressure"])
        result.append(dict(geometry=geometry, mach=mach, tc=thickness,
                           exposed_projected_area_m2=area, cl=cl, alpha_deg=alpha,
                           cd_pressure=pressure, cd_pressure_alpha0=pressure_zero,
                           cl_over_cd_pressure=cl/pressure))
    return result

if __name__ == "__main__":
    fidelity = sys.argv[1]
    cases = list(itertools.product(("ma25_symmetric_section", "xb70_style_delta"), (3.,3.5), (.025,.04)))
    cases.append(("ma25_original", 3.5, .04))
    cases.extend((f"ma25_sweep_{sweep}", 3.5, .04) for sweep in (49.36, 65.57, 75))
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(run_case, *case, fidelity) for case in cases]
        result = [row for job in jobs for row in job.result()]
    with (OUT / fidelity / "matched.csv").open("w", newline="", encoding="ascii") as file:
        writer = csv.DictWriter(file, fieldnames=list(result[0]))
        writer.writeheader()
        writer.writerows(result)
    for row in result:
        print(f'{row["geometry"]:25} {row["mach"]:.1f} {row["tc"]:.3f} {row["cl"]:.5f} '
              f'{row["alpha_deg"]:6.2f} {row["cd_pressure"]:.5f} {row["cd_pressure_alpha0"]:.5f} '
              f'{row["cl_over_cd_pressure"]:.2f}')

