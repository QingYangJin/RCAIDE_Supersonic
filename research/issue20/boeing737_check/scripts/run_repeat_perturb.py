# -*- coding: utf-8 -*-
"""T2 第2步：确定性复跑 + 单项扰动（payload +10%）+ 收敛性诊断。"""
import sys, os, json, time
TUT = r"D:/RCAIDE/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission"
sys.path.insert(0, TUT)
import matplotlib; matplotlib.use("Agg")
import numpy as np
import RCAIDE
import Boeing_737_800 as B

OUT = r"D:/RCAIDE/research/boeing737_check/out"
os.makedirs(OUT, exist_ok=True)

def arr(x):
    a = np.asarray(x, dtype=float).ravel()
    return [None if (np.isnan(v) or np.isinf(v)) else float(v) for v in a]

def grab(results):
    recs = []
    for s in results.segments:
        c = s.conditions
        r = {"tag": s.tag}
        def safe(fn):
            try: return fn()
            except Exception: return None
        r["t"] = safe(lambda: arr(c["frames"]["inertial"]["time"][:, 0]))
        r["altitude"] = safe(lambda: arr(c["freestream"]["altitude"]))
        r["true_airspeed"] = safe(lambda: arr(c["freestream"]["velocity"]))
        r["range"] = safe(lambda: arr(c["frames"]["inertial"]["aircraft_range"][:, 0]))
        r["mass"] = safe(lambda: arr(c["weights"]["vehicle"]["mass"]))
        r["cum_fuel"] = safe(lambda: arr(c["energy"]["cumulative_fuel_consumption"]))
        r["throttle"] = safe(lambda: arr(s.state.unknowns["throttle_0"]))
        recs.append(r)
    return recs

def run(**override):
    t0 = time.time()
    vehicle = B.vehicle_setup()
    if override:
        if "payload_factor" in override:
            vehicle.mass_properties.payload = override["payload_factor"] * 21000.0 * RCAIDE.Framework.Core.Units.kilogram
        if "cruise_distance_km" in override:
            pass
    configs = B.configs_setup(vehicle)
    analyses = B.analyses_setup(configs)
    mission = B.mission_setup(analyses)
    missions = B.missions_setup(mission)
    res = missions.base_mission.evaluate()
    return res, time.time() - t0, vehicle

def summarize(recs):
    out = []
    for r in recs:
        out.append({"tag": r["tag"],
                    "t_end": r["t"][-1] if r["t"] else None,
                    "alt_end": r["altitude"][-1] if r["altitude"] else None,
                    "mass_start": r["mass"][0] if r["mass"] else None,
                    "mass_end": r["mass"][-1] if r["mass"] else None,
                    "range_end": r["range"][-1] if r["range"] else None})
    return out

report = {}

# ---- 1. 复跑（确定性验证）----
res2, w2, _ = run()
rec2 = grab(res2)
report["repeat"] = {"wall_s": w2, "segments": summarize(rec2)}
print("REPEAT done", round(w2,1), flush=True)

# ---- 2. 扰动：payload 0.5 -> 0.55 max_payload (+10.5%) ----
res3, w3, veh3 = run(payload_factor=0.55)
rec3 = grab(res3)
report["perturb_payload"] = {"wall_s": w3, "segments": summarize(rec3),
                             "payload_kg": float(RCAIDE.Framework.Core.Units.convert(veh3.mass_properties.payload, "kg")) if hasattr(RCAIDE.Framework.Core.Units,"convert") else None}
print("PERTURB done", round(w3,1), flush=True)

json.dump(report, open(os.path.join(OUT, "repeat_perturb.json"), "w"), indent=1)

# ---- 3. 与 baseline 对比 ----
base = json.load(open(os.path.join(OUT, "baseline_segments.json")))
bmap = {s["tag"]: s for s in base["summary"]["segments"]}
rows = []
for a in report["repeat"]["segments"]:
    b = bmap.get(a["tag"], {})
    rows.append({"tag": a["tag"],
                 "base_mass_end": b.get("mass_end"),
                 "repeat_mass_end": a["mass_end"],
                 "abs_diff": None if (a["mass_end"] is None or b.get("mass_end") is None) else a["mass_end"]-b["mass_end"]})
json.dump(rows, open(os.path.join(OUT, "repeat_diff.json"), "w"), indent=1)
print(json.dumps(rows, indent=1)[:1500], flush=True)

# 扰动对比
pmap = {s["tag"]: s for s in report["perturb_payload"]["segments"]}
prows = []
for a in report["repeat"]["segments"]:
    p = pmap.get(a["tag"], {})
    prows.append({"tag": a["tag"], "mass_end_nominal": a["mass_end"], "mass_end_perturbed": p.get("mass_end"),
                  "delta": None if (a["mass_end"] is None or p.get("mass_end") is None) else p["mass_end"]-a["mass_end"]})
json.dump(prows, open(os.path.join(OUT, "perturb_diff.json"), "w"), indent=1)
print("PERTURB_DIFF", json.dumps(prows, indent=1)[:1200], flush=True)

tot_base = bmap.get("Landing", {}).get("mass_end")
tot_rep = report["repeat"]["segments"][-1]["mass_end"]
tot_pert = report["perturb_payload"]["segments"][-1]["mass_end"]
print("TOTAL landing mass base/repeat/perturb:", tot_base, tot_rep, tot_pert, flush=True)
print("DONE", flush=True)
