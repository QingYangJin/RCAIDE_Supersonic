import csv
import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from check_compromise import inputs
from ma25_mvp.wing import Flow
import nsga2.high_speed as solver
from nsga2.model import GRIDS, design_at, forebody_grid, shock_margin

output = Path(__file__).resolve().parent
receipt, _, _, _ = inputs()
design = design_at(receipt["point"])
fidelity = sys.argv[1] if len(sys.argv) > 1 else "fine"
grid = GRIDS[fidelity]
forebody = forebody_grid(design, grid["forebody"])
angles = (2, 6, 9, 10, 10.25, 10.5, 11)
assert all(shock_margin(forebody, angle) >= 0 for angle in angles)

# Reproduce the report's dynamic pressure and speed at Ma 3.5, 26 km.
q_report = 18463.0
speed_report = 1046.95
mach = 3.5
temperature = (speed_report / mach)**2 / (1.4 * 287.05)
density = 2 * q_report / speed_report**2
def report_flow(mach, alpha):
    return Flow(mach, alpha, temperature_k=temperature, density_kg_m3=density)
solver.Flow = report_flow
flow = report_flow(mach, 2)
q = 0.5 * flow.density_kg_m3 * flow.speed_m_s**2
rows = solver.high_speed(design, forebody, grid["high"], angles, output / ("vorlax" if fidelity == "fine" else "vorlax-" + fidelity))
area = design.reference.area_m2
weight = q_report * 710.6094 * 0.2737
required = weight / (q * area)
for row in rows:
    row["lift_n"] = row["cl"] * q * area
    row["drag_n"] = row["cd"] * q * area
    row["cm_geometry_origin"] = row["forebody_cm"] + row["wing_cm"]
low, high = next((a, b) for a, b in zip(rows, rows[1:]) if a["cl"] <= required <= b["cl"])
fraction = (required - low["cl"]) / (high["cl"] - low["cl"])
cruise = {name: low[name] + fraction * (high[name] - low[name]) for name in low}
cruise["ld"] = cruise["cl"] / cruise["cd"]
target_cd = required / 6.45
summary = {
    "candidate": receipt["key"], "geometry_sha256": receipt["geometry"]["hash"],
    "flow": asdict(flow), "q_pa": q, "reference_area_m2": area,
    "assumed_weight_n": weight, "weight_source": "report chapter 6 q S CL",
    "grid": grid, "point_untrimmed_linear_interpolation": cruise,
    "bracketing_alphas_deg": [low["alpha"], high["alpha"]],
    "cd_target_at_required_lift": target_cd,
    "excess_drag_n_at_required_lift": (cruise["cd"] - target_cd) * q * area,
    "polar": rows,
}
(output / ("result.json" if fidelity == "fine" else "result-" + fidelity + ".json")).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf8")
with (output / ("polar.csv" if fidelity == "fine" else "polar-" + fidelity + ".csv")).open("w", newline="", encoding="utf8") as file:
    writer = csv.DictWriter(file, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
print(json.dumps(summary, indent=2))

