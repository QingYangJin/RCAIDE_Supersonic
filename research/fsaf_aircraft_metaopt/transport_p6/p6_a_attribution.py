"""P6 A-line: attribution of the S4_14 peak-throttle deficit and boundary sensitivity (read-only derivation).

Reads validation/p6_a_summary.json + p6_a_points.json; writes validation/p6_a_attribution.json.
All quantities are arithmetic on frozen v0.3 point values; no model change, no relabel.
"""
import json, math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VAL = ROOT / "validation"
G = 9.80665


def main():
    S = json.loads((VAL / "p6_a_summary.json").read_text(encoding="utf-8"))["cases"]
    D = {d["task_id"] + "/" + d["design_id"]: d for d in json.loads((VAL / "p6_a_points.json").read_text(encoding="utf-8"))}
    out = {"schema": "p6_a_attribution_v1", "peak_points": {}, "counterfactual": {},
           "design_scaling": {}, "notes": []}
    for c in S:
        k = c["task_id"] + "/" + c["design_id"]
        d = D[k]
        seg = [p for p in d["points"] if p["tag"] == "climb_3"]
        p = max(seg, key=lambda q: q["throttle"])
        F = p["full_total_N"]; m = p["mass_kg"]; W = m * G; Dn = p["drag_N"]; a = p["tas_rate_ms2"]
        V = p["tas_ms"]; rc = p["climb_rate_ms"]
        climb = W * rc / V; acc = m * a
        rec = {"alt_m": p["alt_m"], "mach": p["mach"], "tas_ms": V, "mass_kg": m,
               "required_N": p["required_body_x_N"], "full_total_N": F, "full_per_engine_N": p["full_per_engine_N"][0],
               "margin_N": p["margin_N"], "throttle": p["throttle"], "thrust_deficit_N": F - p["required_body_x_N"],
               "thrust_deficit_share_of_required": (p["required_body_x_N"] - F) / p["required_body_x_N"],
               "thrust_deficit_share_of_full": (p["required_body_x_N"] - F) / F,
               "required_TW": p["required_body_x_N"] / W, "available_TW": F / W,
               "tw_deficit": p["required_body_x_N"] / W - F / W,
               "drag_N": Dn, "ld_ratio": p["ld_ratio"], "lift_N": p["lift_N"],
               "climb_rate_ms": rc, "climb_gradient": rc / V, "tas_rate_ms2": a,
               "climb_thrust_N": climb, "accel_thrust_N": acc, "drag_share": Dn / F,
               "climb_share": climb / F, "accel_share": acc / F,
               "shares_sum": (Dn + climb + acc) / F,
               "thrust_balance_residual_N": p["thrust_balance_residual_N"],
               "lapse_ratio_vs_static": F / c["aircraft"]["static_thrust_total_N"],
               "static_total_N": c["aircraft"]["static_thrust_total_N"],
               "static_per_engine_N": c["aircraft"]["static_thrust_per_engine_N"],
               "x15": c["x"]["x15"], "x1": c["x"]["x1"], "x2": c["x"]["x2"],
               "area_m2": c["aircraft"]["area_m2"], "tow_kg": c["aircraft"]["takeoff_mass_kg"],
               "oew_over_tow": c["aircraft"]["oew_kg"] / c["aircraft"]["takeoff_mass_kg"],
               "static_engine_per_area_N_m2": c["aircraft"]["engine_thrust_per_wing_area_N_m2"],
               "engine_per_tow_t_per_t": c["aircraft"]["static_thrust_total_N"] / c["aircraft"]["takeoff_mass_kg"] / G * 1000 / G,
               "tsfc_lb_lbf_h": p["tsfc_lb_lbf_h"], "fuel_flow_kg_s": p["fuel_flow_kg_s"]}
        # ---- counterfactual 1: what change would bring theta to 1 at this point holding all else fixed ----
        rec["to_theta_1"] = {
            "extra_full_thrust_needed_pct": 100 * (p["required_body_x_N"] / F - 1),
            "extra_full_thrust_needed_kN": (p["required_body_x_N"] - F) / 1000.0,
            "drag_reduction_needed_pct_of_drag": 100 * (p["required_body_x_N"] - F) / Dn if F < p["required_body_x_N"] else 0.0,
            "drag_reduction_needed_kN": max(0.0, (p["required_body_x_N"] - F) / 1000.0),
            "climb_rate_at_theta_1_ms": (F - Dn - acc) * V / W,
            "gradient_at_theta_1_pct": 100 * (F - Dn - acc) / W,
            "climb_rate_reduction_ms": rc - (F - Dn - acc) * V / W,
            "ld_ratio_needed_for_theta_1_drag_only": p["ld_ratio"] * Dn / (F - climb - acc),
            "extra_static_thrust_at_same_lapse_pct": 100 * (p["required_body_x_N"] / F - 1),
            "x15_needed_if_lapse_constant_approx": c["x"]["x15"] * (p["required_body_x_N"] / F),
            "lapse_ratio_needed_for_theta_1": c["x"]["x15"] * (F / c["aircraft"]["static_thrust_total_N"]) * (p["required_body_x_N"] / F),
        }
        out["peak_points"][k] = rec
    # ---- counterfactual 2: same-design across tasks (K027 in S4_14, S4_11, S4_07) ----
    ks = ["S4_14/K027", "S4_11/K027", "S4_07/K027"]
    same = {"design_x_equal": all(D[k]["design"] == D[ks[0]]["design"] for k in ks),
            "note": "Same 17D design vector x (x15=0.393432, x1=430.717, x2=11.902, ...); task tuple differs (alt/mach/payload/range), so TOW, area, engine size, OEW differ through sizing.",
            "rows": {}}
    for k in ks:
        r = out["peak_points"][k]
        same["rows"][k] = {"task": D[k]["task"], "tow_kg": r["tow_kg"], "area_m2": r["area_m2"],
            "static_total_N": r["static_total_N"], "static_per_engine_N": r["static_per_engine_N"],
            "throttle": r["throttle"],
            "required_TW": r["required_TW"], "available_TW": r["available_TW"], "lapse": r["lapse_ratio_vs_static"],
            "drag_share": r["drag_share"], "climb_share": r["climb_share"], "accel_share": r["accel_share"],
            "ld_ratio": r["ld_ratio"], "peak_alt_m": r["alt_m"], "peak_mach": r["mach"], "peak_mass_kg": r["mass_kg"],
            "burnt_kg": S[[q["task_id"] + "/" + q["design_id"] for q in S].index(k)]["burn_kg"]}
    a, b = out["peak_points"]["S4_14/K027"], out["peak_points"]["S4_11/K027"]
    same["S4_14_vs_S4_11"] = {"throttle_ratio": a["throttle"] / b["throttle"],
        "available_tw_ratio": a["available_TW"] / b["available_TW"], "required_tw_ratio": a["required_TW"] / b["required_TW"],
        "lapse_ratio": a["lapse_ratio_vs_static"] / b["lapse_ratio_vs_static"],
        "theta_share_delta": {"drag": a["drag_share"] - b["drag_share"], "climb": a["climb_share"] - b["climb_share"],
                              "accel": a["accel_share"] - b["accel_share"], "sum": a["throttle"] - b["throttle"]},
        "reading": "Same x15 (0.3934) and nearly identical required T/W (%.5f vs %.5f); available T/W is %.1f%% lower for S4_14 (%.5f vs %.5f) because the lapse ratio is %.4f vs %.4f at %.0f m vs %.0f m. The 0.9402 -> 1.1189 change is mostly high-altitude thrust lapse; drag share contributes %.3f and climb share %.3f of throttle." % (a["required_TW"], b["required_TW"], 100*(1-a["available_TW"]/b["available_TW"]), a["available_TW"], b["available_TW"], a["lapse_ratio_vs_static"], b["lapse_ratio_vs_static"], a["alt_m"], b["alt_m"], a["drag_share"]-b["drag_share"], a["climb_share"]-b["climb_share"])}
    a, b = out["peak_points"]["S4_14/K027"], out["peak_points"]["S4_07/K027"]
    same["S4_14_vs_S4_07"] = {"throttle_ratio": a["throttle"] / b["throttle"],
        "available_tw_ratio": a["available_TW"] / b["available_TW"], "required_tw_ratio": a["required_TW"] / b["required_TW"],
        "lapse_ratio": a["lapse_ratio_vs_static"] / b["lapse_ratio_vs_static"],
        "theta_share_delta": {"drag": a["drag_share"] - b["drag_share"], "climb": a["climb_share"] - b["climb_share"],
                              "accel": a["accel_share"] - b["accel_share"], "sum": a["throttle"] - b["throttle"]},
        "reading": "Same 17D design; S4_14 available T/W is %.1f%% lower (lapse %.4f vs %.4f) and required T/W is %.1f%% higher: L/D %.2f vs %.2f (drag share %.3f vs %.3f) and higher climb share (%.3f vs %.3f, V=%.1f vs %.1f m/s); accel share is lower (%.3f vs %.3f)." % (100*(1-a["available_TW"]/b["available_TW"]), a["lapse_ratio_vs_static"], b["lapse_ratio_vs_static"], 100*(a["required_TW"]/b["required_TW"]-1), a["ld_ratio"], b["ld_ratio"], a["drag_share"], b["drag_share"], a["climb_share"], b["climb_share"], a["tas_ms"], b["tas_ms"], a["accel_share"], b["accel_share"])}
    out["design_scaling"] = {"by_peak": {k: {"static_engine_kN": v["static_per_engine_N"] / 1000, "static_total_kN": v["static_total_N"] / 1000,
        "x15": v["x15"], "area_m2": v["area_m2"], "tow_kg": v["tow_kg"], "engine_per_area_N_m2": v["static_engine_per_area_N_m2"],
        "lapse": v["lapse_ratio_vs_static"]} for k, v in out["peak_points"].items()},
        "reading": "Engine size scales with TOW through x15*TOW*g, so the smaller S4_14 design has smaller absolute thrust (156.9 kN per engine vs 312.1 kN for same-x S4_07/K027) but the SAME static T/W (x15). Its peak deficit comes from thrust lapse at higher altitude and higher required T/W (lower L/D, higher climb share), not from a smaller x15 or a single/twin conversion error."}
    # ---- near-boundary relief table ----
    out["boundary_relief"] = {k: {"throttle": out["peak_points"][k]["throttle"],
        "deficit_kN": out["peak_points"][k]["thrust_deficit_N"] / 1000,
        "deficit_pct_of_required": 100 * out["peak_points"][k]["thrust_deficit_share_of_required"],
        "need_extra_full_pct": out["peak_points"][k]["to_theta_1"]["extra_full_thrust_needed_pct"],
        "rc_at_theta_1_ms": out["peak_points"][k]["to_theta_1"]["climb_rate_at_theta_1_ms"],
        "gradient_at_theta_1_pct": out["peak_points"][k]["to_theta_1"]["gradient_at_theta_1_pct"],
        "ld_needed_drag_only": out["peak_points"][k]["to_theta_1"]["ld_ratio_needed_for_theta_1_drag_only"],
        "x15_needed_if_lapse_const": out["peak_points"][k]["to_theta_1"]["x15_needed_if_lapse_constant_approx"],
        } for k in out["peak_points"] if not out["peak_points"][k]["throttle"] <= 1.0 or k in ("S4_11/D093", "S4_07/X093", "S4_14/L016", "S4_14/M018")}
    out["notes"] = [
        "All numbers are derived from frozen v0.3 point histories (p6_a_points.json); no new Mission/VLM calls were made for this file.",
        "Counterfactuals are fixed-point arithmetic (hold other quantities at their observed values), not re-solved trajectories.",
        "No model constant was changed; v0.3 labels are untouched.",
    ]
    (VAL / "p6_a_attribution.json").write_text(json.dumps(out, indent=1, allow_nan=False) + "\n", encoding="utf-8")
    print("wrote p6_a_attribution.json")
    for k, v in out["peak_points"].items():
        t = v["to_theta_1"]
        print("%-12s thr=%.5f reqTW=%.5f availTW=%.5f drag=%.3f climb=%.3f acc=%.3f L/D=%.2f needF+=%.2f%% rc@1=%.2f m/s (%.2f%%) L/Dneed=%.2f" % (
            k, v["throttle"], v["required_TW"], v["available_TW"], v["drag_share"], v["climb_share"], v["accel_share"],
            v["ld_ratio"], t["extra_full_thrust_needed_pct"], t["climb_rate_at_theta_1_ms"], t["gradient_at_theta_1_pct"],
            t["ld_ratio_needed_for_theta_1_drag_only"]))
    print(json.dumps(same["S4_14_vs_S4_11"], indent=0)); print(json.dumps(same["S4_14_vs_S4_07"], indent=0))


if __name__ == "__main__":
    main()