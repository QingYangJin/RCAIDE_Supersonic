"""P6 A-line: read-only recheck of frozen v0.3 point histories for S4_14/S4_11/S4_07 boundary cases.

Reads existing runs/*/summary.json + points.json (transport-tutorial-v0.3, same fingerprint as C line).
Recomputes derived per-point quantities (climb rate, gradient, lift, L/D, throttle decomposition, TSFC).
No model file, table, label or ledger is modified. Writes validation/p6_a_points.json,
p6_a_summary.json and p6_a_inventory.json.
"""
import json, math
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent
P5 = ROOT.parent / "transport"
RUNS = P5 / "runs"
VAL = ROOT / "validation"
G = 9.80665
TSFC_CONV = 3600.0 * 4.4482216152605 / 0.45359237  # kg/(N s) -> lb/(lbf h)
TAGS = ["climb_1", "climb_2", "climb_3", "cruise", "descent_1", "descent_2", "descent_3"]

CASES = [
    ("S4_14", "K027", "p5_16task_gap/S4_14_K027", "boundary_primary_fail"),
    ("S4_14", "L016", "p5_16task_s414/S4_14_L016", "boundary_nearest_L_fail"),
    ("S4_14", "M018", "p5_16task_s414_r2/S4_14_M018", "boundary_nearest_M_fail"),
    ("S4_11", "K027", "p5_16task_gap/S4_11_K027", "same_design_feasible_control"),
    ("S4_11", "D093", "p5_16task/S4_11_D093", "S4_11_boundary_fail_1.0004"),
    ("S4_07", "X093", "p5_a_s407_x093", "historical_boundary_fail_1.00137"),
    ("S4_07", "K001", "p5_b_r2/S4_07_K001", "normal_control_feasible"),
    ("S4_07", "K027", "p5_b_r2/S4_07_K027", "same_design_feasible_control_507"),
]


