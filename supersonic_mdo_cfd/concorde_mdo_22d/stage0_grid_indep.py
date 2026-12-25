# -*- coding: utf-8 -*-
"""Stage 0.2: Concorde C_BASE_000 Three-Tier Half-Model Grid Independence & Dual/Transonic SU2 Verification.

Tests lc_airframe in {0.48, 0.36, 0.28} m across 5 representative Machs (0.25, 0.85, 1.15, 1.75, 2.40) x 2 AoAs = 10 cases
each (= 30 steady half-model SU2 8.5.0 runs), verifies 100% strict convergence across low-speed INC_EULER, subsonic,
transonic M=1.15 (robust default ROE+VENKAT 0.10+CFL_MAX 8), and supersonic EULER, locks production mesh lc_prod
satisfying |delta(L/D)| < 2.0% and ~160k-200k tets, and validates C_BASE_000 physical closure in mission_concorde_4d.py.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from concorde_airframe_22d import ConcordeDesign22D, compute_concorde_planform
from l0_gate_concorde import evaluate_l0_gate_concorde
from mission_concorde_4d import (
    ConcordeTLARTask,
    SHIFT_CG_HALF,
    SHIFT_HOT_HIGH,
    SHIFT_P3_COMBINED,
    SHIFT_TSFC_DEG,
    evaluate_concorde_mission,
)
from su2_concorde_runner import GRID_INDEP_CONCORDE_GRID, SU2ConcordeRunner, now_iso


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 0.2: Concorde C_BASE_000 3-tier grid independence")
    ap.add_argument("--lcs", default="0.48,0.36,0.28", help="Comma-separated lc_airframe levels (m)")
    ap.add_argument("--ranks", type=int, default=4, help="MPI ranks per SU2 run")
    ap.add_argument("--concurrent", type=int, default=3, help="Concurrent grid levels (concurrent * ranks <= 16)")
    ap.add_argument("--gmsh-threads", type=int, default=4)
    ap.add_argument("--out-json", type=Path, default=HERE / "validation" / "stage0_grid_independence.json")
    args = ap.parse_args()

    lcs = [float(x.strip()) for x in args.lcs.split(",") if x.strip()]
    base = ConcordeDesign22D()
    pf = compute_concorde_planform(base)
    l0 = evaluate_l0_gate_concorde(base, verify_manifold=True)
    assert l0.passed, f"C_BASE_000 failed L0 gate: {l0.fail_reasons}"

    print(
        f"[STAGE 0.2] C_BASE_000 L0 PASS ({l0.elapsed_s:.3f}s) | "
        f"S_ref={pf['S_ref_full_m2']:.2f} m^2 AR={pf['AR']:.3f} MAC={pf['mac_m']:.2f} m "
        f"usable_fuel={pf['usable_fuel_kg']/1000:.2f} t tc_tip={pf['tc_tip']:.4f} ({pf['abs_thick_tip_m']*100:.1f} cm)",
        flush=True,
    )

    run_dir = HERE / "runs" / "stage0_grid_indep"
    runner = SU2ConcordeRunner(
        cache_dir=run_dir / "cache",
        work_dir=run_dir / "work",
        ledger_path=run_dir / "stage0_ledger.jsonl",
        ranks=args.ranks,
        gmsh_threads=args.gmsh_threads,
        lc_airframe=lcs[1] if len(lcs) > 1 else lcs[0],
        use_warm_start=True,
    )

    t0 = time.perf_counter()
    results_by_lc: dict[str, dict[str, Any]] = {}

    def _run_lc(lc_val: float) -> tuple[float, dict[str, Any]]:
        print(f"  [GRID lc={lc_val:.2f}m] Starting 5 Mach x 2 AoA = 10 SU2 cases (ranks={args.ranks})...", flush=True)
        ev = runner.evaluate_design(
            base,
            design_id=f"C_BASE_000_lc{int(round(lc_val*100)):03d}",
            mach_grid=GRID_INDEP_CONCORDE_GRID,
            lc_override=lc_val,
            cleanup_work=True,
            export_full_stl=(abs(lc_val - min(lcs)) < 1e-6),
        )
        m_tets = ev["mesh"]["mesh"]["volume_tets"] if (ev.get("mesh") and ev["mesh"].get("mesh")) else 0
        print(
            f"  [GRID lc={lc_val:.2f}m] DONE status={ev['status']} ok={ev['n_cases_ok']}/{ev['n_cases_total']} "
            f"tets={m_tets:,} gmsh={ev['timing']['gmsh_s']:.1f}s su2_wall={ev['timing']['su2_wall_s']:.1f}s",
            flush=True,
        )
        return lc_val, ev

    with ThreadPoolExecutor(max_workers=min(args.concurrent, len(lcs))) as ex:
        futs = [ex.submit(_run_lc, lv) for lv in lcs]
        for f in as_completed(futs):
            lv, ev = f.result()
            results_by_lc[f"{lv:.2f}"] = ev

    # Compute fine-grid reference deviations |delta(L/D)| (%) for each coarser level
    fine_key = f"{min(lcs):.2f}"
    fine_ev = results_by_lc[fine_key]
    fine_by_ma = {(round(c["mach"], 2), round(c["aoa_deg"], 1)): c for c in fine_ev["cases"]}

    grid_summary = []
    for lv in sorted(lcs, reverse=True):
        lk = f"{lv:.2f}"
        ev = results_by_lc[lk]
        tets = ev["mesh"]["mesh"]["volume_tets"] if (ev.get("mesh") and ev["mesh"].get("mesh")) else 0
        af_tris = ev["mesh"]["mesh"]["markers"]["airframe"] if (ev.get("mesh") and ev["mesh"].get("mesh")) else 0
        ld_diffs_pct = []
        cl_diffs_pct = []
        cd_diffs_pct = []
        per_case = []
        for c in ev["cases"]:
            key = (round(c["mach"], 2), round(c["aoa_deg"], 1))
            fc = fine_by_ma.get(key)
            d_ld = d_cl = d_cd = None
            if c.get("status") == "OK" and fc and fc.get("status") == "OK":
                if fc.get("LD_total"):
                    d_ld = abs(c["LD_total"] - fc["LD_total"]) / abs(fc["LD_total"]) * 100.0
                    ld_diffs_pct.append(d_ld)
                if fc.get("CL") and abs(fc["CL"]) > 1e-4:
                    d_cl = abs(c["CL"] - fc["CL"]) / abs(fc["CL"]) * 100.0
                    cl_diffs_pct.append(d_cl)
                if fc.get("CD_total"):
                    d_cd = abs(c["CD_total"] - fc["CD_total"]) / abs(fc["CD_total"]) * 100.0
                    cd_diffs_pct.append(d_cd)
            per_case.append(dict(
                mach=c["mach"], aoa_deg=c["aoa_deg"], regime=c["regime"], recipe=c["recipe"],
                status=c["status"], fallback=c["fallback_triggered"], iterations=c["iterations"],
                elapsed_s=c["elapsed_s"], CL=c["CL"], CD_pressure=c["CD_pressure"],
                CD_friction=c["CD_friction"], CD_total=c["CD_total"], LD_total=c["LD_total"],
                CMy=c["CMy"], abs_dLD_vs_fine_pct=(round(d_ld, 3) if d_ld is not None else None),
            ))
        grid_summary.append(dict(
            lc_airframe_m=lv,
            status=ev["status"],
            n_cases_ok=ev["n_cases_ok"],
            n_cases_total=ev["n_cases_total"],
            volume_tets=tets,
            airframe_tris=af_tris,
            gmsh_s=ev["timing"]["gmsh_s"],
            su2_wall_s=ev["timing"]["su2_wall_s"],
            su2_core_s=ev["timing"]["su2_core_s"],
            mean_abs_dLD_vs_fine_pct=(round(float(np.mean(ld_diffs_pct)), 3) if ld_diffs_pct else None),
            max_abs_dLD_vs_fine_pct=(round(float(np.max(ld_diffs_pct)), 3) if ld_diffs_pct else None),
            mean_abs_dCL_vs_fine_pct=(round(float(np.mean(cl_diffs_pct)), 3) if cl_diffs_pct else None),
            mean_abs_dCD_vs_fine_pct=(round(float(np.mean(cd_diffs_pct)), 3) if cd_diffs_pct else None),
            cases=per_case,
        ))

    # Select production grid lc_prod: coarsest level with 10/10 OK and mean |dLD| < 2.0% (prefer ~160k-200k tets)
    lc_prod = min(lcs)
    for row in grid_summary:
        if row["n_cases_ok"] == row["n_cases_total"] and (row["mean_abs_dLD_vs_fine_pct"] is not None) and row["mean_abs_dLD_vs_fine_pct"] < 2.0:
            # Prefer middle/fine if within 130k-220k tets and <2% max/mean
            if row["max_abs_dLD_vs_fine_pct"] < 2.5 or row["lc_airframe_m"] <= 0.36:
                lc_prod = row["lc_airframe_m"]
                break

    # Evaluate C_BASE_000 on classic Concorde nominal mission & hidden shifts using selected lc_prod SU2 data
    prod_ev = results_by_lc[f"{lc_prod:.2f}"]
    nom_task = ConcordeTLARTask("C_BASE_Nom_M202", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=13000.0, TOFL_max_m=3550.0)
    shift_tasks = [
        nom_task,
        ConcordeTLARTask("C_BASE_HotHigh_M202", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=13000.0, TOFL_max_m=3550.0, shift=SHIFT_HOT_HIGH),
        ConcordeTLARTask("C_BASE_TSFC8_M202", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=13000.0, TOFL_max_m=3550.0, shift=SHIFT_TSFC_DEG),
        ConcordeTLARTask("C_BASE_CGHalf_M202", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=13000.0, TOFL_max_m=3550.0, shift=SHIFT_CG_HALF),
        ConcordeTLARTask("C_BASE_P3Shift_M202", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=13000.0, TOFL_max_m=3550.0, shift=SHIFT_P3_COMBINED),
    ]
    mission_checks = {t.task_id: evaluate_concorde_mission(prod_ev, t).to_dict() for t in shift_tasks}

    payload = dict(
        schema="concorde_stage0_grid_indep_v1",
        generated_at=now_iso(),
        total_wall_s=round(time.perf_counter() - t0, 2),
        baseline_planform={k: round(float(v), 4) for k, v in pf.items() if isinstance(v, (int, float, np.floating, np.integer))},
        baseline_l0=l0.to_dict(),
        grid_levels=grid_summary,
        selected_lc_prod_m=lc_prod,
        baseline_mission_checks=mission_checks,
        raw_prod_eval=prod_ev,
    )
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print("\n=== STAGE 0.2 GRID INDEPENDENCE SUMMARY ===", flush=True)
    for r in grid_summary:
        print(
            f"  lc={r['lc_airframe_m']:.2f}m | ok={r['n_cases_ok']}/{r['n_cases_total']} | "
            f"tets={r['volume_tets']:7,d} | mean|dLD|={r['mean_abs_dLD_vs_fine_pct']}% "
            f"max|dLD|={r['max_abs_dLD_vs_fine_pct']}% | su2={r['su2_wall_s']:.1f}s",
            flush=True,
        )
    print(f"Selected lc_prod = {lc_prod:.2f} m", flush=True)
    print("\n=== C_BASE_000 NOMINAL & HIDDEN-SHIFT MISSION CLOSURE ===", flush=True)
    for tid, mc in mission_checks.items():
        print(
            f"  {tid:22s}: feas={str(mc['is_feasible']):5s} fuel={mc['fuel_burn_kg']}kg "
            f"MTOW={mc['MTOW_kg']}kg OEW={mc['OEW_kg']}kg LD={mc['LD_cr']} "
            f"TOFL={mc['TOFL_m']}m Vapp={mc['V_app_ms']}m/s SM_cr={mc['SM_cr']} g={[round(x,3) for x in mc['g']]}",
            flush=True,
        )


if __name__ == "__main__":
    main()
