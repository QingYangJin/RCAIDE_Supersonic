# -*- coding: utf-8 -*-
"""T2 第2b步：有效扰动实验。
基线 takeoff 固定 79000kg，改 payload 不改变起飞重量（故 2a 的 payload 扰动无效，已记录为发现）。
本脚本做两个真正改变剖面的扰动：
  A) cruise 段 distance 7370 -> 7000 km (-5.02%)
  B) max_takeoff/takeoff 79000 -> 78210 kg (-1%)
"""
import sys, os, json, time
TUT = r"D:/RCAIDE/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission"
sys.path.insert(0, TUT)
import matplotlib; matplotlib.use("Agg")
import numpy as np
import RCAIDE
import Boeing_737_800 as B

OUT = r"D:/RCAIDE/research/boeing737_check/out"
Units = RCAIDE.Framework.Core.Units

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
        recs.append(r)
    return recs

def summarize(recs):
    return [{"tag": r["tag"], "t_end": r["t"][-1] if r["t"] else None,
             "mass_start": r["mass"][0] if r["mass"] else None,
             "mass_end": r["mass"][-1] if r["mass"] else None,
             "range_end": r["range"][-1] if r["range"] else None} for r in recs]

# 在 mission_setup 之后、evaluate 之前修改段属性
def build():
    vehicle = B.vehicle_setup()
    configs = B.configs_setup(vehicle)
    analyses = B.analyses_setup(configs)
    mission = B.mission_setup(analyses)
    return vehicle, mission

report = {}

# ---- A) cruise distance 7370 -> 7000 km ----
t0 = time.time()
vehicle, mission = build()
for seg in mission.segments:
    if seg.tag == "cruise":
        seg.distance = 7000 * Units.km
        print("A: cruise distance set to", seg.distance, flush=True)
missions = B.missions_setup(mission)
resA = missions.base_mission.evaluate()
report["A_distance_7000km"] = {"wall_s": time.time()-t0, "segments": summarize(grab(resA))}
print("A done", round(time.time()-t0,1), flush=True)

# ---- B) max_takeoff / takeoff 79000 -> 78210 kg ----
t0 = time.time()
vehicle, mission = build()
vehicle.mass_properties.max_takeoff = 78210 * Units.kilogram
vehicle.mass_properties.takeoff     = 78210 * Units.kilogram
missions = B.missions_setup(mission)
resB = missions.base_mission.evaluate()
report["B_takeoff_78210kg"] = {"wall_s": time.time()-t0, "segments": summarize(grab(resB))}
print("B done", round(time.time()-t0,1), flush=True)

json.dump(report, open(os.path.join(OUT, "perturb_valid.json"), "w"), indent=1)

base = json.load(open(os.path.join(OUT, "baseline_segments.json")))
bmap = {s["tag"]: s for s in base["summary"]["segments"]}
for key in ("A_distance_7000km", "B_takeoff_78210kg"):
    print("==", key, flush=True)
    for s in report[key]["segments"]:
        b = bmap.get(s["tag"], {})
        dm = None if s["mass_end"] is None or b.get("mass_end") is None else s["mass_end"]-b["mass_end"]
        print("  %-22s mass_start %12.2f  mass_end %12.2f  dMass %10.3f  range %10.1f" % (
            s["tag"], s["mass_start"] or float("nan"), s["mass_end"] or float("nan"),
            dm if dm is not None else float("nan"), s["range_end"] or float("nan")), flush=True)
print("DONE", flush=True)
