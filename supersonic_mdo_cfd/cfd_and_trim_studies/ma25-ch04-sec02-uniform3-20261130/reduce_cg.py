"""Reduce the accepted airframe's CFD and the cruise mass-moment budget."""
import csv
import json
import math
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def history(folder):
    with (folder / "history.csv").open() as f:
        reader = csv.reader(f, skipinitialspace=True)
        names = [x.strip() for x in next(reader)]
        arr = np.asarray(list(reader), dtype=float)
    values = arr[-30:].mean(axis=0)
    return {k: float(values[names.index(col)]) for k, col in
            dict(cl="CL", cd_p="CD", cm="CMy", cfx="CFx", cfz="CFz").items()}

evidence = read_json(HERE / "evidence.json")
ref = evidence["solver_reference"]
q, area, c, x_ref = [ref[k] for k in ("dynamic_pressure_pa","area_m2","length_m","moment_x_m")]
arm_scale = q * area * c / 1e6
case_grid = HERE / "with-v-tail"
geometry = read_json(HERE / "geometry.json")["geometry"]
nose = geometry["bounds_m"][0][0]
xs, ys, _ = np.asarray(geometry["wing"]["leading"]).T
chord = np.asarray(geometry["wing"]["chords"])
cos_i = math.cos(math.radians(3))
x_projected = xs + .25 * chord * (1 - cos_i)
ch_projected = chord * cos_i
an, aw = np.polynomial.legendre.leggauss(3)
s_mac = i_c = i_x = 0.
for j in range(len(ys)-1):
    t = (1 + an) / 2
    w = aw * (ys[j+1] - ys[j]) / 2
    cx = np.interp(t, [0,1], ch_projected[j:j+2])
    xx = np.interp(t, [0,1], x_projected[j:j+2])
    s_mac += float(w @ cx)
    i_c += float(w @ (cx**2))
    i_x += float(w @ (xx*cx))
mac, mac_le = i_c / s_mac, i_x / s_mac
def percent_mac(x):
    return 100 * (x-mac_le)/mac

groups = [
    ("wing",44.800,34.20), ("body",49.200,33.50), ("tails",6.400,64.80),
    ("gear",16.000,35.60), ("propulsion",46.400,52.80), ("equipment",29.241,27.50),
    ("crew", .300,12.)]
operating_mass = sum(y[1] for y in groups)
operating_moment = sum(y[1]*y[2] for y in groups)
fuel_stations = np.asarray([28.,45.,52.5,63.5])
tank_capacity = np.asarray([110.,60.,25.,60.])
payload_mass = 45.
g = 9.80665
T = 222.65
M = 3.5
pressure = q/(.5*1.4*M**2)
rho = pressure/(287.05*T)
speed = M*math.sqrt(1.4*287.05*T)
mu = 1.716e-5*(T/273.15)**1.5*(273.15+110.4)/(T+110.4)
cf_plate = .455/(1 + .71**(1/3)*.2*M**2) * (
    math.log10(rho*speed*mac/mu)-2.80*math.log10(1 + .71**(1/3)*.2*M**2))**(-2.58)
cf_report = cf_plate * geometry["wet_area_m2"] / 1231.
cf_report_corrected = cf_report * 1.08

coarse = []
for old in evidence["results"]:
    if old["spatial_order"] != 1:
        continue
    if not old["iteration_screen_pass"]:
        continue
    info = dict(old)
    info.update(history(HERE.parent / old["case_dir"]))
    coarse.append(info)
refined = []
for path in sorted((case_grid/"refined").glob("M*/result.json")):
    row = read_json(path)
    if not row["exit_code"] and row["order"] == 1:
        row.update(history(path.parent))
        refined.append(row)

def fit(points):
    xyz = np.asarray([[np.radians(r["alpha_deg"]), r["cl"], r["cfz"], r["cm"]] for r in points])
    a = xyz[:,0]
    cl_a, cn_a, cm_a = (float(np.polyfit(a, xyz[:,i], 1)[0]) for i in (1,2,3))
    x = x_ref - c*cm_a/cn_a
    return dict(x_m=x, aft_of_nose_m=x-nose, mac_percent=percent_mac(x),
                cl_alpha_rad=cl_a, cn_alpha_rad=cn_a, cm_alpha_ref_rad=cm_a)

