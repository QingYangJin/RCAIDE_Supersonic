"""Screen off-design static margins, using current tail geometry and legacy wing-body slopes."""
import csv
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "ma25-fixed-tail-20261201"))
import screen

selected = ROOT / "ma25-tail-trim-drag-20261207" / "tail-plus-1deg-outer-washout"
configuration = screen.load(selected / "geometry.json")
mass_model = next(screen.load(path) for path in HERE.glob("*.json"))
design = configuration["tail"]
assert configuration["geometry_hash"] == mass_model["geometry_hash"]

def surface_stats(name, axis):
    selected_faces = points[faces[np.char.startswith(regions, name)]]
    normals = np.cross(selected_faces[:, 1] - selected_faces[:, 0],
                       selected_faces[:, 2] - selected_faces[:, 0]) / 2
    area = np.linalg.norm(normals, axis=1)
    weights = 0.5 * normals[:, axis] ** 2 / np.maximum(area, 1e-30)
    return weights.sum(), np.average(selected_faces.mean(axis=1)[:, 0], weights=weights)

with np.load(selected / "tagged-source-surface.npz") as mesh:
    points, faces, regions = (mesh[key] for key in ("points", "triangles", "regions"))
tail_pitch_area, tail_pitch_x = surface_stats("vertical_tail", 2)
tail_yaw_area, _ = surface_stats("vertical_tail", 1)
fin_yaw_area, fin_yaw_x = surface_stats("ventral_fin", 1)
prior_properties = screen.properties

def installed_properties(design, mach):
    data = prior_properties(design, mach)
    total_area = tail_pitch_area + tail_yaw_area
    data.update(area=total_area, cz=np.sqrt(tail_pitch_area / total_area),
                cy=np.sqrt(tail_yaw_area / total_area),
                x=tail_pitch_x - (0.25 * data["cbar"] if mach <= 1.2 else 0),
                f_area=fin_yaw_area, x_f=fin_yaw_x)
    return data

screen.properties = installed_properties
base = screen.BASE
old_polars = screen.rows(base / "other-mach-pressure-polar.csv")
sources = {mach:sum(row["stable"] == "True" for row in old_polars if float(row["mach"]) == mach)
           for mach in (0.85, 1.2, 2.5)}
dry_mass, dry_moment = mass_model["dry_mass_t"], mass_model["dry_moment_tm"]
stages = ("rotation", "takeoff_oei", "M085", "M120", "M250", "approach", "flare", "go_around")
records = []
for stage in stages:
    mach, _, fuel, *_ = screen.STAGES[stage]
    reserve = 3.0 if stage == "M250" else 0.0
    envelope = screen.envelope(fuel, dry_mass, dry_moment, reserve)
    for label, endpoint in zip(("front", "rear"), envelope):
        record = screen.solve(design, stage, endpoint["cg"], dry_mass + fuel)
        assert abs(record["sm"] - 100*(record["xnp"]-record["cg"])/screen.MAC) < 1e-8
        records.append(dict(stage=stage, mach=mach, mass_t=dry_mass+fuel, fuel_t=fuel,
                            inherited_polar_qualified_points=sources.get(mach),
                            fuel_moment_endpoint=label, fuel_T1_t=endpoint["fuel"][0],
                            fuel_T2_t=endpoint["fuel"][1], fuel_T3_t=endpoint["fuel"][2],
                            fuel_T4_t=endpoint["fuel"][3], **record))
with (HERE / "offdesign-screen.csv").open("w", encoding="utf-8-sig", newline="") as output:
    writer = csv.DictWriter(output, fieldnames=list(records[0]))
    writer.writeheader()
    writer.writerows(records)

# Ground clearance with the selected mesh and the inherited kinematics.
pitch, roll, compression, pivot, lateral_pivot = screen.SCENARIOS["crosswind"]
wing = points[np.unique(faces[np.isin(regions, ("main_wing", "wing_body_fairing"))])]
clearance = screen.ground(wing, (pitch, roll, compression, pivot, lateral_pivot)).min()
print(f"Tail pitch area {tail_pitch_area:.5f}; pitch station {tail_pitch_x:.5f}; "
      f"crosswind wing clearance {clearance:.4f} m")
for row in records:
    print(row["stage"], row["fuel_moment_endpoint"],
          {k:round(row[k], 4) for k in ("cg", "xnp", "sm", "cm_alpha", "alpha", "tail_reserve", "cnb", "clb", "residual_at_available_travel_mnm")})
