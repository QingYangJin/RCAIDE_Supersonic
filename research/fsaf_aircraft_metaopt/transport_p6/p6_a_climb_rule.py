"""P6 A-line: climb-rule counterfactual and calibration comparison on frozen v0.3 point histories.

Reads validation/p6_a_summary.json only. Re-implements the R-EXCESS rule equation from
P5 p5_a_climb_rule.py (same constants) and applies it to all eight P6 A cases.
This is a POINTWISE COUNTERFACTUAL on the fixed-profile state history, not a re-solved
RCAIDE Mission, not a new frozen model, and not a feasibility relabel.
"""
import json, math
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent
VAL = ROOT / "validation"
G = 9.80665
CLIMB = ["climb_1", "climb_2", "climb_3"]
CAP = 0.98
RCMAX = 10.0
GRADMIN = 0.024
MAX_TIME = 1800.0
TSFC_CONV = 3600.0 * 4.4482216152605 / 0.45359237


def rule(case, cap=CAP, rcmax=RCMAX, gradmin=GRADMIN, max_time=MAX_TIME):
    pts = case["points"]
    segs = {t: [p for p in pts if p["tag"] == t] for t in CLIMB}
    fixed_climb_time = 0.0; fixed_climb_km = 0.0; fixed_burn_climb = 0.0
    out = {"case": case["task_id"] + "/" + case["design_id"], "segments": {},
           "floor_violations": [], "cap_hits": 0, "rc_max_hits": 0, "theta_max": 0.0}
    t_new = 0.0; km_new = 0.0; fuel_new = 0.0; gradmin_obs = 1.0; min_rc = 1e9
    for tag in CLIMB:
        seg = segs[tag]
        h = np.array([p["alt_m"] for p in seg], float)
        tt = np.array([p["time_s"] for p in seg], float)
        v = np.array([p["tas_ms"] for p in seg], float)
        m = np.array([p["mass_kg"] for p in seg], float)
        d = np.array([p["drag_N"] for p in seg], float)
        f = np.array([p["full_total_N"] for p in seg], float)
        dvdh = (v[-1] - v[0]) / (h[-1] - h[0]) if h[-1] > h[0] else 0.0
        rc_reg = (cap * f - d) / (m * G / v + m * dvdh)
        rc_min = gradmin * v
        rc = np.minimum(rcmax, np.maximum(rc_min, rc_reg))
        theta = (d + (m * G / v + m * dvdh) * rc) / f
        out["theta_max"] = max(out["theta_max"], float(theta.max()))
        out["cap_hits"] += int(np.sum((rc_reg >= rc_min) & (rc_reg <= rcmax)))
        out["rc_max_hits"] += int(np.sum(rc >= rcmax))
        for i in range(len(seg)):
            if rc_reg[i] < rc_min[i] - 1e-12:
                out["floor_violations"].append({"tag": tag, "i": i, "rc_reg": float(rc_reg[i]),
                                                 "rc_min": float(rc_min[i]),
                                                 "gradient": float(rc_reg[i] / v[i])})
        dt = np.zeros(len(seg))
        for i in range(len(seg) - 1):
            dt[i] = 2.0 * (h[i + 1] - h[i]) / (rc[i] + rc[i + 1])
        dur_new = float(dt[:-1].sum())
        dkm = float(np.sum(0.5 * (v[:-1] + v[1:]) * dt[:-1]) / 1000.0)
        t_new += dur_new; km_new += dkm; gradmin_obs = min(gradmin_obs, float((rc / v).min())); min_rc = min(min_rc, float(rc.min()))
        tm = -np.diff(m) / np.diff(tt)
        fuel_new += float(np.sum(tm * dt[:-1]))
        fixed_climb_time += float(tt[-1] - tt[0])
        fixed_climb_km += float(next(s["distance_km"] for s in case["segment_summary"] if s["tag"] == tag))
        fixed_burn_climb += float(seg[0]["mass_kg"] - seg[-1]["mass_kg"])
        out["segments"][tag] = {"fixed_duration_s": float(tt[-1] - tt[0]), "rule_duration_s": dur_new,
            "fixed_km": float(next(s["distance_km"] for s in case["segment_summary"] if s["tag"] == tag)), "rule_km": dkm,
            "rc_min_ms": float(rc.min()), "rc_max_ms": float(rc.max()), "gradient_min": float((rc / v).min()),
            "theta_max_in_segment": float(theta.max()), "dv_dh": float(dvdh)}
    total_time_fixed = float(pts[-1]["time_s"]); total_km_fixed = float(sum(s["distance_km"] for s in case["segment_summary"]))
    out["fixed"] = {"climb_time_s": fixed_climb_time, "climb_km": fixed_climb_km, "total_time_s": total_time_fixed,
                    "total_km": total_km_fixed, "climb_burn_kg": fixed_burn_climb, "throttle_max": case["throttle_max"]}
    out["rule"] = {"throttle_cap": cap, "rc_max_ms": rcmax, "min_gradient": gradmin, "max_time_s": max_time,
                   "climb_time_s": t_new, "climb_km": km_new,
                   "total_time_s": total_time_fixed - fixed_climb_time + t_new,
                   "total_km": total_km_fixed - fixed_climb_km + km_new,
                   "min_gradient_observed": gradmin_obs, "min_rc_ms": min_rc,
                   "theta_max": out["theta_max"], "floor_pass": len(out["floor_violations"]) == 0,
                   "time_pass": t_new <= max_time,
                   "approx_climb_burn_kg": fuel_new,
                   "approx_burn_kg": case["burn_kg"] - fixed_burn_climb + fuel_new,
                   "pass": (len(out["floor_violations"]) == 0 and t_new <= max_time)}
    out["delta"] = {"climb_time_s": t_new - fixed_climb_time, "climb_km": km_new - fixed_climb_km,
                    "total_time_s": out["rule"]["total_time_s"] - total_time_fixed,
                    "total_km": out["rule"]["total_km"] - total_km_fixed}
    return out