focus_coarse = fit([r for r in coarse if 4. <= r["alpha_deg"] <= 5.])
focus_refined = fit(refined) if len(refined) == 3 and all(r["stable"] for r in refined) else None
chosen = refined if focus_refined else coarse
focus = focus_refined or focus_coarse

def interpolate(series, cl_target):
    s = sorted(series,key=lambda r: r["cl"])
    if not s[0]["cl"] <= cl_target <= s[-1]["cl"]:
        return None
    return {k: float(np.interp(cl_target,[e["cl"] for e in s],[e[k] for e in s]))
            for k in ("alpha_deg","cd_p","cm","cfx","cfz")}

def at_cg(series, mass, xcg):
    cl_target = mass * 1000*g/(q*area)
    row = interpolate(series,cl_target)
    if row is None:
        return dict(cl=cl_target)
    row["cl"] = cl_target
    row["x_cp_z0_m"] = x_ref - c*row["cm"]/row["cfz"]
    row["cm_ac"] = row["cm"] + (focus["x_m"]-x_ref)*row["cfz"]/c
    row["cm_cg"] = row["cm"] + (xcg-x_ref)*row["cfz"]/c
    row["cm_alpha_cg_rad"] = focus["cn_alpha_rad"] * (xcg-focus["x_m"])/c
    row["pitch_moment_cg_mnm"] = row["cm_cg"]*arm_scale
    row["pressure_drag_kn"] = row["cd_p"]*q*area/1000.
    row["skin_drag_kn"] = cf_report_corrected*q*1231./1000.
    row["modeled_airframe_ld"] = mass*g/(row["pressure_drag_kn"]+row["skin_drag_kn"])
    row["per_m_cg_mnm"] = row["cfz"] * q * area / 1e6
    row["per_m_vertical_cg_mnm"] = -row["cfx"]*q*area/1e6
    return row

def scenario(label,payload_station, fuel_masses=None, fuel_mass=None, fuel_moment=None):
    if fuel_masses is not None:
        assert np.all(np.asarray(fuel_masses) <= tank_capacity+1e-8)
        fuel_mass = sum(fuel_masses)
        fuel_moment = float(np.asarray(fuel_masses) @ fuel_stations)
    mass = operating_mass + payload_mass + fuel_mass
    moment = operating_moment + payload_mass*payload_station + fuel_moment
    xcg = moment / mass
    point = at_cg(chosen, mass, xcg)
    if "cm_cg" not in point:
        point = at_cg(coarse, mass, xcg)
    return dict(label=label,mass_t=mass,total_mass_moment_tm=moment,
                payload_x_m=payload_station,fuel_mass_t=fuel_mass,
                fuel_moment_tm=fuel_moment,xcg_m=xcg,xcg_mac_percent=percent_mac(xcg),
                static_margin_percent=100*(focus["x_m"]-xcg)/mac, **point)

