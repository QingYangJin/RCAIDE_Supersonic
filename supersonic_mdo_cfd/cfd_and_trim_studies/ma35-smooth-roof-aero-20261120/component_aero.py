"""Reproduce the Ma 3.5 component screening for the revised Ma25 roof."""

from dataclasses import asdict, replace
import csv
import json
from pathlib import Path

from ma25_mvp.aero import analyze_forebody
from ma25_mvp.airframe import Junction, vsp_references
from ma25_mvp.geometry import GeometryConfig, generate_forebody
from ma25_mvp.wing import Flow, Reference, WingPlanform, analyze_wing, build_v3_equivalent_wing
from ma25_mvp.wing_cst import WingCST


output = Path(__file__).resolve().parent
source = output.parent / "ma35-smooth-roof-20261120"
receipt = json.loads((source / "geometry_checks.json").read_text(encoding="utf-8"))
config = json.loads((source / "parameters.json").read_text(encoding="utf-8"))
envelope, _, source_hash = vsp_references(Path(receipt["vsp_baseline"]))
if source_hash != receipt["vsp_sha256"]:
    raise ValueError("VSP reference no longer matches the saved geometry")

forebody = GeometryConfig(**config["forebody"], vertical_envelope=envelope)
junction = Junction(**config["junction"])
wing = build_v3_equivalent_wing(
    (junction.wing_root_x_m, junction.wing_root_y_m, junction.wing_root_z_m),
    WingCST(**config["wing_cst"]), planform=WingPlanform(**config["wing_planform"]),
)
reference = Reference(wing.reference_area, wing.reference_chord, (12., 0., 0.))
rows, receipts = [], []
for revision in ("legacy_roof", "smooth_roof"):
    shape = replace(forebody, upper_crown_controls_m=(0., 0., 0.)) if revision == "legacy_roof" else forebody
    for spanwise, streamwise in ((31, 41), (61, 81), (121, 161), (121, 321)):
        mesh = generate_forebody(replace(shape, spanwise_points=spanwise, streamwise_points=streamwise))
        for alpha in (1., 2., 4.):
            flow = Flow(3.5, alpha)
            result = analyze_forebody(mesh, flow, reference)
            rows.append({
                "model": revision, "spanwise": spanwise, "streamwise": streamwise,
                "mach": flow.mach, "alpha_deg": alpha, "status": result.status, "reason": result.reason,
                "CL": result.cl, "CD_pressure": result.cd, "Cm": result.cm,
                "L_over_D_pressure": result.cl / result.cd if result.cd and result.cd > 0 else None,
                "lift_N": result.cl * flow.q_pa * reference.area_m2 if result.cl is not None else None,
            })
for alpha in (1., 2., 4.):
    flow = Flow(3.5, alpha)
    result = analyze_wing(wing, flow, reference)
    receipts.append({"flow": asdict(flow), "speed_m_s": flow.speed_m_s, "q_pa": flow.q_pa,
                     "result": asdict(result)})

with (output / "forebody_pressure.csv").open("w", newline="", encoding="utf-8") as stream:
    writer = csv.DictWriter(stream, rows[0])
    writer.writeheader()
    writer.writerows(rows)

(output / "component_aero.json").write_text(
    json.dumps({"geometry_hash": receipt["geometry_hash"], "reference": asdict(reference),
                "wing_cases": receipts}, indent=2, allow_nan=False) + "\n", encoding="utf-8")
