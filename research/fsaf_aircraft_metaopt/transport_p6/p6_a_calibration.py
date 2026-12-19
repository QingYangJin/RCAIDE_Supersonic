"""P6 A-line: public-anchor comparison for thrust lapse and fuel consumption (v0.3 point histories).

Derives model-side diagnostics from validation/p6_a_points.json and compares them with a small
set of traceable public references (URLs recorded). Does not change any model constant.
"""
import json
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent
VAL = ROOT / "validation"
G = 9.80665
TSFC_CONV = 3600.0 * 4.4482216152605 / 0.45359237

SOURCES = [
    {"id": "CFM56_WIKI", "url": "https://en.wikipedia.org/wiki/CFM_International_CFM56",
     "used": "CFM56-7B family rated thrust 19,500-27,300 lbf (86.7-121.4 kN); bypass ratio 5.1-5.5; OPR 32.8:1 (CFM56-7B26 class)"},
    {"id": "SKYBRARY_B738", "url": "https://skybrary.aero/aircraft/b738",
     "used": "737-800: 2 x CFM56-7B rated 117 kN (26,300 lbf class), span 34.32 m, length 39.50 m"},
    {"id": "ICAO_DOC9889", "url": "https://www.icao.int/sites/default/files/2025-04/9889_cons_en.pdf",
     "used": "ICAO EEDB fuel-flow convention: CFM56-7B26 3CM033 max-rated fuel flow 1.388 kg/s (from EEDB), 90% power fuel flow 1.853 kg/s early in the extracted text (value inconsistent/OCR-like -> treated as ORDER-OF-MAGNITUDE ONLY)"},
    {"id": "WIKI_737NG", "url": "https://en.wikipedia.org/wiki/Boeing_737_Next_Generation",
     "used": "737-800 long-range cruise: 4,440 lb (2,010 kg) fuel per hour at Mach 0.785, FL410; 4,620-4,752 lb/h at other typical cruise conditions"},
    {"id": "FLYAWAY_737", "url": "https://flyawaysimulation.com/ask/answers/boeing-737-fuel-consumption-per-hour/",
     "used": "737-800 steady cruise ~850 US gal/h ~= 2,580 kg/h (secondary/crowd reference; consistent with Wikipedia 2,010-2,155 kg/h)"},
    {"id": "AIRINVEST_738", "url": "https://aircraftinvestigation.info/airplanes/Boeing_737-800.html",
     "used": "737-800 econ cruise fuel consumption ~2,540 kg/h (secondary)"},
    {"id": "ACAR_2026", "url": "https://arc.aiaa.org/doi/10.2514/1.C038340",
     "used": "public survey: CFM56-7B on 737-800 cruise TSFC 0.667 lb/(lbf h); paper-style KPP survey, secondary citation"},
    {"id": "IBA_EVB_2018", "url": "https://www.scribd.com/document/929996967/2018-Engine-Values-Book-EVB-2018-IBA",
     "used": "CFM56-7B26 26,300 lbf, typical SFC 0.603 lb/lb/h for CFM56-7B26; another CFM56-7B variant quoted 0.567 lb/lb/h cruise (secondary; snippet only)"},
    {"id": "ECFR_25121", "url": "https://www.ecfr.gov/current/title-14/chapter-I/subchapter-C/part-25/subpart-B/subject-group-ECFR14f0e2fcc647a42/section-25.121",
     "used": "14 CFR 25.121 one-engine-inoperative climb gradient 1.2% for two-engine aeroplanes (public basis for the 2.4% AEO research floor)"},
    {"id": "NASA_TM_20210016661", "url": "https://ntrs.nasa.gov/api/citations/20210016661/downloads/TM-20210016661.pdf",
     "used": "qualitative: high bypass turbofan thrust lapse with altitude; no tabulated deck for CFM56 class extracted"},
]

MODEL_ASSUMPTIONS = {
    "model_version": "transport-tutorial-v0.3 (transport-tutorial-v0.3 frozen; TIT 1500 K; tutorial 1.6 m nacelle)",
    "static_thrust_definition": "sea-level static total = x15 * TOW * g; per engine = /2 (both engines identical)",
    "full_throttle_available_definition": "FD2 pointwise reconstruction full_per_engine_N = thrust_by_engine/throttle_by_engine summed over two engines; theta = required/full",
    "tsfc_definition": "pointwise (-dm/dt)/(throttle*F_full); central difference inside each segment; converted with 35297.5 -> lb/(lbf h)",
    "cruise_fuel_flow_definition": "mean(-dm/dt) over cruise segment, kg/s and kg/h",
}


