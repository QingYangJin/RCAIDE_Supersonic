# -*- coding: utf-8 -*-
"""从 mission.segments[*].analyses.vehicle 直接抓取重量分析结果（weight_breakdown + mass_properties），
替代早先从终端打印转录的硬编码。不改教程源码。"""
import os, sys, json, time
import numpy as np
TUT = r"D:/RCAIDE/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission"
sys.path.insert(0, TUT)
OUT = r"D:/RCAIDE/research/boeing737_check/out"
import matplotlib; matplotlib.use("Agg")
import Boeing_737_800 as B

t0 = time.time()
vehicle = B.vehicle_setup(); configs = B.configs_setup(vehicle)
analyses = B.analyses_setup(configs); mission = B.mission_setup(analyses)
missions = B.missions_setup(mission)
print("setup ok", round(time.time()-t0,1), flush=True)
results = missions.base_mission.evaluate()
print("evaluated", round(time.time()-t0,1), flush=True)

def walk(o, depth=0, maxd=3):
    if not hasattr(o, "keys"):
        try: return float(o)
        except Exception: return str(o)[:150]
    if depth >= maxd: return "<dict>"
    return {k: walk(o[k], depth+1, maxd) for k in o.keys()}

def mpd(mp):
    d = {}
    for k in ("max_takeoff","takeoff","max_fuel","operating_empty","max_payload","payload",
              "fuel","max_zero_fuel","max_landing","center_of_gravity","reference_area","min_payload"):
        val = getattr(mp, k, None)
        if isinstance(val, (int,float,np.floating)): d[k] = float(val)
        elif val is None: d[k] = None
        else: d[k] = str(val)[:80]
    return d

rec = {"wall_s": None, "mission_segments": [], "results_segments": []}
# mission 定义对象
for seg in getattr(mission, "segments", []):
    an = getattr(seg, "analyses", None)
    v = getattr(an, "vehicle", None) if an is not None else None
    if v is None:
        rec["mission_segments"].append({"tag": getattr(seg,"tag",None), "vehicle": None}); continue
    rec["mission_segments"].append({"tag": getattr(seg,"tag",None),
        "mass_properties": mpd(v.mass_properties),
        "weight_breakdown": walk(getattr(v.mass_properties,"weight_breakdown",None))})
# 结果对象
for seg in results.segments:
    an = getattr(seg, "analyses", None)
    v = getattr(an, "vehicle", None) if an is not None else None
    rec["results_segments"].append({"tag": seg.tag, "has_vehicle": v is not None,
        "mass_properties": mpd(v.mass_properties) if v is not None else None,
        "weight_breakdown": walk(getattr(v.mass_properties,"weight_breakdown",None)) if v is not None else None})
rec["wall_s"] = time.time()-t0
json.dump(rec, open(os.path.join(OUT,"weight_breakdown_auto.json"),"w",encoding="utf-8"), ensure_ascii=False, indent=2, default=str)
print("mission segs:", len(rec["mission_segments"]), "results segs:", len(rec["results_segments"]), flush=True)
if rec["mission_segments"] and rec["mission_segments"][0].get("mass_properties"):
    print("SEG0_MP", json.dumps(rec["mission_segments"][0]["mass_properties"], ensure_ascii=False), flush=True)
    print("SEG0_WB", json.dumps(rec["mission_segments"][0]["weight_breakdown"], ensure_ascii=False)[:1500], flush=True)
print("DONE", round(time.time()-t0,1), flush=True)