def rd(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def augment(pts, static_total):
    out = []
    for tag in TAGS:
        seg = [p for p in pts if p["tag"] == tag]
        alt = np.array([p["alt_m"] for p in seg], float)
        tim = np.array([p["time_s"] for p in seg], float)
        tas = np.array([p["tas_ms"] for p in seg], float)
        mass = np.array([p["mass_kg"] for p in seg], float)
        rc = np.gradient(alt, tim)
        mdot = -np.gradient(mass, tim)
        for i, p in enumerate(seg):
            q = dict(p)
            fpe = p["full_per_engine_N"]
            ft = float(sum(fpe)) if all(v is not None for v in fpe) else None
            m = p["mass_kg"]; a = p["tas_rate_ms2"]; drag = p["drag_N"]; req = p["required_body_x_N"]
            gam = math.asin(max(-1.0, min(1.0, rc[i] / tas[i])))
            q["climb_rate_ms"] = float(rc[i])
            q["climb_gradient"] = float(rc[i] / tas[i])
            q["gamma_deg"] = math.degrees(gam)
            q["lift_N"] = float(m * G * math.cos(gam))
            q["ld_ratio"] = float(q["lift_N"] / drag)
            q["required_per_engine_N"] = float(req / 2.0)
            q["full_total_N"] = ft
            q["margin_per_engine_N"] = float(p["margin_N"] / 2.0)
            q["thrust_balance_residual_N"] = float(req - drag - m * a - m * G * rc[i] / tas[i])
            q["thrust_lapse_ratio_vs_static"] = (ft / static_total) if (ft is not None and static_total) else None
            thr_N = p["throttle"] * ft if ft else None
            q["thrust_N"] = thr_N
            q["fuel_flow_kg_s"] = float(mdot[i])
            q["tsfc_lb_lbf_h"] = float(mdot[i] / thr_N * TSFC_CONV) if (thr_N and thr_N > 0) else None
            q["drag_share"] = float(drag / ft) if ft else None
            q["climb_share"] = float(m * G * rc[i] / tas[i] / ft) if ft else None
            q["accel_share"] = float(m * a / ft) if ft else None
            out.append(q)
    return out


def seg_summary(aug, seg_km):
    out = []
    for k, tag in enumerate(TAGS):
        seg = [p for p in aug if p["tag"] == tag]
        j = max(range(len(seg)), key=lambda i: seg[i]["throttle"])
        pk = seg[j]
        out.append({
            "tag": tag, "n": len(seg), "distance_km": float(seg_km[k]),
            "duration_s": float(seg[-1]["time_s"] - seg[0]["time_s"]),
            "alt_start_m": seg[0]["alt_m"], "alt_end_m": seg[-1]["alt_m"],
            "tas_start_ms": seg[0]["tas_ms"], "tas_end_ms": seg[-1]["tas_ms"],
            "mach_start": seg[0]["mach"], "mach_end": seg[-1]["mach"],
            "mass_start_kg": seg[0]["mass_kg"], "mass_end_kg": seg[-1]["mass_kg"],
            "burn_kg": float(seg[0]["mass_kg"] - seg[-1]["mass_kg"]),
            "throttle_min": min(p["throttle"] for p in seg),
            "throttle_max": pk["throttle"], "i_at_throttle_max": pk["i"],
            "required_N_at_peak": pk["required_body_x_N"],
            "full_total_N_at_peak": pk["full_total_N"],
            "full_per_engine_N_at_peak": pk["full_per_engine_N"],
            "required_per_engine_N_at_peak": pk["required_per_engine_N"],
            "margin_N_at_peak": pk["margin_N"], "margin_per_engine_N_at_peak": pk["margin_per_engine_N"],
            "peak_alt_m": pk["alt_m"], "peak_tas_ms": pk["tas_ms"], "peak_mach": pk["mach"],
            "peak_mass_kg": pk["mass_kg"], "peak_time_s": pk["time_s"],
            "peak_drag_N": pk["drag_N"], "peak_ld_ratio": pk["ld_ratio"],
            "peak_tas_rate_ms2": pk["tas_rate_ms2"], "peak_climb_rate_ms": pk["climb_rate_ms"],
            "peak_climb_gradient": pk["climb_gradient"],
            "peak_lapse_ratio_vs_static": pk["thrust_lapse_ratio_vs_static"],
            "peak_drag_share": pk["drag_share"], "peak_climb_share": pk["climb_share"],
            "peak_accel_share": pk["accel_share"], "peak_tsfc_lb_lbf_h": pk["tsfc_lb_lbf_h"],
            "required_N_max": max(p["required_body_x_N"] for p in seg),
            "full_total_N_min": min(p["full_total_N"] for p in seg if p["full_total_N"] is not None),
            "margin_N_min": min(p["margin_N"] for p in seg),
            "climb_rate_ms_min": min(p["climb_rate_ms"] for p in seg),
            "climb_gradient_min": min(p["climb_gradient"] for p in seg),
            "tas_rate_ms2_min": min(p["tas_rate_ms2"] for p in seg),
            "tas_rate_ms2_max": max(p["tas_rate_ms2"] for p in seg),
            "ld_ratio_min": min(p["ld_ratio"] for p in seg), "ld_ratio_max": max(p["ld_ratio"] for p in seg),
        })
    return out


def checks(aug, rec, last, segsum):
    req = np.array([p["required_body_x_N"] for p in aug], float)
    full = np.array([p["full_total_N"] for p in aug], float)
    thr = np.array([p["throttle"] for p in aug], float)
    marg = np.array([p["margin_N"] for p in aug], float)
    resid = np.array([p["thrust_balance_residual_N"] for p in aug], float)
    same = np.array([abs(p["full_per_engine_N"][0] - p["full_per_engine_N"][1]) for p in aug], float)
    climb_mask = np.array([p["tag"] in ("climb_1", "climb_2", "climb_3") for p in aug])
    imax = int(np.argmax(np.abs(resid)))
    return {
        "n_points": len(aug),
        "engine_symmetry_max_abs_N": float(same.max()),
        "throttle_equals_required_over_full_max_abs_err": float(np.max(np.abs(thr - req / full))),
        "margin_equals_full_minus_required_max_abs_err_N": float(np.max(np.abs(marg - (full - req)))),
        "thrust_balance_residual_max_abs_N": float(np.abs(resid).max()),
        "thrust_balance_residual_max_abs_N_at": aug[imax]["tag"] + " i=" + str(aug[imax]["i"]),
        "thrust_balance_residual_max_rel_all": float(np.max(np.abs(resid) / req)),
        "thrust_balance_residual_max_abs_N_climb": float(np.abs(resid[climb_mask]).max()),
        "thrust_balance_residual_max_rel_climb": float(np.max(np.abs(resid[climb_mask]) / req[climb_mask])),
        "time_nondecreasing": bool(np.all(np.diff([p["time_s"] for p in aug]) >= 0)),
        "mass_nonincreasing": bool(np.all(np.diff([p["mass_kg"] for p in aug]) <= 0)),
        "sum_segment_km": float(sum(s["distance_km"] for s in segsum)),
        "record_actual_km": last["actual_km"],
        "peak_matches_record": bool(abs(max(p["throttle"] for p in aug) - last["throttle_max"]) < 1e-12),
        "fuel_residual_kg": last["reserve_margin_kg"],
        "fuel_residual_tolerance_kg": max(5.0, 0.001 * last["burn_kg"]),
        "all_segments_converged": bool(all(last["segment_converged"])),
        "all_segments_16_points": bool(all(s["n"] == 16 for s in segsum)),
    }


def main():
    docs = []
    summary = {"schema": "p6_a_summary_v1", "model": "transport-tutorial-v0.3",
               "source": "P5 frozen v0.3 runs (read-only); no re-run of RCAIDE in this step",
               "cases": [], "notes": [] }
    for task_id, design_id, rel, role in CASES:
        d = rd(RUNS / rel / "summary.json")
        hist = rd(RUNS / rel / "points.json")
        rec = d["record"]; last = rec["history"][-1]; des = last["design"]; x = rec["x"]; task = rec["task"]
        static_total = des["static_N"]
        aug = augment(hist[-1], static_total)
        segsum = seg_summary(aug, last["segment_km"])
        iters = []
        for k, h in enumerate(rec["history"]):
            pk = d["peaks"][k]
            ft = float(sum(pk["full_per_engine_N"])) if pk["full_per_engine_N"] else None
            iters.append({"iteration": h["iteration"], "fuel_target_kg": h["fuel_target_kg"],
                          "burn_kg": h["burn_kg"], "reserve_kg": h["reserve_kg"],
                          "reserve_margin_kg": h["reserve_margin_kg"],
                          "residual_tolerance_kg": max(5.0, 0.001 * h["burn_kg"]),
                          "throttle_max": h["throttle_max"], "throttle_min": h["throttle_min"],
                          "takeoff_mass_kg": h["design"]["mass_kg"], "oew_kg": h["design"]["oew_kg"],
                          "oew_over_tow": h["design"]["oew_kg"] / h["design"]["mass_kg"],
                          "tank_margin_kg": h["tank_margin_kg"], "stall_ratio": h["stall_ratio"],
                          "peak_tag": pk["tag"], "peak_i": pk["i"], "peak_throttle": pk["throttle"],
                          "peak_margin_N": pk["margin_N"], "peak_required_N": pk["required_body_x_N"],
                          "peak_full_total_N": ft, "peak_full_per_engine_N": pk["full_per_engine_N"],
                          "peak_mass_kg": pk["mass_kg"], "peak_drag_N": pk["drag_N"],
                          "peak_alt_m": pk["alt_m"], "peak_mach": pk["mach"]})
        doc = {"schema": "p6_a_points_v1", "scope": "P6 A-line point-level recheck of frozen v0.3 runs; derived columns only, raw probe values unchanged",
               "model_version": rec["model_version"], "request_id": rec["request_id"],
               "task_id": task_id, "design_id": design_id, "role": role, "run_dir": rel,
               "outcome": rec["outcome"], "feasible": rec["feasible"], "failure_codes": rec["failure_codes"],
               "termination": rec["termination"], "n_mission_calls": rec["n_mission_calls"],
               "vlm_calls": rec["vlm_calls"], "wall_s": rec["wall_s"], "cache_hit": rec.get("cache_hit"),
               "billable": rec.get("billable"), "task": task, "design": x,
               "aircraft": {"takeoff_mass_kg": des["mass_kg"], "oew_kg": des["oew_kg"],
                            "payload_kg": task["payload_kg"], "fuel_target_kg": h["fuel_target_kg"],
                            "area_m2": des["area_m2"], "span_m": des["span_m"], "mac_m": des["mac_m"],
                            "aspect_ratio": des["span_m"] ** 2 / des["area_m2"],
                            "fuselage_m": des["fuselage_m"], "diameter_m": des["diameter_m"],
                            "htail_m2": des["htail_m2"], "vtail_m2": des["vtail_m2"],
                            "static_thrust_total_N": static_total, "static_thrust_per_engine_N": des["engine_N"],
                            "engine_thrust_per_wing_area_N_m2": des["engine_N"] / des["area_m2"],
                            "mtow_limit_kg": last.get("mtow_limit_kg"), "mzfw_limit_kg": last.get("mzfw_limit_kg"),
                            "mtow_margin_kg": last.get("mtow_margin_kg"), "mzfw_margin_kg": last.get("mzfw_margin_kg"),
                            "zfw_kg": last.get("zfw_kg"), "tank_capacity_kg": last["capacity_kg"],
                            "tank_margin_kg": last["tank_margin_kg"], "stall_ratio": last["stall_ratio"],
                            "min_thrust_N": last["min_thrust_N"]},
               "fuel_closure": {"accepted_iteration": len(rec["history"]),
                                "accepted_residual_kg": last["reserve_margin_kg"],
                                "residual_tolerance_kg": max(5.0, 0.001 * last["burn_kg"]),
                                "iterations": iters},
               "segment_summary": segsum, "points": aug, "checks": checks(aug, rec, last, segsum)}
        docs.append(doc)
        summary["cases"].append({"task_id": task_id, "design_id": design_id, "role": role,
            "run_dir": rel, "request_id": rec["request_id"], "feasible": rec["feasible"],
            "failure_codes": rec["failure_codes"], "termination": rec["termination"],
            "n_iterations": len(rec["history"]), "burn_kg": last["burn_kg"],
            "throttle_max": last["throttle_max"], "throttle_min": last["throttle_min"],
            "peak_tag": [s for s in segsum if s["i_at_throttle_max"] == max(range(16), key=lambda i: [p for p in aug if p["tag"] == s["tag"]][i]["throttle"]) and s["throttle_max"] == last["throttle_max"]][0]["tag"],
            "takeoff_mass_kg": des["mass_kg"], "oew_kg": des["oew_kg"], "payload_kg": task["payload_kg"],
            "fuel_target_kg": h["fuel_target_kg"], "reserve_margin_kg": last["reserve_margin_kg"],
            "task": task, "x": x, "aircraft": doc["aircraft"], "iters": iters,
            "segment_summary": segsum})
        print("%s/%s role=%s feasible=%s thr=%.6f burn=%.1f TOW=%.1f peak=%s i=%d req=%.1f full=%.1f margin=%.1f" % (
            task_id, design_id, role, rec["feasible"], last["throttle_max"], last["burn_kg"], des["mass_kg"],
            summary["cases"][-1]["peak_tag"], max(range(16), key=lambda i: [p for p in aug if p["tag"] == summary["cases"][-1]["peak_tag"]][i]["throttle"]),
            summary["cases"][-1]["segment_summary"][2]["required_N_at_peak"], summary["cases"][-1]["segment_summary"][2]["full_total_N_at_peak"], summary["cases"][-1]["segment_summary"][2]["margin_N_at_peak"]))
    (VAL / "p6_a_points.json").write_text(json.dumps(docs, allow_nan=False) + "\n", encoding="utf-8")
    summary["definitions"] = {
        "climb_rate_ms": "np.gradient(alt_m, time_s) within each segment",
        "climb_gradient": "climb_rate / TAS",
        "ld_ratio": "lift_N / drag_N with lift_N = m g cos(gamma), gamma = asin(rc/TAS)",
        "drag_share/climb_share/accel_share": "drag_N/full_total_N, (m g rc/TAS)/full_total_N, (m tas_rate)/full_total_N at the same point; their sum ~= throttle (see residual)",
        "thrust_lapse_ratio_vs_static": "full_total_N at the point / sea-level static total (x15*TOW*g)",
        "tsfc_lb_lbf_h": "(-dm/dt)/(throttle*full_total_N)*35297.5; central gradient inside each segment; pointwise diagnostic only",
        "thrust_balance_residual_N": "required - drag - m*tas_rate - m*g*rc/TAS (RCAIDE closure check)",
        "required_per_engine_N/full_per_engine_N": "total/2; both engines identical in the point history (checks.engine_symmetry_max_abs_N)",
    }
    (VAL / "p6_a_summary.json").write_text(json.dumps(summary, indent=1, allow_nan=False) + "\n", encoding="utf-8")

    inv = {"schema": "p6_a_inventory_v1", "model": "transport-tutorial-v0.3",
           "note": "All S4_14 (147) and S4_11 (83) v0.3 records found under runs/p5_16task*; feasibility copied from summary.json, no relabeling.",
           "S4_14": [], "S4_11": []}
    for task in ("S4_14", "S4_11"):
        for sub in ("p5_16task", "p5_16task_gap", "p5_16task_s414", "p5_16task_s414_r2"):
            for p in sorted((RUNS / sub).glob(task + "_*/summary.json")):
                s = rd(p); r = s["record"]; h = r["history"][-1]
                inv[task].append({"design": r["x"] and p.parent.name.split("_")[-1], "run_dir": sub + "/" + p.parent.name,
                    "request_id": r["request_id"], "feasible": r["feasible"], "failure_codes": r["failure_codes"],
                    "throttle_max": h["throttle_max"], "burn_kg": h["burn_kg"], "takeoff_mass_kg": h["design"]["mass_kg"],
                    "n_iterations": len(r["history"]), "x15": r["x"]["x15"], "x1": r["x"]["x1"]})
        inv[task].sort(key=lambda q: q["throttle_max"])
    (VAL / "p6_a_inventory.json").write_text(json.dumps(inv, indent=1, allow_nan=False) + "\n", encoding="utf-8")
    print("wrote p6_a_points.json, p6_a_summary.json, p6_a_inventory.json")


if __name__ == "__main__":
    main()