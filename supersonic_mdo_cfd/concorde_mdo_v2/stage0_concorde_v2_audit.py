# -*- coding: utf-8 -*-
"""Stage 0.3: C_TRUE_000 3-Tier Grid Independence + RCAIDE 1.5.0 9-Segment Audit + 4 Extreme Corner Live SU2 Check (Issue #37).

Executes ONLY Stage 0 verification (STRICT STOP AT GATE 0 for human visual review!):
  1. 3-tier half-model grid independence on C_TRUE_000: lc in {0.48, 0.36, 0.28} m x 5 Machs x 2 AoAs = 30 SU2 cases.
  2. Full 11-case SU2 polar on C_TRUE_000 at locked lc_prod + RCAIDE 1.5.0 9-segment verification (M=1.50, 2.02, 2.35).
  3. Real 11-case SU2 + 5D TLAR physics + full stab/ctrl + Whitham/Carlson sonic boom audit on 4 extreme corners:
       - CORNER_LowBoom_HighAlt
       - CORNER_OverWater_Dart
       - CORNER_ShortField_M150
       - CORNER_HighMach_M238
  4. Exports watertight full STLs for C_TRUE_000 & all 4 corners under `champions/` for Stage 0 HD review plots.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
import time
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
PKG_PARENT = HERE.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from concorde_airframe_v2 import (
    ConcordeDesign20D,
    build_concorde_v2_watertight_half_stl,
    compute_concorde_v2_planform,
)
from mission_concorde_5d import (
    ConcordeV2TLARTask,
    SHIFT_CG_HALF,
    SHIFT_HOT_HIGH,
    SHIFT_NOMINAL,
    SHIFT_P3_COMBINED,
    compute_whitham_carlson_sonic_boom,
    evaluate_concorde_v2_mission,
)
from rcaide_concorde_v2 import verify_concorde_v2_mission_rcaide
from su2_concorde_v2_runner import (
    SOURCE_240_MACH_GRID,
    SU2ConcordeV2Runner,
    iso_q_altitude_concorde_m,
    now_iso,
)

# 5 Machs x 2 AoAs = 10 cases per grid tier -> 30 total SU2 cases for 3-tier grid independence
GRID_INDEP_10CASE_GRID: tuple[dict[str, Any], ...] = tuple(
    g for g in SOURCE_240_MACH_GRID if abs(float(g["mach"]) - 0.85) > 0.05
)


def get_free_ram_gib() -> float:
    if os.name == "nt":
        class _MEMSTAT(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        st = _MEMSTAT()
        st.dwLength = ctypes.sizeof(_MEMSTAT)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return float(st.ullAvailPhys) / (1024.0 ** 3)
    return -1.0


def official_stage0_corners() -> list[tuple[str, str, ConcordeDesign20D, ConcordeV2TLARTask]]:
    """Return the 4 Issue #37 Section 4.0.3 representative extreme corner configs + their signature tasks."""
    return [
        (
            "CORNER_LowBoom_HighAlt",
            "Long sharp nose + deep Whitcomb waist + wide thin wing + q_cr=17.5 kPa (H=19.3 km)",
            ConcordeDesign20D(
                f_nose=0.28, nose_exp=1.20, k_area_waist=0.20,
                half_span_m=14.40, sweep_in_deg=77.50, sweep_mid_deg=48.00, sweep_tip_deg=71.00,
                eta_infl=0.58, te_sweep_deg=-4.50,
                tc_root=0.026, tc_tip_ratio=0.72, cst_camber_in=-0.002, cst_camber_out=0.006,
                cst_thick_pos=0.50, twist_washout_deg=-3.50,
                S_vtail_ratio=0.108, vtail_sweep_deg=60.00,
                TW_sl_reheat=0.42, BPR_cycle=0.08, q_cr_kpa=17.50,
            ),
            ConcordeV2TLARTask("T_LowBoom_M202", M_cr=2.02, R_cr_km=5600.0, m_pay_kg=9500.0, TOFL_max_m=3400.0, boom_max_pa=80.0),
        ),
        (
            "CORNER_OverWater_Dart",
            "Narrow-span high-sweep low-wave-drag dart + high q_cr=25.5 kPa (H=16.9 km)",
            ConcordeDesign20D(
                f_nose=0.23, nose_exp=0.95, k_area_waist=0.10,
                half_span_m=11.20, sweep_in_deg=81.20, sweep_mid_deg=56.00, sweep_tip_deg=78.00,
                eta_infl=0.56, te_sweep_deg=-7.80,
                tc_root=0.028, tc_tip_ratio=0.70, cst_camber_in=0.004, cst_camber_out=0.010,
                cst_thick_pos=0.48, twist_washout_deg=-2.50,
                S_vtail_ratio=0.095, vtail_sweep_deg=64.00,
                TW_sl_reheat=0.38, BPR_cycle=0.07, q_cr_kpa=25.50,
            ),
            ConcordeV2TLARTask("T_OverWater_M202", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=11000.0, TOFL_max_m=3600.0, boom_max_pa=115.0),
        ),
        (
            "CORNER_ShortField_M150",
            "Wide-span low-sweep high-lift Gothic wing + high T/W + moderate BPR for short runway",
            ConcordeDesign20D(
                f_nose=0.20, nose_exp=0.78, k_area_waist=0.04,
                half_span_m=15.60, sweep_in_deg=74.50, sweep_mid_deg=43.50, sweep_tip_deg=66.00,
                eta_infl=0.64, te_sweep_deg=+0.50,
                tc_root=0.036, tc_tip_ratio=0.75, cst_camber_in=0.012, cst_camber_out=0.018,
                cst_thick_pos=0.45, twist_washout_deg=-3.80,
                S_vtail_ratio=0.102, vtail_sweep_deg=56.00,
                TW_sl_reheat=0.44, BPR_cycle=0.26, q_cr_kpa=22.00,
            ),
            ConcordeV2TLARTask("T_ShortField_M150", M_cr=1.50, R_cr_km=5000.0, m_pay_kg=11000.0, TOFL_max_m=2750.0, boom_max_pa=98.0),
        ),
        (
            "CORNER_HighMach_M238",
            "High-sweep sharp needle nose + enlarged high-sweep vertical fin preserving Cn_beta @ M=2.38",
            ConcordeDesign20D(
                f_nose=0.27, nose_exp=1.15, k_area_waist=0.14,
                half_span_m=11.60, sweep_in_deg=81.00, sweep_mid_deg=55.00, sweep_tip_deg=77.50,
                eta_infl=0.57, te_sweep_deg=-6.80,
                tc_root=0.027, tc_tip_ratio=0.72, cst_camber_in=0.002, cst_camber_out=0.008,
                cst_thick_pos=0.50, twist_washout_deg=-2.20,
                S_vtail_ratio=0.125, vtail_sweep_deg=64.00,
                TW_sl_reheat=0.44, BPR_cycle=0.06, q_cr_kpa=23.50,
            ),
            ConcordeV2TLARTask("T_HighMach_M238", M_cr=2.38, R_cr_km=6600.0, m_pay_kg=10000.0, TOFL_max_m=3600.0, boom_max_pa=115.0),
        ),
    ]