scenarios = [
    scenario("B_fuel_at_high_mach_sensitivity", 61., [18.,60.,8.9,42.]),
    scenario("C_legacy_cargo",48.,[3.,47.,8.9,55.]),
    scenario("C_front",54.,[3.,47.,8.9,55.]),
    scenario("C_nominal",61.,[3.,47.,8.9,55.]),
    scenario("C_aft",68.,[3.,47.,8.9,55.]),
    scenario("C_transfer_5t_to_fill_T4",61.,[0.,45.,8.9,60.]),
    scenario("C_most_aft_tank_capacity_bound",61.,[0.,28.9,25.,60.]),
    scenario("C_tank_bound_and_payload_x77",77.,[0.,28.9,25.,60.]),
    scenario("D_fuel_state_from_report",61.,fuel_mass=23.095,
             fuel_moment=10369.87-operating_moment-45*48),
]
nom = next(r for r in scenarios if r["label"]=="C_nominal")
# Proxy locations from the current planform and equal masses at the six nacelle midpoints.
nacelle_midpoint = float(np.mean(np.asarray([68.10, 70.35, 70.35]) + 6.0))
for label, wing_chord_fraction in (("C_layout_25", .25), ("C_layout_50", .50)):
    candidate = dict(nom)
    wing_station = mac_le + wing_chord_fraction * mac
    moment_delta = 44.8 * (wing_station - 34.2) + 46.4 * (nacelle_midpoint - 52.8)
    candidate["label"] = label
    candidate["total_mass_moment_tm"] += moment_delta
    x_shifted = candidate["total_mass_moment_tm"] / candidate["mass_t"]
    candidate.update(xcg_m=x_shifted, xcg_mac_percent=percent_mac(x_shifted),
                     static_margin_percent=100*(focus["x_m"]-x_shifted)/mac)
    candidate.update(at_cg(chosen, candidate["mass_t"], x_shifted))
    scenarios.append(candidate)
pressure_4p5 = next(r for r in chosen if r["alpha_deg"] == 4.5)
outputs = dict(
    source_geometry_hash=evidence["geometry_hash"], q_pa=q, solver_area_m2=area,
    report_area_m2=1231., cfd_moment_reference_x_m=x_ref, cfd_moment_length_m=c,
    mac_m=mac, mac_le_m=mac_le, nose_x_m=nose, planform_area_from_sections_m2=2*s_mac,
    focus=focus, focus_coarse=focus_coarse, focus_refined=focus_refined,
    cruise_rows_refined=refined, nominal_case_mass_t=nom["mass_t"],
    nominal_cg_m=nom["xcg_m"], operating_empty_mass_t=operating_mass,
    operating_empty_moment_tm=operating_moment,
    fuel_stations_m=fuel_stations.tolist(), fuel_capacity_t=tank_capacity.tolist(),
    group_mass_t_and_x_m=groups, cases=scenarios, alpha_4p5=pressure_4p5,
    skin_friction=dict(wet_area_m2=geometry["wet_area_m2"], re_l=rho*speed*mac/mu,
                       cf_plate=cf_plate, cd_f_on_report_area=cf_report,
                       cd_f_K_1p08_on_report_area=cf_report_corrected,
                       q_pa=q, pressure_pa=pressure, temperature_k=T, speed_mps=speed),
)
outputs["nominal_cg_move_for_zero_pressure_moment_m"] = (
    nom["x_cp_z0_m"]-nom["xcg_m"])
outputs["nominal_x_for_8pct_margin_m"] = focus["x_m"]-.08*mac
outputs["nominal_fuel_centroid_for_8pct_margin_m"] = (
    outputs["nominal_x_for_8pct_margin_m"]*nom["mass_t"]-operating_moment-payload_mass*61.
)/nom["fuel_mass_t"]
outputs["nominal_measured_force_moment_line_mnm_per_m"] = nom["per_m_cg_mnm"]
assert abs(coarse[3]["cfz"]) > 0 and 30 < mac < 40
assert abs((nom["xcg_m"]-nom["x_cp_z0_m"])*nom["per_m_cg_mnm"]
           -nom["pitch_moment_cg_mnm"]) < 1e-8
assert abs(operating_mass-192.341) < 1e-9
assert abs(scenarios[1]["fuel_mass_t"]-113.9) < 1e-8
(HERE/"cg-focus-evidence.json").write_text(json.dumps(outputs,indent=2)+"\n",encoding="utf-8")
keys = list(dict.fromkeys(k for row in scenarios for k in row))
with (HERE/"cg-scenarios.csv").open("w",newline="",encoding="utf-8-sig") as f:
    writer = csv.DictWriter(f, fieldnames=keys)
    writer.writeheader()
    writer.writerows(scenarios)
print(json.dumps({
    "mac":mac,"x_le_mac":mac_le,"focus":focus,
    "nominal":nom,"friction":outputs["skin_friction"],
    "eight_percent_target":outputs["nominal_x_for_8pct_margin_m"],
},indent=2))