def main():
    docs = json.loads((VAL / "p6_a_points.json").read_text(encoding="utf-8"))
    out = {"schema": "p6_a_calibration_v1", "scope": "audit/comparison only; no model constant changed; read-only public anchors",
           "sources": SOURCES, "model_assumptions": MODEL_ASSUMPTIONS, "queries_used": 23,
           "cases": {}, "model_ranges": {}, "anchors": {}, "missing_independent_data": []}
    tsfc_by = {k: [] for k in ("climb_1", "climb_2", "climb_3", "cruise", "descent_1", "descent_2", "descent_3")}
    lapse_by = {"climb_1": [], "climb_2": [], "climb_3": [], "cruise": []}
    mdot_cruise = []
    for d in docs:
        key = d["task_id"] + "/" + d["design_id"]
        pts = d["points"]
        per = {}
        for tag in tsfc_by:
            seg = [p for p in pts if p["tag"] == tag]
            vals = [p["tsfc_lb_lbf_h"] for p in seg if p["tsfc_lb_lbf_h"] and p["throttle"] > 0.03]
            if vals:
                med = float(np.median(vals))
                per[tag] = {"tsfc_lb_lbf_h_median": med, "n": len(vals),
                            "min": float(np.min(vals)), "max": float(np.max(vals))}
                tsfc_by[tag].append(med)
        # lapse at selected stations vs static total
        st = d["aircraft"]["static_thrust_total_N"]
        lapse_pts = {}
        for p in pts:
            if p["tag"] in lapse_by and p["i"] in (0, 5, 10, 15):
                lapse_pts[p["tag"] + "_i%d" % p["i"]] = {
                    "alt_m": p["alt_m"], "mach": p["mach"], "full_total_kN": p["full_total_N"] / 1000.0,
                    "lapse_vs_static": p["full_total_N"] / st, "throttle": p["throttle"]}
        cpk = [p for p in pts if p["tag"] == "cruise"][0]
        cseg = next(s for s in d["segment_summary"] if s["tag"] == "cruise")
        cmdot = cseg["burn_kg"] / cseg["duration_s"]
        mdot_cruise.append(cmdot)
        cplan = [p for p in pts if p["tag"] == "climb_3" and p["i"] == 15][0]
        out["cases"][key] = {"role": d["role"], "feasible": d["feasible"], "throttle_max": cseg["throttle_max"],
            "static_total_kN": st / 1000.0, "static_per_engine_kN": d["aircraft"]["static_thrust_per_engine_N"] / 1000.0,
            "cruise": {"alt_m": cpk["alt_m"], "mach": cpk["mach"], "full_total_kN": cpk["full_total_N"] / 1000.0,
                       "lapse_vs_static": cpk["full_total_N"] / st, "mdot_kg_s": cmdot, "mdot_kg_h": cmdot * 3600.0,
                       "cruise_burn_kg": cseg["burn_kg"], "cruise_duration_s": cseg["duration_s"],
                       "throttle_cruise": cpk["throttle"], "tsfc_lb_lbf_h": per["cruise"]["tsfc_lb_lbf_h_median"] if "cruise" in per else None,
                       "specific_range_km_per_kg": cseg["distance_km"] / cseg["burn_kg"]},
            "climb3_end": {"alt_m": cplan["alt_m"], "mach": cplan["mach"], "full_total_kN": cplan["full_total_N"] / 1000.0,
                           "lapse_vs_static": cplan["full_total_N"] / st, "throttle": cplan["throttle"],
                           "tsfc_lb_lbf_h": cplan["tsfc_lb_lbf_h"]},
            "tsfc_by_phase": per, "lapse_points": lapse_pts,
            "burn_by_phase_kg": {s["tag"]: s["burn_kg"] for s in d["segment_summary"]},
            "total_burn_kg": cseg["burn_kg"]}
    out["model_ranges"] = {
        "tsfc_by_phase_lb_lbf_h": {k: {"min": float(np.min(v)) if v else None, "median": float(np.median(v)) if v else None,
                                        "max": float(np.max(v)) if v else None, "n_cases": len(v)} for k, v in tsfc_by.items()},
        "cruise_mdot_kg_h": {"min": float(np.min(mdot_cruise)) * 3600, "max": float(np.max(mdot_cruise)) * 3600,
                             "median": float(np.median(mdot_cruise)) * 3600},
        "cruise_lapse_vs_static": {"min": float(min(c["cruise"]["lapse_vs_static"] for c in out["cases"].values())),
                                    "max": float(max(c["cruise"]["lapse_vs_static"] for c in out["cases"].values()))},
        "climb3_end_lapse_vs_static": {"min": float(min(c["climb3_end"]["lapse_vs_static"] for c in out["cases"].values())),
                                        "max": float(max(c["climb3_end"]["lapse_vs_static"] for c in out["cases"].values()))},
    }
    # --- anchors: only same-quantity comparisons are labelled "residual"; the rest are order-of-magnitude ---
    ctrl = out["cases"]["S4_07/K001"]
    a1_like = out["cases"].get("S4_07/K027")
    out["anchors"] = {
        "engine_static_thrust": {
            "kind": "same quantity (rated static thrust, sea-level)",
            "public": "CFM56-7B family 86.7-121.4 kN (19,500-27,300 lbf); 737-800 2 x 117 kN class",
            "model_examples": {"S4_07/K001 (x15=0.3964) per engine kN": ctrl["static_per_engine_kN"],
                               "S4_14/L016 (x15=0.40) per engine kN": out["cases"]["S4_14/L016"]["static_per_engine_kN"],
                               "S4_14/K027 (x15=0.3934) per engine kN": out["cases"]["S4_14/K027"]["static_per_engine_kN"]},
            "residual": "model engines are 158-164 kN class (S4_14) and 312-334 kN class (S4_07) - i.e. 35-50% above the largest CFM56-7B rating; design x15 is a free variable up to 0.40, not a CFM56-7B reproduction. For 737-800-class anchors (P5 A1: 119.64 kN) residual was +2.3% vs 117 kN. High static thrust here is a DESIGN choice, not a calibration error."
        },
        "high_altitude_thrust_lapse": {
            "kind": "NO INDEPENDENT PUBLIC DECK - model-only; no residual computed",
            "model": "full-throttle available thrust at cruise = %.1f-%.1f%% of sea-level static; climb_3 end = %.1f-%.1f%%" % (
                100 * out["model_ranges"]["cruise_lapse_vs_static"]["min"], 100 * out["model_ranges"]["cruise_lapse_vs_static"]["max"],
                100 * out["model_ranges"]["climb3_end_lapse_vs_static"]["min"], 100 * out["model_ranges"]["climb3_end_lapse_vs_static"]["max"]),
            "missing": "no public CFM56-class thrust-vs-Mach-vs-altitude deck was extracted; publicly quoted lapse values vary strongly with engine sizing/throttle setting. Therefore the 0.178-0.212 cruise and 0.197-0.212 climb-end lapse is NOT validated by an independent anchor."
        },
        "cruise_tsfc": {
            "kind": "same quantity (cruise TSFC), secondary sources only",
            "model_median_lb_lbf_h": out["model_ranges"]["tsfc_by_phase_lb_lbf_h"]["cruise"]["median"],
            "public": "0.667 lb/(lbf h) (Acar 2026 survey for CFM56-7B on 737-800); 0.603 lb/lb/h for CFM56-7B26 and 0.567 lb/h/lb for another 7B variant (IBA EVB 2018 snippet); order 0.55-0.67",
            "residual": "model cruise median %.3f vs 0.667 -> %.1f%%; vs 0.603 -> %.1f%%; vs 0.567 -> %.1f%%" % (
                out["model_ranges"]["tsfc_by_phase_lb_lbf_h"]["cruise"]["median"],
                100 * (out["model_ranges"]["tsfc_by_phase_lb_lbf_h"]["cruise"]["median"] / 0.667 - 1),
                100 * (out["model_ranges"]["tsfc_by_phase_lb_lbf_h"]["cruise"]["median"] / 0.603 - 1),
                100 * (out["model_ranges"]["tsfc_by_phase_lb_lbf_h"]["cruise"]["median"] / 0.567 - 1))
        },
        "cruise_fuel_flow": {
            "kind": "same quantity but different aircraft size/mission -> order-of-magnitude check only, NOT a calibration residual",
            "model_kg_h": out["model_ranges"]["cruise_mdot_kg_h"],
            "public_737_800_kg_h": "2,010 kg/h at Mach 0.785 FL410 (Wikipedia 737NG); 2,155-2,580 kg/h at other cruise conditions (Wikipedia/FLYAWAY); ~2,540 kg/h (aircraftinvestigation)",
            "residual": "S4_14 (81-83 t, 12,895 m, Mach 0.640): cruise flow 2,059 / 1,990 / 1,967 kg/h for K027/L016/M018 = +2.4% / -1.0% / -2.1% vs 2,010 kg/h (737-800 at Mach 0.785, FL410) - same order. S4_07 (162-172 t, 12,428 m, Mach 0.737): 4,185 / 4,107 / 3,944 kg/h = about 2x the 737-800 figure, roughly in proportion to its ~2.2x TOW. S4_11 (67-69 t, 11,743 m, Mach 0.609): 1,853 / 1,558 kg/h. These are different designs and missions; the comparison only shows the model fuel flow is in the right order of magnitude, not a validated residual."
        },
        "icao_eedb_max_fuel_flow": {
            "kind": "different conditions (sea-level static certification points, not cruise)",
            "public": "1.388 kg/s (4,997 kg/h) at 100% max rated thrust for CFM56-7B26 (ICAO Doc 9889 example, from EEDB); the same extract gives 1.853 kg/s at 90% which is inconsistent with the max-rated value -> source text could not be independently verified here",
            "residual": "not comparable: EEDB is sea-level static certification; model cruise flow is at 11.7-12.9 km. Ratio check only: model cruise flow is %.0f-%.0f kg/h = %.1f-%.1f times less than 4,997 kg/h, consistent with cruise thrust being ~18-21%% of static." % (
                out["model_ranges"]["cruise_mdot_kg_h"]["min"], out["model_ranges"]["cruise_mdot_kg_h"]["max"],
                4997 / out["model_ranges"]["cruise_mdot_kg_h"]["max"], 4997 / out["model_ranges"]["cruise_mdot_kg_h"]["min"])
        },
    }
    out["missing_independent_data"] = [
        "No public high-altitude, part-throttle thrust deck (thrust and TSFC at 8-13 km, Mach 0.60-0.74, 50-100% throttle) for CFM56-7B or any comparable engine was obtained. The v0.3 high-altitude full-throttle thrust is a model reconstruction only; residual is UNKNOWN.",
        "No public cruise TSFC table by Mach/altitude for the exact engine; only single-point or variant values (0.567-0.667 lb/lbf/h) from secondary sources.",
        "ICAO EEDB values are sea-level static certifications; they cannot validate cruise fuel flow or high-altitude thrust.",
        "No independent structural, aerodynamic, or propulsion data were used here; v0.4 structural-limit change is a separate item (P5_V04) and is NOT part of this propulsion calibration.",
        "Public fuel-flow figures are for the 737-800 weight class; S4_11/S4_14 are 67-83 t designs (payload 9.6-17 t, 3,542-6,046 km) and have no like-for-like public reference at their weight/range.",
    ]
    (VAL / "p6_a_calibration.json").write_text(json.dumps(out, indent=1, allow_nan=False) + "\n", encoding="utf-8")
    print("wrote p6_a_calibration.json")
    print("TSFC medians:", {k: round(v["median"], 4) if v["median"] else None for k, v in out["model_ranges"]["tsfc_by_phase_lb_lbf_h"].items()})
    print("cruise mdot kg/h range", out["model_ranges"]["cruise_mdot_kg_h"])
    print("lapse", out["model_ranges"]["cruise_lapse_vs_static"], out["model_ranges"]["climb3_end_lapse_vs_static"])
    print(out["anchors"]["cruise_tsfc"]["residual"])
    print(out["anchors"]["cruise_fuel_flow"]["residual"])
    print(out["anchors"]["icao_eedb_max_fuel_flow"]["residual"])


if __name__ == "__main__":
    main()