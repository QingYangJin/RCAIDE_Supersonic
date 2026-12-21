
import json
import math
import sys
from pathlib import Path

import numpy as np
import trimesh

OUT = Path("D:/25/Softwares/RCAIDE/outputs")
TAIL = OUT / "ma25-vtail-aft-small-20261201"
LAYOUT = OUT / "ma25-cg-layout-station76-20261202"
sys.path.insert(0, str(TAIL))
from station_compare import read_json, read_csv, write_csv, Q, S, G
import screen

layout = next(r for r in read_csv(LAYOUT/"layout-screen.csv") if float(r["cargo_cg_m"]) == 64.)
case = next(r for r in read_csv(LAYOUT/"cruise-trim-screen.csv") if r["scenario"] == layout["scenario"])
data = read_json(LAYOUT/"inputs-and-checks.json")
cruise_mass = data["mass_t"]
cruise_incidence = float(case["trim_incidence_deg"])
fraction = cruise_incidence + 18.
model_folders = [TAIL / f"area-165-aft-3-inc-{inc}" for inc in (18,17)]
geometry = [read_json(folder/"geometry.json")["installed_surfaces"] for folder in model_folders]
design = read_json(model_folders[0]/"design.json")
design["incidence"] = cruise_incidence

def installed_surface(component, key):
    a, b = (item[component][key] for item in geometry)
    return a + fraction * (b - a)

old_properties = screen.properties
def properties(d, mach):
    p = old_properties(d,mach)
    lift_area = installed_surface("vertical_tail", "lift_area_m2")
    side_area = installed_surface("vertical_tail", "side_area_m2")
    effective_area = lift_area + side_area
    p.update(area=effective_area, cz=math.sqrt(lift_area/effective_area), cy=math.sqrt(side_area/effective_area),
             x=installed_surface("vertical_tail", "lift_x_m") - (.25*p["cbar"] if mach <= 1.2 else 0.),
             f_area=installed_surface("ventral_fin","side_area_m2"),
             x_f=installed_surface("ventral_fin","side_x_m"))
    return p

screen.properties = properties
ground_states = data["ground_states"]
nominal_thrust = screen.THRUST
stages = (
    ("rotation_aeo", "rotation", "rotation"),
    ("rotation_oei", "rotation", "rotation"),
    ("lift_off_oei", "takeoff_oei", "rotation"),
    ("approach_crosswind", "approach", "approach"),
    ("flare", "flare", "approach"),
    ("go_around_oei", "go_around", "approach"),
)
low_speed = []
for label, stage, phase in stages:
    for end in ("front", "rear"):
        mass = ground_states[phase]["mass_t"]
        cg = float(layout[f"{phase}_{end}_cg_m"])
        original_rotation = screen.STAGES["rotation"]
        try:
            if label == "rotation_aeo":
                screen.THRUST = 0.
                params = list(original_rotation)
                params[3] = 6*nominal_thrust
                screen.STAGES["rotation"] = tuple(params)
            result = screen.solve(design,stage,cg,mass)
        finally:
            screen.THRUST = nominal_thrust
            screen.STAGES["rotation"] = original_rotation
        low_speed.append(dict(case=label,fuel_moment_endpoint=end,mass_t=mass,
                              shortfall_to_vertical_balance_kn=(1.-result["lift_ratio"])*mass*G,
                              **result))
selected = [r for r in low_speed if r["fuel_moment_endpoint"] == ("rear" if r["case"].startswith(("rotation","lift_off")) else "front")]

meshes = [np.load(folder/"tagged-source-surface.npz") for folder in model_folders]
def mask_points(mesh, prefix):
    return mesh["points"][np.unique(mesh["triangles"][np.char.startswith(mesh["regions"], prefix)])]
takeoff_angle = next(r["alpha"] for r in selected if r["case"]=="lift_off_oei")
ground_groups = {"wing":screen.WING, "body":screen.BODY, "nacelle_envelope":screen.NACELLES}
for prefix in ("ventral_fin", "vertical_tail"):
    ground_groups[prefix] = np.concatenate([mask_points(mesh,prefix) for mesh in meshes])
