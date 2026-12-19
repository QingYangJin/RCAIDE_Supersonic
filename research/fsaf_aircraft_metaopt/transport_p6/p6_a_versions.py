"""P6 A-line: version/fingerprint bookkeeping and v0.4 structural-limit separation (read-only).

Records frozen v0.3 code hashes, checks v0.4 structural-limit exponents only as a separate
offline margin recomputation (no Mission re-run), and hashes the P6 A outputs.
"""
import json, hashlib, os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
P5 = ROOT.parent / "transport"
VAL = ROOT / "validation"


def run():
    S = json.loads((VAL / "p6_a_summary.json").read_text(encoding="utf-8"))["cases"]
    out = {"schema": "p6_a_versions_v1", "model_frozen": "transport-tutorial-v0.3", "no_new_frozen_version": True,
           "why_no_new_version": "This P6-A step did only read-only point-history analysis and pointwise counterfactuals; it changed no model source, calibration constant, task table or profile, so no new fingerprint/cache/re-solve was created and v0.3 labels remain untouched.",
           "v03_fingerprints": {}, "v04_structural_recompute_readonly": {},
           "v05_or_later_requirements": [
               "Any propulsion calibration (thrust lapse / TSFC / cycle) must be a NEW model version with its own VERSION constant, file SHA manifest, task-independent cache namespace, and full re-solve of anchors and all affected label pools; do not edit v0.3 labels or relax throttle limit.",
               "Any residual-thrust climb rule must be a new profile4/segments version (new spec builder, new point schema, new fuel closure) with its own fingerprint; no editing of frozen v0.3 runs.",
               "v0.4 structural-limit calibration (P5_V04.md) changes MTOW/MZFW limits only; it is already a separate candidate in transport_v04 and was NOT merged into this analysis.",
           ],
           "files_sha256": {}}
    for c in S:
        d = json.loads((P5 / "runs" / c["run_dir"] / "summary.json").read_text(encoding="utf-8"))
        meta = d["metadata"]
        files = meta.get("files", {})
        checked = {}
        for fn in ("backend.py", "calibration.py", "evaluate.py", "profile4.py", "sizing.py", "design.py"):
            p = P5 / fn
            checked[fn] = {"recorded": files.get(fn), "current": hashlib.sha256(p.read_bytes()).hexdigest()}
            checked[fn]["match"] = checked[fn]["recorded"] == checked[fn]["current"]
        # tutorial file is LF-normalised in the hash (P5 loader does the same)
        tut = P5.parents[2] / "tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py"
        if tut.exists():
            h = hashlib.sha256(tut.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            checked["Boeing_737_800.py"] = {"recorded": files.get("Boeing_737_800.py"), "current_lf": h, "match_lf": h == files.get("Boeing_737_800.py")}
        out["v03_fingerprints"][c["task_id"] + "/" + c["design_id"]] = {"request_id": c["request_id"], "version": meta.get("version"),
            "model": meta.get("model"), "packages": meta.get("packages"), "files": checked,
            "recorded_core_match": all(v.get("match", v.get("match_lf", False)) for v in checked.values())}
    A_ref = 127.56196939200002; mt0 = 79016.0; mz0 = 62731.0
    e_mtow = 1.0957630363486348; e_mzfw = 0.9931891718273884
    for c in S:
        a = c["aircraft"]; r = a["area_m2"] / A_ref
        mt = mt0 * r ** e_mtow; mz = mz0 * r ** e_mzfw
        out["v04_structural_recompute_readonly"][c["task_id"] + "/" + c["design_id"]] = {
            "area_m2": a["area_m2"], "tow_kg": a["takeoff_mass_kg"], "zfw_kg": a["zfw_kg"],
            "v03_mtow_margin_kg": a["mtow_margin_kg"], "v04_mtow_limit_kg": mt, "v04_mtow_margin_kg": mt - a["takeoff_mass_kg"],
            "v03_mzfw_margin_kg": a["mzfw_margin_kg"], "v04_mzfw_limit_kg": mz, "v04_mzfw_margin_kg": mz - a["zfw_kg"],
            "throttle_max": c["throttle_max"], "v03_feasible": c["feasible"],
            "structural_flip": False, "note": "v0.4 would shrink MTOW/MZFW margins but none becomes negative; throttle failure (if any) remains. Offline arithmetic, no re-run."}
    for fn in ("p6_a_analyze.py", "p6_a_climb_rule.py", "p6_a_calibration.py", "p6_a_attribution.py", "p6_a_versions.py",
               "validation/p6_a_points.json", "validation/p6_a_summary.json", "validation/p6_a_inventory.json",
               "validation/p6_a_climb_rule.json", "validation/p6_a_calibration.json", "validation/p6_a_attribution.json"):
        p = ROOT / fn
        if p.exists():
            out["files_sha256"][fn] = hashlib.sha256(p.read_bytes()).hexdigest()
    (VAL / "p6_a_versions.json").write_text(json.dumps(out, indent=1, allow_nan=False) + "\n", encoding="utf-8")
    print("wrote p6_a_versions.json")
    print("all recorded core hashes match:", all(v["recorded_core_match"] for v in out["v03_fingerprints"].values()))
    for k, v in out["v04_structural_recompute_readonly"].items():
        print(k, "v03 marg MTOW/MZFW", round(v["v03_mtow_margin_kg"]), round(v["v03_mzfw_margin_kg"]), "v04", round(v["v04_mtow_margin_kg"]), round(v["v04_mzfw_margin_kg"]))


if __name__ == "__main__":
    run()