def main():
    S = json.loads((VAL / "p6_a_summary.json").read_text(encoding="utf-8"))
    docs = json.loads((VAL / "p6_a_points.json").read_text(encoding="utf-8"))
    cases = []
    for doc in docs:
        base = {"task_id": doc["task_id"], "design_id": doc["design_id"], "role": doc["role"],
                "feasible": doc["feasible"], "failure_codes": doc["failure_codes"], "points": doc["points"],
                "segment_summary": doc["segment_summary"], "throttle_max": doc["segment_summary"][2]["throttle_max"],
                "burn_kg": doc["fuel_closure"]["iterations"][-1]["burn_kg"] if "burn_kg" in doc["fuel_closure"]["iterations"][-1] else doc["fuel_closure"]["iterations"][-1]["burn_kg"]}
        c = rule(base)
        c["baseline_feasible"] = doc["feasible"]
        cases.append(c)
        print("%s/%s base_feas=%s rule_pass=%s floor_viol=%d t=%.1f->%.1f s grad_min=%.2f%% theta_max=%.3f approxBurn=%.0f" % (
            doc["task_id"], doc["design_id"], doc["feasible"], c["rule"]["pass"], len(c["floor_violations"]),
            c["fixed"]["climb_time_s"], c["rule"]["climb_time_s"], c["rule"]["min_gradient_observed"] * 100,
            c["rule"]["theta_max"], c["rule"]["approx_burn_kg"]))
    scan = []
    for cap in (0.90, 0.95, 0.98, 0.99, 1.00):
        row = {"throttle_cap": cap, "cases": {}}
        for doc in docs:
            base = {"task_id": doc["task_id"], "design_id": doc["design_id"], "role": doc["role"],
                    "feasible": doc["feasible"], "failure_codes": doc["failure_codes"], "points": doc["points"],
                    "segment_summary": doc["segment_summary"], "throttle_max": doc["segment_summary"][2]["throttle_max"],
                    "burn_kg": doc["segment_summary"][0]["mass_start_kg"] - doc["segment_summary"][-1]["mass_end_kg"]}
            cc = rule(base, cap=cap)
            row["cases"][doc["task_id"] + "/" + doc["design_id"]] = {
                "floor_violations": len(cc["floor_violations"]), "min_gradient_observed": cc["rule"]["min_gradient_observed"],
                "climb_time_s": cc["rule"]["climb_time_s"], "climb_km": cc["rule"]["climb_km"],
                "approx_burn_kg": cc["rule"]["approx_burn_kg"], "pass": cc["rule"]["pass"]}
        scan.append(row)
        print("cap", cap, {k: (v["floor_violations"], round(v["min_gradient_observed"] * 100, 2), round(v["climb_time_s"], 1), v["pass"]) for k, v in row["cases"].items()})
    out = {"schema": "p6_a_climb_rule_v1",
           "scope": "PROPOSAL / pointwise counterfactual on frozen v0.3 fixed-profile state histories (8 cases); not a re-solved RCAIDE Mission, not a new frozen model, not a feasibility relabel",
           "rule_name": "R-EXCESS-0.98 (same constants as P5 p5_a_climb_rule.py)",
           "rule_definition": {"throttle_cap": CAP, "max_climb_rate_ms": RCMAX, "min_gradient": GRADMIN,
                              "max_total_climb_time_s": MAX_TIME,
                              "equation": "rc_i = clip((cap*F_full_i - D_i)/(m_i*g/V_i + m_i*dVdh_seg), gradmin*V_i, rcmax); theta_i=(D_i+(m_i*g/V_i+m_i*dVdh_seg)*rc_i)/F_full_i",
                              "acceleration_condition": "keep fixed-profile V(h); a=(dV/dh)*rc scales with achieved rc",
                              "minimum_climb_performance_basis": "2.4% gradient floor used uniformly as 2x the public two-engine OEI 1.2% lower bound (14 CFR 25.121); research screening assumption, no OEI model, not an airworthiness finding",
                              "max_time_basis": "1800 s total climb research guard to forbid buying throttle margin by climbing arbitrarily slowly",
                              "uniform": "same constants for all cases, no per-task tuning"},
           "fixed_profile": {"climb_1": [0, 3000, 125, 125, 10.0], "climb_2": [3000, 8000, 125, "190-ish", 7.0],
                             "climb_3": [8000, "cruise_alt", "190-ish", "cruise_tas", 6.0],
                             "source": "profile4.legs unchanged; climb_2 vc=min(190,125+0.85*(v-125)); climb_3 vc->v"},
           "cases": cases, "throttle_cap_scan": scan,
           "limits": [
               "drag and full-throttle thrust are taken at the fixed-profile V(h), alt, mass; not a new nonlinear trajectory",
               "no re-closure of fuel/mass/OEW/engine size; approximate burn uses fixed-profile point mass flow applied to new durations",
               "2.4% gradient, 1800 s, 0.98 cap are research assumptions, not airworthiness findings; no OEI, no field length",
               "cruise distance stays exactly cruise_range_km; total air range/time change and are reported separately",
               "passing the rule is a proposal-level screening result, NOT a v0.3 feasibility label; a new profile version + new fingerprint + full re-solve is required before any feasibility claim"
           ]}
    (VAL / "p6_a_climb_rule.json").write_text(json.dumps(out, indent=1, allow_nan=False) + "\n", encoding="utf-8")
    print("wrote p6_a_climb_rule.json")


if __name__ == "__main__":
    main()