def export_watertight_stl(design: ConcordeDesign20D, dest: Path) -> dict[str, Any]:
    tmp = HERE / "runs" / "stage0" / f"_stl_{dest.stem}"
    _, info = build_concorde_v2_watertight_half_stl(tmp, design=design, n_chord=45, n_span_half=37, export_full_stl=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(tmp / "concorde_v2_full_unioned.stl", dest)
    shutil.rmtree(tmp, ignore_errors=True)
    info["stl_path"] = str(dest.relative_to(HERE)).replace("\\", "/")
    info["stl_sha256"] = sha256(dest.read_bytes()).hexdigest()
    return info


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 0.3: Concorde-MDO v2 Grid Independence, RCAIDE & 4-Corner SU2 Audit")
    ap.add_argument("--workers", type=int, default=5, help="Concurrent SU2 workers (workers * ranks <= 24)")
    ap.add_argument("--ranks", type=int, default=4, help="MPI ranks per SU2 job")
    ap.add_argument("--gmsh-threads", type=int, default=1)
    args = ap.parse_args()

    t_start = time.perf_counter()
    min_free_ram = get_free_ram_gib()
    val_dir = HERE / "validation"
    champ_dir = HERE / "champions"
    run_dir = HERE / "runs" / "stage0"
    val_dir.mkdir(parents=True, exist_ok=True)
    champ_dir.mkdir(parents=True, exist_ok=True)

    runner = SU2ConcordeV2Runner(
        cache_dir=run_dir / "su2_cache",
        work_dir=run_dir / "su2_work",
        ledger_path=run_dir / "stage0_su2_ledger.jsonl",
        ranks=args.ranks,
        gmsh_threads=args.gmsh_threads,
        lc_airframe=0.36,
        use_warm_start=True,
    )

    base = ConcordeDesign20D()
    pf_base = compute_concorde_v2_planform(base)
    tiers = (0.48, 0.36, 0.28)
    print(f"[STAGE 0.3] Running 3-tier grid independence on C_TRUE_000: lc={tiers} (30 SU2 cases)...", flush=True)

    # Run all 3 grid tiers concurrently (3 workers x 4 ranks = 12 ranks, fast!)
    tier_evals: dict[float, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=min(3, args.workers)) as ex:
        futs = {
            ex.submit(runner.evaluate_design, base, f"C_TRUE_000_lc{int(round(lc*100)):03d}", GRID_INDEP_10CASE_GRID, lc, True): lc
            for lc in tiers
        }
        for f in as_completed(futs):
            lc = futs[f]
            tier_evals[lc] = f.result()
            fr = get_free_ram_gib()
            if fr > 0:
                min_free_ram = min(min_free_ram, fr)
            ev = tier_evals[lc]
            print(
                f"  [GRID lc={lc:.2f}m] status={ev['status']} ok={ev['n_cases_ok']}/{ev['n_cases_total']} "
                f"tets={ev['mesh']['mesh']['volume_tets']} su2_core_s={ev['timing']['su2_core_s']:.1f} freeRAM={fr:.1f}GiB",
                flush=True,
            )

    # Compare coarse/medium vs fine (lc=0.28m)
    fine_cases = {(round(float(c["mach"]), 2), round(float(c["aoa_deg"]), 1)): c for c in tier_evals[0.28]["cases"]}
    grid_levels = []
    for lc in tiers:
        ev = tier_evals[lc]
        dlds, dcls, dcds = [], [], []
        for c in ev["cases"]:
            key = (round(float(c["mach"]), 2), round(float(c["aoa_deg"]), 1))
            fc = fine_cases.get(key)
            if fc and c.get("LD_total") and fc.get("LD_total"):
                dlds.append(abs(float(c["LD_total"]) - float(fc["LD_total"])) / abs(float(fc["LD_total"])) * 100.0)
                dcls.append(abs(float(c["CL"]) - float(fc["CL"])) / max(abs(float(fc["CL"])), 1e-4) * 100.0)
                dcds.append(abs(float(c["CD_total"]) - float(fc["CD_total"])) / max(abs(float(fc["CD_total"])), 1e-4) * 100.0)
        m_info = ev["mesh"]["mesh"]
        grid_levels.append(dict(
            lc_airframe_m=lc,
            status=ev["status"],
            n_cases_ok=ev["n_cases_ok"],
            n_cases_total=ev["n_cases_total"],
            volume_tets=int(m_info["volume_tets"]),
            airframe_tris=int(m_info["markers"]["airframe"]),
            mesh_tier=int(m_info.get("mesh_tier", -1)),
            gmsh_s=float(ev["timing"]["gmsh_s"]),
            su2_wall_s=float(ev["timing"]["su2_wall_s"]),
            su2_core_s=float(ev["timing"]["su2_core_s"]),
            mean_abs_dLD_vs_fine_pct=round(float(np.mean(dlds)), 3) if dlds else None,
            max_abs_dLD_vs_fine_pct=round(float(np.max(dlds)), 3) if dlds else None,
            mean_abs_dCL_vs_fine_pct=round(float(np.mean(dcls)), 3) if dcls else None,
            mean_abs_dCD_vs_fine_pct=round(float(np.mean(dcds)), 3) if dcds else None,
            cases=ev["cases"],
        ))

    # Select lc_prod: lc=0.36m if mean |dLD| < 2.0%, else 0.28m
    med_rec = next(r for r in grid_levels if abs(r["lc_airframe_m"] - 0.36) < 1e-3)
    lc_prod = 0.36 if (med_rec["mean_abs_dLD_vs_fine_pct"] is not None and med_rec["mean_abs_dLD_vs_fine_pct"] < 2.0) else 0.28
    print(f"[STAGE 0.3] Selected production grid lc_prod = {lc_prod:.2f} m (mean |dLD|={med_rec['mean_abs_dLD_vs_fine_pct']}%)", flush=True)

    # Now evaluate full 11-case polar for C_TRUE_000 (hits 10/11 cache, runs only M=0.85!) + 4 extreme corners in parallel!
    corners = official_stage0_corners()
    print(f"[STAGE 0.3] Running full 11-case SU2 on C_TRUE_000 + 4 extreme corners at lc={lc_prod:.2f} m (workers={args.workers} x ranks={args.ranks})...", flush=True)
    eval_jobs = [("C_TRUE_000", base)] + [(cid, des) for cid, _, des, _ in corners]
    full_evals: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {
            ex.submit(runner.evaluate_design, des, cid, SOURCE_240_MACH_GRID, lc_prod, True): cid
            for cid, des in eval_jobs
        }
        for f in as_completed(futs):
            cid = futs[f]
            full_evals[cid] = f.result()
            fr = get_free_ram_gib()
            if fr > 0:
                min_free_ram = min(min_free_ram, fr)
            ev = full_evals[cid]
            print(
                f"  [11-CASE {cid:24s}] status={ev['status']} ok={ev['n_cases_ok']}/{ev['n_cases_total']} "
                f"hits={ev['timing']['cache_hits']}/11 tets={ev['mesh']['mesh']['volume_tets'] if ev.get('mesh') and 'mesh' in ev['mesh'] else 'FAIL'} "
                f"freeRAM={fr:.1f}GiB",
                flush=True,
            )

    # Export watertight full STLs for C_TRUE_000 and all 4 corners
    stl_manifest = {}
    for cid, des in eval_jobs:
        stl_manifest[cid] = export_watertight_stl(des, champ_dir / f"{cid}_watertight.stl")

    # Mission & physics audit on C_TRUE_000 (nominal + hidden shifts + low/high Mach)
    tk_nom = ConcordeV2TLARTask("T_Nom_M202", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=11000.0, TOFL_max_m=3550.0, boom_max_pa=105.0, shift=SHIFT_NOMINAL)
    base_checks = {}
    for label, tk in [
        ("Nom_M202", tk_nom),
        ("Nom_M202_LowBoom80", ConcordeV2TLARTask("T_Nom_M202_LB", 2.02, 6200.0, 11000.0, 3550.0, 80.0, shift=SHIFT_NOMINAL)),
        ("Shift_HotHigh", ConcordeV2TLARTask("T_HotHigh", 2.02, 6200.0, 11000.0, 3550.0, 105.0, shift=SHIFT_HOT_HIGH)),
        ("Shift_CGHalf", ConcordeV2TLARTask("T_CGHalf", 2.02, 6200.0, 11000.0, 3550.0, 105.0, shift=SHIFT_CG_HALF)),
        ("Shift_P3Combined", ConcordeV2TLARTask("T_P3Comb", 2.02, 6200.0, 11000.0, 3550.0, 105.0, shift=SHIFT_P3_COMBINED)),
        ("LowSup_M150", ConcordeV2TLARTask("T_LowSup", 1.50, 5000.0, 11000.0, 2750.0, 98.0, shift=SHIFT_NOMINAL)),
        ("HighMach_M238", ConcordeV2TLARTask("T_HighM", 2.38, 6600.0, 10000.0, 3600.0, 115.0, shift=SHIFT_NOMINAL)),
    ]:
        base_checks[label] = evaluate_concorde_v2_mission(full_evals["C_TRUE_000"], tk, design_override=base).to_dict()

    # Evaluate each of the 4 corners on BOTH its own signature task AND nominal M=2.02!
    corners_report = {}
    for cid, desc, des, sig_tk in corners:
        ev = full_evals[cid]
        m_sig = evaluate_concorde_v2_mission(ev, sig_tk, design_override=des).to_dict()
        m_nom = evaluate_concorde_v2_mission(ev, tk_nom, design_override=des).to_dict()
        pf_c = compute_concorde_v2_planform(des)
        boom_curve = compute_whitham_carlson_sonic_boom(
            des, pf_c, ev.get("mach_plane_av"),
            mach_cr=sig_tk.M_cr, h_cr_m=m_sig["H_cr_m"],
            q_cr_pa=des.q_cr_kpa * 1000.0, w_mid_N=(0.77 * (m_sig["MTOW_kg"] or 180000.0) * 9.80665),
        )
        corners_report[cid] = dict(
            description=desc,
            design_20d=des.to_dict(),
            stl=stl_manifest[cid],
            planform_scalars={k: v for k, v in pf_c.items() if not isinstance(v, np.ndarray)},
            su2_status=ev["status"],
            n_cases_ok=ev["n_cases_ok"],
            n_cases_total=ev["n_cases_total"],
            volume_tets=(ev["mesh"]["mesh"]["volume_tets"] if ev.get("mesh") and "mesh" in ev["mesh"] else None),
            signature_task=sig_tk.to_dict(),
            signature_mission=m_sig,
            nominal_m202_mission=m_nom,
            boom_curve=boom_curve,
            mach_derivatives=ev["mach_derivatives"],
        )

    # Full C_TRUE_000 boom curve for fig01
    m_base_nom = base_checks["Nom_M202"]
    base_boom_curve = compute_whitham_carlson_sonic_boom(
        base, pf_base, full_evals["C_TRUE_000"].get("mach_plane_av"),
        mach_cr=2.02, h_cr_m=m_base_nom["H_cr_m"],
        q_cr_pa=base.q_cr_kpa * 1000.0, w_mid_N=(0.77 * (m_base_nom["MTOW_kg"] or 185000.0) * 9.80665),
    )

    # RCAIDE 1.5.0 9-segment audit on C_TRUE_000
    print("[STAGE 0.3] Running RCAIDE 1.5.0 9-segment verification on C_TRUE_000...", flush=True)
    rcaide_verifs = []
    for rc_tk in [
        tk_nom,
        ConcordeV2TLARTask("C_TRUE_LowSup_M150", 1.50, 5000.0, 11000.0, 3400.0, 105.0),
        ConcordeV2TLARTask("C_TRUE_HighMach_M235", 2.35, 6200.0, 10000.0, 3600.0, 115.0),
    ]:
        rcaide_verifs.append(verify_concorde_v2_mission_rcaide(full_evals["C_TRUE_000"], rc_tk, design_override=base, close_mtow=True))

    # Aggregate Stage 0 compute & failure ledger from stage0_su2_ledger.jsonl
    ledger_p = run_dir / "stage0_su2_ledger.jsonl"
    recs = [json.loads(l) for l in ledger_p.read_text(encoding="utf-8").splitlines() if l.strip()] if ledger_p.is_file() else []
    su2_recs = [r for r in recs if r.get("event") == "SU2_CASE"]
    n_su2_ok = sum(1 for r in su2_recs if r.get("status") == "OK")
    n_div = sum(1 for r in su2_recs if r.get("status") == "CFD_DIVERGED")
    n_unc = sum(1 for r in su2_recs if r.get("status") == "CFD_UNCONVERGED")
    n_fb = sum(1 for r in su2_recs if r.get("fallback"))
    n_mf = sum(1 for r in recs if r.get("event") == "MESH_FAIL")
    n_l0f = sum(1 for r in recs if r.get("event") == "L0_FAIL")
    tot_su2_core_h = sum(float(r.get("core_s", 0.0)) for r in su2_recs) / 3600.0

    # Measured aerodynamic center shift on C_TRUE_000
    md0 = full_evals["C_TRUE_000"]["mach_derivatives"]
    xle, mac = float(pf_base["x_le_mac_m"]), float(pf_base["mac_m"])
    xac_025_pct = (float(md0["0.25"]["x_ac_m"]) - xle) / mac * 100.0 if md0.get("0.25", {}).get("valid") else None
    xac_195_pct = (float(md0["1.95"]["x_ac_m"]) - xle) / mac * 100.0 if md0.get("1.95", {}).get("valid") else None

    out_doc = dict(
        schema="concorde_v2_stage0_audit_v1",
        generated_at=now_iso(),
        total_wall_s=round(time.perf_counter() - t_start, 2),
        min_free_ram_gib=round(min_free_ram, 3),
        selected_lc_prod_m=lc_prod,
        compute_ledger=dict(
            new_su2_runs=len(su2_recs),
            su2_cases_ok=n_su2_ok,
            strict_convergence_rate=round(n_su2_ok / max(len(su2_recs), 1), 4),
            cfd_diverged=n_div,
            cfd_unconverged=n_unc,
            fallback_triggered=n_fb,
            mesh_fail=n_mf,
            l0_fail=n_l0f,
            su2_core_hours=round(tot_su2_core_h, 3),
        ),
        c_true_000=dict(
            design_20d=base.to_dict(),
            stl=stl_manifest["C_TRUE_000"],
            planform_scalars={k: v for k, v in pf_base.items() if not isinstance(v, np.ndarray)},
            x_ac_025_mac_pct=round(xac_025_pct, 2) if xac_025_pct is not None else None,
            x_ac_195_mac_pct=round(xac_195_pct, 2) if xac_195_pct is not None else None,
            x_ac_shift_mac_pct=round(xac_195_pct - xac_025_pct, 2) if (xac_025_pct and xac_195_pct) else None,
            mach_derivatives=md0,
            cases_11=full_evals["C_TRUE_000"]["cases"],
            mission_checks=base_checks,
            boom_curve=base_boom_curve,
        ),
        grid_levels=grid_levels,
        corners=corners_report,
    )
    out_p = val_dir / "stage0_concorde_v2_audit.json"
    out_p.write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    (val_dir / "stage0_rcaide_ctrue000.json").write_text(json.dumps(dict(
        schema="concorde_v2_stage0_rcaide_v1", generated_at=now_iso(), verifications=rcaide_verifs
    ), indent=2), encoding="utf-8")

    print("\n=== STAGE 0.3 COMPLETE SUMMARY ===", flush=True)
    print(f"SU2 Ledger: {n_su2_ok}/{len(su2_recs)} ({100.0*n_su2_ok/max(len(su2_recs),1):.2f}%) | div={n_div} unc={n_unc} mf={n_mf} | {tot_su2_core_h:.2f} core-h | minRAM={min_free_ram:.2f} GiB", flush=True)
    print(f"C_TRUE_000 x_ac shift: {xac_025_pct:.1f}% -> {xac_195_pct:.1f}% MAC (+{xac_195_pct-xac_025_pct:.1f}% MAC)", flush=True)
    for nm, mr in [("C_TRUE_000 (Nom M2.02)", m_base_nom)] + [(f"{cid} ({c['signature_task']['task_id']})", c["signature_mission"]) for cid, c in corners_report.items()]:
        print(
            f"  {nm:44s}: feas={str(mr['is_feasible']):5s} | L/D={mr['LD_cr']} | fuel={mr['fuel_burn_kg']}kg | MTOW={mr['MTOW_kg']}kg | "
            f"TOFL={mr['TOFL_m']}m | SM={mr['SM_low']*100:.1f}%/{mr['SM_cr']*100:.1f}% | de={mr['delta_e_cr_deg']}°/rot={mr['delta_e_rot_deg']}° | "
            f"Cnb={mr['Cn_beta_cr_per_deg']:.5f} Vv={mr['V_vtail']} | boom={mr['boom_dp_max_pa']}Pa ({mr['boom_pldb']}PLdB) | g={mr['g']}",
            flush=True,
        )
    for rv in rcaide_verifs:
        print(f"  [RCAIDE {rv['task']['task_id']:22s}] MTOW={rv['rcaide_mission']['MTOW_kg']} vs fast={rv['fast_model']['MTOW_kg']} ({rv['comparison']['mtow_diff_pct']:+.2f}%) | fuel_diff={rv['comparison']['fuel_burn_diff_pct']:+.2f}%", flush=True)


if __name__ == "__main__":
    main()