clearance = []
checks = [(k,v) for k,v in screen.SCENARIOS.items() if k in ("rotate","flare","crosswind","stress")]
for key in ("rotate","flare"):
    state = screen.SCENARIOS[key]
    checks.append((f"lift_off_oei_pivot_{state[3]:g}",(takeoff_angle,0.,.45,state[3],0.)))
for label,state in checks:
    values = {part:float(screen.ground(points,state).min()) for part,points in ground_groups.items()}
    clearance.append(dict(case=label,pitch_deg=state[0],roll_deg=state[1],compression_m=state[2],pivot_m=state[3],
                          controlling_part=min(values,key=values.__getitem__),
                          min_clearance_m=min(values.values()),**values))

takeoff_mass = ground_states["rotation"]["mass_t"]
landing_mass = ground_states["approach"]["mass_t"]
reference_static_thrust = 1724.48
installed_thrust = reference_static_thrust*.45
surface_areas = [trimesh.load(folder/"airframe.stl").area for folder in model_folders]
wet_area = surface_areas[0]+fraction*(surface_areas[1]-surface_areas[0])
drag_pressure = float(case["trim_pressure_drag_kn"])
drag_skin = wet_area*Q*.00115/1000.
cruise_weight_kn = cruise_mass*G
tau = reference_static_thrust/(takeoff_mass*G)
summary = dict(cruise=dict(mass_t=cruise_mass,cg_m=float(case["cruise_cg_m"]),
    lift_required_kn=cruise_weight_kn,cl_required=1000.*cruise_weight_kn/(Q*S),alpha_deg=float(case["trim_alpha_deg"]),
    trim_incidence_deg=cruise_incidence,static_margin_pct=float(case["trim_sm_pct"]),pressure_drag_kn=drag_pressure,
    wet_area_m2=wet_area, skin_friction_approx_kn=drag_skin, sum_pressure_skin_kn=drag_pressure+drag_skin,
    assumed_installed_thrust_kn=installed_thrust,pressure_only_excess_thrust_kn=installed_thrust-drag_pressure,
    pressure_and_friction_excess_thrust_kn=installed_thrust-drag_pressure-drag_skin,
    required_installed_fraction=(drag_pressure+drag_skin)/reference_static_thrust),
    runway_statistical=dict(takeoff_mass_t=takeoff_mass,landing_mass_t=landing_mass,ref_area_m2=S,
                           takeoff_clmax_goal=.95,landing_clmax_goal=1.03,
                           takeoff_distance_target_inputs_m=2.34105*takeoff_mass*1000/(S*.95*tau),
                           landing_distance_target_inputs_m=9.468*landing_mass*1000/(S*1.03),
                           takeoff_clmax_needed_by_statistical_formula=2.34105*takeoff_mass*1000/(S*tau*3800),
                           landing_clmax_needed_by_statistical_formula=9.468*landing_mass*1000/(S*2500)))
assert math.isclose(float(case["cruise_cg_m"]), float(layout["cruise_cg_m"]),abs_tol=1e-10)
assert 0. <= fraction <= 1. and len(low_speed) == 12
assert abs(float(case["residual_range_max_mnm"])-float(case["residual_range_min_mnm"])) > 1.
write_csv(LAYOUT/"performance-76-low-speed.csv",low_speed)
write_csv(LAYOUT/"performance-76-ground-clearance.csv",clearance)
(LAYOUT/"performance-76-summary.json").write_text(json.dumps(summary, indent=2),encoding="utf-8")
print(json.dumps(summary,indent=2))
for r in selected:
    print({k:round(v,4) if isinstance(v,float) else v for k,v in r.items() if k in
          ("case","cg","alpha","lift_ratio","shortfall_to_vertical_balance_kn","tail_left","tail_right","tail_reserve","elevon_up","roll_elevon","cnb","residual_at_available_travel_mnm")})
for r in clearance:
    print({k:round(v,4) if isinstance(v,float) else v for k,v in r.items()})

