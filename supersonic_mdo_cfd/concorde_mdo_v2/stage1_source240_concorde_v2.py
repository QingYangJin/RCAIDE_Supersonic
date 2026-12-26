# -*- coding: utf-8 -*-
"""Stage 1: Strict Equal-Area 19D Concorde 240-Config x 11-Case (= 2,640 SU2) Source Library & 5-Constraint Audit (Issue #38).

Pipeline:
  1.1a Sample 240 L0-valid & manifold3d-verified equal-area 19D configs (S_ref ≡ 358.25 m^2):
       - CON240_000: C_TRUE_000 official Concorde baseline
       - CON240_001..004: 4 Stage 0b equal-area extreme corners (instant SU2 cache hits!)
       - CON240_005..015: 11 additional equal-area physical-corner anchors spanning AR 1.43-2.34,
                          nose/waist low-boom, reflex trim, large/small fin, high/low BPR & q_cr
       - CON240_016..239: 224 scrambled Sobol samples in 19D (15 pts/dim across 16D geometry!)
  1.1b Run 240 x 11 = 2,640 half-model SU2 8.5.0 cases at locked lc_prod = 0.36 m + 6-Mach 3D Mach-plane A_V(x)
       with crash-resume, content-addressed cache, and Parquet/CSV export (`datasets/source_240_concorde_v2.parquet`).
  1.2  Run 12-task 5D TLAR cross-task transfer, 5-class active constraint switching (`g1..g5`),
       equal-area same-Mach shape separation (Nom vs LowBoom vs ShortField), 19D Spearman sensitivity,
       and Gate 1 Stage-3 5-target feasibility lock (`validation/task_diff_audit_v2.json`).
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
import json
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from scipy.stats.qmc import Sobol

HERE = Path(__file__).resolve().parent
PKG_PARENT = HERE.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from concorde_airframe_v2 import (
    ConcordeDesign19D,
    S_REF_FIXED,
    VAR_NAMES_19D,
)
from l0_gate_v2 import evaluate_l0_gate_v2
from mission_concorde_5d import (
    CONSTRAINT_NAMES_V2,
    ConcordeV2TLARTask,
    SHIFT_NOMINAL,
    SHIFT_P3_COMBINED,
    evaluate_concorde_v2_mission,
)
from stage0b_equal_area_audit import official_equal_area_19d_corners
from su2_concorde_v2_runner import (
    BOOM_AV_MACHS,
    SOURCE_240_MACH_GRID,
    SU2ConcordeV2Runner,
    now_iso,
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


def build_15_equal_area_anchors() -> list[tuple[str, ConcordeDesign19D]]:
    """15 equal-area 19D physical-corner anchors (4 Stage 0b corners + 11 diverse boundary probes)."""
    anchors: list[tuple[str, ConcordeDesign19D]] = [
        (cid, des) for cid, _, des, _ in official_equal_area_19d_corners()
    ]
    anchors.extend([
        # 5. Ultra-low-boom M2.02 with maximum slender nose, deep waist, reflex camber, min q_cr
        ("anchor_ultralow_boom_reflex", ConcordeDesign19D(
            f_nose=0.288, nose_exp=1.22, k_area_waist=0.21,
            sweep_in_deg=80.2, sweep_mid_deg=46.0, sweep_tip_deg=70.0, eta_infl=0.63, te_sweep_deg=-3.5,
            tc_root=0.026, tc_tip_ratio=0.72, cst_camber_in=-0.006, cst_camber_out=-0.004,
            cst_thick_pos=0.52, twist_washout_deg=-3.8,
            S_vtail_ratio=0.105, vtail_sweep_deg=61.0, TW_sl_reheat=0.43, BPR_cycle=0.07, q_cr_kpa=17.2,
        )),
        # 6. Low-supersonic M1.30-1.50 high-BPR high-AR quiet commuter
        ("anchor_low_sup_high_bpr_ar", ConcordeDesign19D(
            f_nose=0.22, nose_exp=0.88, k_area_waist=0.08,
            sweep_in_deg=78.8, sweep_mid_deg=43.0, sweep_tip_deg=66.5, eta_infl=0.71, te_sweep_deg=+0.5,
            tc_root=0.037, tc_tip_ratio=0.76, cst_camber_in=0.014, cst_camber_out=0.020,
            cst_thick_pos=0.43, twist_washout_deg=-4.0,
            S_vtail_ratio=0.102, vtail_sweep_deg=56.0, TW_sl_reheat=0.43, BPR_cycle=0.48, q_cr_kpa=20.0,
        )),
        # 7. High-AR M2.02 short-field + strong thrust for HotHigh / runway margin
        ("anchor_m202_shortfield_hightw", ConcordeDesign19D(
            f_nose=0.21, nose_exp=0.82, k_area_waist=0.07,
            sweep_in_deg=79.5, sweep_mid_deg=44.5, sweep_tip_deg=68.0, eta_infl=0.68, te_sweep_deg=-1.0,
            tc_root=0.035, tc_tip_ratio=0.78, cst_camber_in=0.010, cst_camber_out=0.016,
            cst_thick_pos=0.46, twist_washout_deg=-3.5,
            S_vtail_ratio=0.108, vtail_sweep_deg=58.0, TW_sl_reheat=0.455, BPR_cycle=0.14, q_cr_kpa=21.5,
        )),
        # 8. Thick-wing maximum fuel volume long-range tanker (tc_root=0.039)
        ("anchor_thick_wing_max_tank", ConcordeDesign19D(
            f_nose=0.20, nose_exp=0.80, k_area_waist=0.03,
            sweep_in_deg=80.5, sweep_mid_deg=51.0, sweep_tip_deg=74.0, eta_infl=0.58, te_sweep_deg=-5.8,
            tc_root=0.039, tc_tip_ratio=0.82, cst_camber_in=0.008, cst_camber_out=0.014,
            cst_thick_pos=0.47, twist_washout_deg=-2.8,
            S_vtail_ratio=0.100, vtail_sweep_deg=60.0, TW_sl_reheat=0.41, BPR_cycle=0.10, q_cr_kpa=23.0,
        )),
        # 9. Balanced M1.80-2.02 area-rule waisted biconvex wing
        ("anchor_m20_biconvex_waist", ConcordeDesign19D(
            f_nose=0.25, nose_exp=1.05, k_area_waist=0.18,
            sweep_in_deg=80.6, sweep_mid_deg=50.5, sweep_tip_deg=74.0, eta_infl=0.59, te_sweep_deg=-5.2,
            tc_root=0.029, tc_tip_ratio=0.72, cst_camber_in=0.002, cst_camber_out=0.007,
            cst_thick_pos=0.54, twist_washout_deg=-2.4,
            S_vtail_ratio=0.104, vtail_sweep_deg=61.5, TW_sl_reheat=0.395, BPR_cycle=0.08, q_cr_kpa=21.0,
        )),
        # 10. High-Mach M2.40 arrow dart with max fin S_v=0.129 & low drag
        ("anchor_m240_maxfin_arrow", ConcordeDesign19D(
            f_nose=0.275, nose_exp=1.18, k_area_waist=0.17,
            sweep_in_deg=80.2, sweep_mid_deg=56.5, sweep_tip_deg=79.0, eta_infl=0.50, te_sweep_deg=-7.2,
            tc_root=0.026, tc_tip_ratio=0.74, cst_camber_in=0.000, cst_camber_out=0.004,
            cst_thick_pos=0.55, twist_washout_deg=-1.5,
            S_vtail_ratio=0.129, vtail_sweep_deg=66.0, TW_sl_reheat=0.45, BPR_cycle=0.06, q_cr_kpa=22.5,
        )),
        # 11. High-Mach M2.35 low-boom high-alt variant (combines fin + q_cr=18.5 + slender nose)
        ("anchor_m235_lowboom_highfin", ConcordeDesign19D(
            f_nose=0.28, nose_exp=1.16, k_area_waist=0.19,
            sweep_in_deg=80.0, sweep_mid_deg=53.0, sweep_tip_deg=76.0, eta_infl=0.55, te_sweep_deg=-5.8,
            tc_root=0.028, tc_tip_ratio=0.73, cst_camber_in=-0.001, cst_camber_out=0.005,
            cst_thick_pos=0.52, twist_washout_deg=-2.2,
            S_vtail_ratio=0.126, vtail_sweep_deg=63.0, TW_sl_reheat=0.455, BPR_cycle=0.06, q_cr_kpa=18.5,
        )),
        # 12. Strong reflex camber + forward TE sweep stability probe (minimal cruise trim drag)
        ("anchor_reflex_zero_trim_drag", ConcordeDesign19D(
            f_nose=0.23, nose_exp=0.95, k_area_waist=0.10,
            sweep_in_deg=80.4, sweep_mid_deg=49.5, sweep_tip_deg=73.0, eta_infl=0.60, te_sweep_deg=-7.5,
            tc_root=0.032, tc_tip_ratio=0.75, cst_camber_in=-0.007, cst_camber_out=-0.008,
            cst_thick_pos=0.49, twist_washout_deg=-4.2,
            S_vtail_ratio=0.112, vtail_sweep_deg=60.0, TW_sl_reheat=0.40, BPR_cycle=0.10, q_cr_kpa=20.5,
        )),
        # 13. High positive camber + low washout probe (strong pitching-moment contrast)
        ("anchor_high_camber_low_washout", ConcordeDesign19D(
            f_nose=0.20, nose_exp=0.76, k_area_waist=0.05,
            sweep_in_deg=78.5, sweep_mid_deg=47.0, sweep_tip_deg=71.0, eta_infl=0.62, te_sweep_deg=-2.0,
            tc_root=0.034, tc_tip_ratio=0.74, cst_camber_in=0.018, cst_camber_out=0.023,
            cst_thick_pos=0.43, twist_washout_deg=-0.5,
            S_vtail_ratio=0.088, vtail_sweep_deg=55.5, TW_sl_reheat=0.36, BPR_cycle=0.20, q_cr_kpa=24.5,
        )),
        # 14. Compact low-fin low-TW boundary probe (probes Cn_beta & transonic pinch limits)
        ("anchor_low_tw_small_fin", ConcordeDesign19D(
            f_nose=0.22, nose_exp=0.90, k_area_waist=0.09,
            sweep_in_deg=81.0, sweep_mid_deg=54.0, sweep_tip_deg=77.0, eta_infl=0.54, te_sweep_deg=-6.5,
            tc_root=0.031, tc_tip_ratio=0.68, cst_camber_in=0.005, cst_camber_out=0.010,
            cst_thick_pos=0.48, twist_washout_deg=-2.5,
            S_vtail_ratio=0.086, vtail_sweep_deg=66.5, TW_sl_reheat=0.33, BPR_cycle=0.12, q_cr_kpa=25.0,
        )),
        # 15. Wide-AR low-sweep low-boom hybrid (combines high AR ~ 2.18 + slender nose + q_cr=18.0 + large fin)
        ("anchor_highar_lowboom_hybrid", ConcordeDesign19D(
            f_nose=0.27, nose_exp=1.14, k_area_waist=0.18,
            sweep_in_deg=79.5, sweep_mid_deg=43.5, sweep_tip_deg=67.5, eta_infl=0.68, te_sweep_deg=-0.8,
            tc_root=0.029, tc_tip_ratio=0.74, cst_camber_in=0.001, cst_camber_out=0.008,
            cst_thick_pos=0.50, twist_washout_deg=-3.4,
            S_vtail_ratio=0.118, vtail_sweep_deg=59.0, TW_sl_reheat=0.44, BPR_cycle=0.10, q_cr_kpa=18.0,
        )),
    ])
    return anchors


def default_12_concorde_v2_audit_tasks() -> list[ConcordeV2TLARTask]:
    """12 representative 5D TLAR tasks spanning Ma 1.30-2.40 including same-Mach Nom / LowBoom / ShortField trio."""
    return [
        # Low-supersonic (Ma 1.30 & 1.50)
        ConcordeV2TLARTask("T01_M130_ShortField",   1.30, 4600.0, 10000.0, 2650.0, 115.0, split="audit"),
        ConcordeV2TLARTask("T02_M150_ShortField",   1.50, 5000.0, 10500.0, 2750.0, 112.0, split="audit"),
        ConcordeV2TLARTask("T03_M150_LowBoom",      1.50, 5200.0, 10000.0, 3300.0,  86.0, split="audit"),
        # Mid-supersonic (Ma 1.80)
        ConcordeV2TLARTask("T04_M180_Balanced",     1.80, 5800.0, 11000.0, 3250.0,  95.0, split="audit"),
        ConcordeV2TLARTask("T05_M180_LongHeavy",    1.80, 7200.0, 12800.0, 3500.0, 105.0, split="audit"),
        # Classic Concorde Mach 2.02: 4 SAME-MACH contrasting tasks (Nom vs LowBoom vs ShortField vs HeavyLong)!
        ConcordeV2TLARTask("T06_M202_Nom",          2.02, 6200.0, 11000.0, 3500.0, 105.0, split="audit"),
        ConcordeV2TLARTask("T07_M202_LowBoom80",    2.02, 5800.0, 10500.0, 3400.0,  80.0, split="audit"),
        ConcordeV2TLARTask("T08_M202_ShortField",   2.02, 5200.0, 10000.0, 2800.0, 105.0, split="audit"),
        ConcordeV2TLARTask("T09_M202_HeavyLong",    2.02, 7400.0, 12800.0, 3550.0, 108.0, split="audit"),
        # Upper-core & High-Mach (Ma 2.20 - 2.40)
        ConcordeV2TLARTask("T10_M220_FastBoom88",   2.20, 6400.0, 10500.0, 3450.0,  88.0, split="audit"),
        ConcordeV2TLARTask("T11_M238_HighMach",     2.38, 6600.0, 10500.0, 3550.0,  95.0, split="audit"),
        ConcordeV2TLARTask("T12_M240_ExtremeFast",  2.40, 6200.0,  9500.0, 3450.0,  92.0, split="audit"),
    ]


def official_stage3_5_targets() -> list[ConcordeV2TLARTask]:
    """The 5 Issue #38 Section 4.1 Stage 3 live SU2 targets."""
    return [
        ConcordeV2TLARTask("P3_ID_M202_Nom",            2.02, 6200.0, 11000.0, 3500.0, 105.0, split="stage3", shift=SHIFT_NOMINAL),
        ConcordeV2TLARTask("P3_ID_M202_LowBoom",        2.02, 5800.0, 10500.0, 3400.0,  80.0, split="stage3", shift=SHIFT_NOMINAL),
        ConcordeV2TLARTask("P3_ID_M150_ShortField",     1.50, 5000.0, 10500.0, 2750.0, 112.0, split="stage3", shift=SHIFT_NOMINAL),
        ConcordeV2TLARTask("P3_OOD_M238_HighMach",      2.38, 6600.0, 10500.0, 3550.0,  95.0, split="stage3", shift=SHIFT_NOMINAL),
        ConcordeV2TLARTask("P3_ADAPT_M202_HiddenShift", 2.02, 6200.0, 11000.0, 3500.0, 105.0, split="stage3", shift=SHIFT_P3_COMBINED),
    ]


def sample_240_equal_area_manifest(out_dir: Path, n_total: int = 240, seed: int = 20261226) -> dict[str, Any]:
    """Generate 240 L0-valid + manifold3d-verified equal-area 19D configs (1 base + 15 anchors + 224 Sobol)."""
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    accepted: list[dict[str, Any]] = []
    seen_geom: set[str] = set()
    fail_counts: dict[str, int] = {}
    proposed = 0

    def try_add(d: ConcordeDesign19D, source: str, tag: str) -> bool:
        nonlocal proposed
        gkey = d.geom_key()
        if gkey in seen_geom:
            return False
        proposed += 1
        rep = evaluate_l0_gate_v2(d, verify_manifold=False)
        if not rep.passed:
            for r in rep.fail_reasons:
                k = r.split(":")[0]
                fail_counts[k] = fail_counts.get(k, 0) + 1
            return False
        rep_m = evaluate_l0_gate_v2(d, verify_manifold=True)
        if not rep_m.passed:
            fail_counts["MANIFOLD_FAIL"] = fail_counts.get("MANIFOLD_FAIL", 0) + 1
            return False
        seen_geom.add(gkey)
        idx = len(accepted)
        accepted.append(dict(
            design_id=f"CON240_{idx:03d}",
            source=source,
            tag=tag,
            geom_key=gkey,
            full_key=d.full_key(),
            design_19d=d.to_dict(),
            geometry_metrics=rep_m.geometry_metrics,
        ))
        return True

    assert try_add(ConcordeDesign19D(), "baseline", "C_TRUE_000"), "C_TRUE_000 failed L0!"
    for tag, d_anc in build_15_equal_area_anchors():
        ok = try_add(d_anc, "anchor", tag)
        if not ok:
            rep_chk = evaluate_l0_gate_v2(d_anc, verify_manifold=False)
            print(f"[WARN] Anchor {tag} rejected by L0: {rep_chk.fail_reasons}", flush=True)

    sobol = Sobol(d=19, scramble=True, seed=seed)
    batch_u = sobol.random(8192)
    cursor = 0
    while len(accepted) < n_total:
        if cursor >= len(batch_u):
            batch_u = sobol.random(8192)
            cursor = 0
        u = batch_u[cursor]
        cursor += 1
        d_cand = ConcordeDesign19D.from_unit(u)
        try_add(d_cand, "sobol", f"sobol_{cursor}")

    ars = [float(x["geometry_metrics"]["AR"]) for x in accepted]
    srefs = [float(x["geometry_metrics"]["S_ref_full_m2"]) for x in accepted]
    manifest = dict(
        schema="concorde_v2_source_240_manifest_v1",
        generated_at=now_iso(),
        S_ref_fixed_m2=S_REF_FIXED,
        n_designs=len(accepted),
        n_proposed=proposed,
        l0_acceptance_rate=round(len(accepted) / max(proposed, 1), 4),
        max_abs_dS_m2=round(float(np.max(np.abs(np.array(srefs) - S_REF_FIXED))), 6),
        AR_range=[round(float(min(ars)), 4), round(float(max(ars)), 4)],
        l0_reject_counts=fail_counts,
        elapsed_s=round(time.perf_counter() - t0, 2),
        designs=accepted,
    )
    (out_dir / "source_240_manifest_v2.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    pd.DataFrame([
        dict(
            design_id=x["design_id"], source=x["source"], tag=x["tag"],
            S_ref_full_m2=x["geometry_metrics"]["S_ref_full_m2"],
            half_span_m=x["geometry_metrics"]["half_span_m"],
            AR=x["geometry_metrics"]["AR"],
            **x["design_19d"],
        )
        for x in accepted
    ]).to_csv(out_dir / "source_240_manifest_v2.csv", index=False)
    print(
        f"[STAGE 1.1a] Sampled {len(accepted)}/{n_total} equal-area 19D configs "
        f"(max|dS|={manifest['max_abs_dS_m2']:.6f} m2, AR={manifest['AR_range']}, "
        f"accept={manifest['l0_acceptance_rate']*100:.1f}%, wall={manifest['elapsed_s']}s)",
        flush=True,
    )
    return manifest


def run_12task_differentiation_and_stage3_lock(eval_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Stage 1.2: 12-task 5D TLAR cross-transfer, 5-constraint switching, equal-area shape drift & Stage-3 lock."""
    tasks = default_12_concorde_v2_audit_tasks()
    results_by_task: dict[str, dict[str, dict[str, Any]]] = {}
    per_task_summary: dict[str, dict[str, Any]] = {}
    top_designs: dict[str, list[dict[str, Any]]] = {}
    all_dom_classes_seen: set[str] = set()

    for task in tasks:
        t_res = {}
        dom_counts = {c: 0 for c in CONSTRAINT_NAMES_V2}
        dom_counts["UPSTREAM_NUM_FAIL"] = 0
        feas_list = []
        for ev in eval_records:
            r = evaluate_concorde_v2_mission(ev, task).to_dict()
            t_res[ev["design_id"]] = r
            if r["status"] != "OK":
                dom_counts["UPSTREAM_NUM_FAIL"] += 1
            elif r["is_feasible"]:
                feas_list.append((ev, r))
            else:
                dc = r["dominant_constraint"]
                if dc in dom_counts:
                    dom_counts[dc] += 1
        results_by_task[task.task_id] = t_res
        feas_list.sort(key=lambda p: p[1]["fuel_burn_kg"])

        top_designs[task.task_id] = [
            dict(
                design_id=ev["design_id"],
                fuel_burn_kg=r["fuel_burn_kg"],
                MTOW_kg=r["MTOW_kg"],
                LD_cr=r["LD_cr"],
                TOFL_m=r["TOFL_m"],
                SM_low=r["SM_low"],
                SM_cr=r["SM_cr"],
                Cn_beta_cr_per_deg=r["Cn_beta_cr_per_deg"],
                boom_dp_max_pa=r["boom_dp_max_pa"],
                AR=ev["l0"]["geometry_metrics"]["AR"],
                half_span_m=ev["l0"]["geometry_metrics"]["half_span_m"],
                design_19d=ev["l0"]["design_19d"],
            )
            for ev, r in feas_list[:3]
        ]

        phys_dom = {c: dom_counts[c] for c in CONSTRAINT_NAMES_V2}
        tot_inf = sum(phys_dom.values())
        if tot_inf > 0:
            top_c = max(phys_dom, key=lambda k: phys_dom[k])
            all_dom_classes_seen.add(top_c)
            for c, cnt in phys_dom.items():
                if cnt >= max(3, 0.08 * tot_inf):
                    all_dom_classes_seen.add(c)

        n_ok = sum(1 for r in t_res.values() if r["status"] == "OK")
        per_task_summary[task.task_id] = dict(
            task=task.to_dict(),
            n_ok=n_ok,
            n_feasible=len(feas_list),
            feasible_rate=round(len(feas_list) / max(n_ok, 1), 4),
            best_design_id=(feas_list[0][0]["design_id"] if feas_list else None),
            best_fuel_kg=(feas_list[0][1]["fuel_burn_kg"] if feas_list else None),
            best_mtow_kg=(feas_list[0][1]["MTOW_kg"] if feas_list else None),
            best_boom_pa=(feas_list[0][1]["boom_dp_max_pa"] if feas_list else None),
            best_AR=(feas_list[0][0]["l0"]["geometry_metrics"]["AR"] if feas_list else None),
            dominant_infeasible_counts=dom_counts,
            top_dominant_constraint=(max(phys_dom, key=lambda k: phys_dom[k]) if tot_inf > 0 else "NONE"),
        )

    # Cross-task Top-1 transfer matrix
    tids = [t.task_id for t in tasks]
    n_t = len(tids)
    top1_infeas = np.full((n_t, n_t), np.nan)
    top1_deg = np.full((n_t, n_t), np.nan)
    off_pairs = off_infeas = 0
    off_degs = []
    for i, sid in enumerate(tids):
        st = top_designs[sid]
        if not st:
            continue
        d1 = st[0]["design_id"]
        for j, did in enumerate(tids):
            dbest = per_task_summary[did]["best_fuel_kg"]
            if dbest is None:
                continue
            r = results_by_task[did][d1]
            inf = 0.0 if r["is_feasible"] else 1.0
            top1_infeas[i, j] = inf
            if r["is_feasible"]:
                top1_deg[i, j] = (r["fuel_burn_kg"] - dbest) / dbest * 100.0
            if i != j:
                off_pairs += 1
                if inf > 0.5:
                    off_infeas += 1
                elif r["is_feasible"]:
                    off_degs.append(top1_deg[i, j])

    # Equal-area same-Mach optimal shape separation check (Nom vs LowBoom vs ShortField vs HeavyLong @ M=2.02 & M=1.50!)
    same_mach_pairs = [
        ("T06_M202_Nom", "T07_M202_LowBoom80"),
        ("T06_M202_Nom", "T08_M202_ShortField"),
        ("T07_M202_LowBoom80", "T08_M202_ShortField"),
        ("T06_M202_Nom", "T09_M202_HeavyLong"),
        ("T02_M150_ShortField", "T03_M150_LowBoom"),
    ]
    same_mach_sep = []
    for ta, tb in same_mach_pairs:
        a1 = top_designs[ta][0] if top_designs[ta] else None
        b1 = top_designs[tb][0] if top_designs[tb] else None
        if a1 and b1:
            ua = ConcordeDesign19D.from_dict_compat(a1["design_19d"]).to_unit()
            ub = ConcordeDesign19D.from_dict_compat(b1["design_19d"]).to_unit()
            same_mach_sep.append(dict(
                task_a=ta, task_b=tb,
                best_a=a1["design_id"], best_b=b1["design_id"],
                AR_a=round(float(a1["AR"]), 3), AR_b=round(float(b1["AR"]), 3),
                q_cr_a=round(float(a1["design_19d"]["q_cr_kpa"]), 2),
                q_cr_b=round(float(b1["design_19d"]["q_cr_kpa"]), 2),
                f_nose_a=round(float(a1["design_19d"]["f_nose"]), 3),
                f_nose_b=round(float(b1["design_19d"]["f_nose"]), 3),
                distinct=(a1["design_id"] != b1["design_id"]),
                unit_l2_dist=round(float(np.linalg.norm(ua - ub)), 4),
            ))

    # 19D Spearman sensitivity on M=1.50, M=2.02 Nom, M=2.02 Boom, M=2.38
    sens = {}
    ok_evals = [ev for ev in eval_records if ev.get("status") == "OK"]
    if len(ok_evals) >= 20:
        X = np.array([[ev["l0"]["design_19d"][vn] for vn in VAR_NAMES_19D] for ev in ok_evals], dtype=float)
        for tid in ("T02_M150_ShortField", "T06_M202_Nom", "T07_M202_LowBoom80", "T11_M238_HighMach"):
            y_fuel = np.array([results_by_task[tid][ev["design_id"]]["fuel_burn_kg"] or np.nan for ev in ok_evals], dtype=float)
            y_boom = np.array([results_by_task[tid][ev["design_id"]]["boom_dp_max_pa"] or np.nan for ev in ok_evals], dtype=float)
            m = np.isfinite(y_fuel) & np.isfinite(y_boom)
            if np.sum(m) >= 15:
                s_map = {}
                for j, vn in enumerate(VAR_NAMES_19D):
                    rf, pf_v = spearmanr(X[m, j], y_fuel[m])
                    rb, pb_v = spearmanr(X[m, j], y_boom[m])
                    s_map[vn] = dict(
                        rho_fuel=round(float(rf), 4) if np.isfinite(rf) else 0.0,
                        rho_boom=round(float(rb), 4) if np.isfinite(rb) else 0.0,
                    )
                sens[tid] = s_map

    # Gate 1 Stage-3 5-target feasibility lock (Issue #38 Section 2.2)
    stage3_lock = {}
    for tk in official_stage3_5_targets():
        # Check raw 240 source library feasibility AND relaxed-5% fallback if < 2%
        def _feas_stats(t_obj: ConcordeV2TLARTask) -> tuple[int, int, float, float | None, dict[str, int]]:
            n_ok_s = n_f_s = 0
            best_f = None
            dc_s = {c: 0 for c in CONSTRAINT_NAMES_V2}
            for ev in eval_records:
                r = evaluate_concorde_v2_mission(ev, t_obj)
                if r.status != "OK":
                    continue
                n_ok_s += 1
                if r.is_feasible:
                    n_f_s += 1
                    if best_f is None or r.fuel_burn_kg < best_f:
                        best_f = r.fuel_burn_kg
                elif r.dominant_constraint in dc_s:
                    dc_s[r.dominant_constraint] += 1
            return n_ok_s, n_f_s, n_f_s / max(n_ok_s, 1), best_f, dc_s

        n_ok_s, n_f_s, fr_s, bf_s, dc_s = _feas_stats(tk)
        locked_tk = tk
        adjusted = False
        adjust_reason = "PRESET_FEAS_GE_2PCT"
        # NEVER independently alter P3_ADAPT_M202_HiddenShift's 5D tau: it MUST share exact identical 5D tau with P3_ID_M202_Nom!
        if tk.task_id == "P3_ADAPT_M202_HiddenShift":
            nom_locked = stage3_lock.get("P3_ID_M202_Nom", {}).get("locked_task")
            if nom_locked is not None:
                locked_tk = ConcordeV2TLARTask(
                    tk.task_id, float(nom_locked["M_cr"]), float(nom_locked["R_cr_km"]),
                    float(nom_locked["m_pay_kg"]), float(nom_locked["TOFL_max_m"]),
                    float(nom_locked["boom_max_pa"]), tk.V_app_max_ms, tk.split, tk.shift,
                )
            adjust_reason = "PAIRED_EXACT_5D_TAU_WITH_P3_ID_M202_Nom"
            stage3_lock[tk.task_id] = dict(
                preset_task=tk.to_dict(),
                preset_n_feasible=n_f_s, preset_feas_rate=round(fr_s, 4), preset_dom_counts=dc_s,
                locked_task=locked_tk.to_dict(),
                locked_n_feasible=n_f_s, locked_feas_rate=round(fr_s, 4), locked_best_fuel_kg=bf_s,
                adjusted=False, adjust_reason=adjust_reason,
            )
            continue
        if fr_s < 0.02:
            # Per Issue #38 rule: relax range OR boom limit by 5% depending on dominant constraint!
            top_c = max(dc_s, key=lambda k: dc_s[k])
            if top_c == "g5_sonic_boom":
                cand_tk = ConcordeV2TLARTask(
                    tk.task_id, tk.M_cr, tk.R_cr_km, tk.m_pay_kg, tk.TOFL_max_m,
                    round(tk.boom_max_pa * 1.05, 1), tk.V_app_max_ms, tk.split, tk.shift,
                )
                adjust_reason = f"RELAXED_BOOM_5PCT ({tk.boom_max_pa}->{cand_tk.boom_max_pa} Pa)"
            else:
                cand_tk = ConcordeV2TLARTask(
                    tk.task_id, tk.M_cr, round(tk.R_cr_km * 0.95, 0), tk.m_pay_kg, tk.TOFL_max_m,
                    tk.boom_max_pa, tk.V_app_max_ms, tk.split, tk.shift,
                )
                adjust_reason = f"RELAXED_RANGE_5PCT ({tk.R_cr_km}->{cand_tk.R_cr_km} km)"
            n_ok_c, n_f_c, fr_c, bf_c, dc_c = _feas_stats(cand_tk)
            locked_tk = cand_tk
            adjusted = True
            stage3_lock[tk.task_id] = dict(
                preset_task=tk.to_dict(),
                preset_n_feasible=n_f_s, preset_feas_rate=round(fr_s, 4), preset_dom_counts=dc_s,
                locked_task=locked_tk.to_dict(),
                locked_n_feasible=n_f_c, locked_feas_rate=round(fr_c, 4), locked_best_fuel_kg=bf_c,
                adjusted=adjusted, adjust_reason=adjust_reason,
            )
        else:
            stage3_lock[tk.task_id] = dict(
                preset_task=tk.to_dict(),
                preset_n_feasible=n_f_s, preset_feas_rate=round(fr_s, 4), preset_dom_counts=dc_s,
                locked_task=locked_tk.to_dict(),
                locked_n_feasible=n_f_s, locked_feas_rate=round(fr_s, 4), locked_best_fuel_kg=bf_s,
                adjusted=adjusted, adjust_reason=adjust_reason,
            )

    top1_infeas_rate = off_infeas / max(off_pairs, 1)
    distinct_top_dom = sorted({v["top_dominant_constraint"] for v in per_task_summary.values() if v["top_dominant_constraint"] != "NONE"})
    unique_best_designs = sorted({v["best_design_id"] for v in per_task_summary.values() if v["best_design_id"] is not None})

    return dict(
        schema="concorde_v2_task_diff_audit_v1",
        generated_at=now_iso(),
        n_tasks=len(tasks),
        task_ids=tids,
        per_task=per_task_summary,
        top_designs=top_designs,
        cross_task_transfer=dict(
            off_diag_pairs=off_pairs,
            off_diag_top1_infeas_count=off_infeas,
            off_diag_top1_infeas_rate=round(top1_infeas_rate, 4),
            off_diag_top1_deg_mean_pct=(round(float(np.mean(off_degs)), 3) if off_degs else None),
            off_diag_top1_deg_max_pct=(round(float(np.max(off_degs)), 3) if off_degs else None),
            top1_infeas_matrix=[[None if np.isnan(v) else float(v) for v in row] for row in top1_infeas],
            top1_deg_pct_matrix=[[None if np.isnan(v) else round(float(v), 3) for v in row] for row in top1_deg],
        ),
        same_mach_separation=same_mach_sep,
        unique_best_designs=unique_best_designs,
        distinct_top_dominant_constraints=distinct_top_dom,
        all_active_constraints_seen=sorted(all_dom_classes_seen),
        sensitivity_19d=sens,
        stage3_targets_locked=stage3_lock,
        gate1_checks=dict(
            cross_task_infeas_ge_25pct=(top1_infeas_rate >= 0.25),
            all_5_constraints_active=(len(all_dom_classes_seen) == 5),
            same_mach_shape_separated=any(s["distinct"] for s in same_mach_sep),
        ),
    )


def export_source240_v2_tables(eval_records: list[dict[str, Any]], out_dir: Path) -> dict[str, Any]:
    rows = []
    av_rows = []
    status_counts: dict[str, int] = {}
    by_mach: dict[str, dict[str, Any]] = {}
    t_l0 = t_bool = t_gmsh = t_gmsh_c = t_su2 = t_su2_c = 0.0
    hits = new_runs = fallbacks = 0

    for ev in eval_records:
        ti = ev.get("timing", {})
        t_l0 += float(ti.get("l0_s", 0.0))
        t_bool += float(ti.get("boolean_s", 0.0))
        t_gmsh += float(ti.get("gmsh_s", 0.0))
        t_gmsh_c += float(ti.get("gmsh_core_s", 0.0))
        t_su2 += float(ti.get("su2_wall_s", 0.0))
        t_su2_c += float(ti.get("su2_core_s", 0.0))
        hits += int(ti.get("cache_hits", 0))
        new_runs += int(ti.get("new_su2_runs", 0))

        d19 = ev["l0"]["design_19d"]
        gm = ev["l0"].get("geometry_metrics") or {}
        m_tets = ev["mesh"]["mesh"]["volume_tets"] if (ev.get("mesh") and ev["mesh"].get("mesh")) else None

        # Export compact 6-Mach volume sonic-boom geometry features per design!
        av = ev.get("mach_plane_av") or {}
        av_f = av.get("av_features") or {}
        if av_f:
            arow = dict(
                design_id=ev["design_id"], geom_key=ev["geom_key"], design_status=ev["status"],
                full_volume_m3=av.get("full_volume_m3"), full_surface_area_m2=av.get("full_surface_area_m2"),
                S_ref_full_m2=gm.get("S_ref_full_m2"), half_span_m=gm.get("half_span_m"), AR=gm.get("AR"),
            )
            for mk, fd in av_f.items():
                tag = mk.replace(".", "")
                arow[f"A_V_max_M{tag}"] = fd.get("A_V_max_m2")
                arow[f"nose_slope_max_M{tag}"] = fd.get("nose_slope_max_m")
            arow.update(d19)
            av_rows.append(arow)

        for c in ev.get("cases", []):
            cs = c["status"]
            status_counts[cs] = status_counts.get(cs, 0) + 1
            if c.get("fallback_triggered"):
                fallbacks += 1
            mk = f"{float(c['mach']):.2f}"
            bm = by_mach.setdefault(mk, dict(total=0, ok=0, diverged=0, unconverged=0, fallbacks=0, elapsed_s=[]))
            bm["total"] += 1
            if cs == "OK":
                bm["ok"] += 1
            elif cs == "CFD_DIVERGED":
                bm["diverged"] += 1
            else:
                bm["unconverged"] += 1
            if c.get("fallback_triggered"):
                bm["fallbacks"] += 1
            bm["elapsed_s"].append(float(c.get("elapsed_s", 0.0)))

            row = dict(
                design_id=ev["design_id"], geom_key=ev["geom_key"], full_key=ev["full_key"],
                design_status=ev["status"], lc_airframe=ev["lc_airframe"], volume_tets=m_tets,
                mach=c["mach"], altitude_m=c["altitude_m"], aoa_deg=c["aoa_deg"], regime=c["regime"],
                recipe=c["recipe"], warm_started=c["warm_started"], fallback_triggered=c["fallback_triggered"],
                case_status=cs, iterations=c["iterations"], elapsed_s=c["elapsed_s"], core_s=c["core_s"],
                cache_hit=c["cache_hit"], CL=c["CL"], CD_pressure=c["CD_pressure"],
                CD_friction=c["CD_friction"], CD_total=c["CD_total"], LD_total=c["LD_total"],
                CMy=c["CMy"], rms_last=c["rms_last"],
                S_ref_full_m2=gm.get("S_ref_full_m2"), half_span_m=gm.get("half_span_m"),
                AR=gm.get("AR"), mac_m=gm.get("mac_m"),
                usable_fuel_kg=gm.get("usable_fuel_kg"), cabin_vol_m3=gm.get("cabin_vol_m3"),
                S_vtail_m2=gm.get("S_vtail_m2"),
                est_full_wetted_area_m2=gm.get("est_full_wetted_area_m2"),
            )
            row.update(d19)
            rows.append(row)

    df = pd.DataFrame(rows)
    df_av = pd.DataFrame(av_rows)
    out_dir.mkdir(parents=True, exist_ok=True)
    pq_p = out_dir / "source_240_concorde_v2.parquet"
    csv_p = out_dir / "source_240_concorde_v2.csv"
    av_p = out_dir / "source_240_av_features_v2.parquet"
    av_csv = out_dir / "source_240_av_features_v2.csv"
    df.to_parquet(pq_p, index=False)
    df.to_csv(csv_p, index=False)
    df_av.to_parquet(av_p, index=False)
    df_av.to_csv(av_csv, index=False)

    for mk, bm in by_mach.items():
        es = bm.pop("elapsed_s")
        bm["pass_rate"] = round(bm["ok"] / max(bm["total"], 1), 4)
        bm["mean_elapsed_s"] = round(float(np.mean(es)), 2) if es else 0.0

    n_designs = len(eval_records)
    n_mesh_ok = sum(1 for e in eval_records if e["status"] not in ("MESH_FAIL", "L0_FAIL"))
    n_cases = len(rows)
    n_ok = status_counts.get("OK", 0)
    audit = dict(
        schema="concorde_v2_source_240_audit_v1",
        generated_at=now_iso(),
        S_ref_fixed_m2=S_REF_FIXED,
        n_designs=n_designs,
        n_designs_mesh_ok=n_mesh_ok,
        mesh_success_rate=round(n_mesh_ok / max(n_designs, 1), 4),
        n_designs_all_ok=sum(1 for e in eval_records if e["status"] == "OK"),
        n_designs_mesh_fail=sum(1 for e in eval_records if e["status"] == "MESH_FAIL"),
        n_cases_total=n_cases,
        n_cases_ok=n_ok,
        strict_convergence_rate=round(n_ok / max(n_cases, 1), 4),
        fallback_count=fallbacks,
        case_status_counts=status_counts,
        by_mach=by_mach,
        av_machs=list(BOOM_AV_MACHS),
        n_av_feature_rows=len(df_av),
        compute_cost=dict(
            l0_s=round(t_l0, 2), boolean_s=round(t_bool, 2),
            gmsh_s=round(t_gmsh, 2), gmsh_core_s=round(t_gmsh_c, 2),
            su2_wall_s=round(t_su2, 2), su2_core_s=round(t_su2_c, 2),
            total_core_hours=round((t_l0 + t_bool + t_gmsh_c + t_su2_c) / 3600.0, 3),
            cache_hits=hits, new_su2_runs=new_runs,
        ),
        files=dict(
            parquet=str(pq_p.relative_to(HERE)).replace("\\", "/"),
            csv=str(csv_p.relative_to(HERE)).replace("\\", "/"),
            av_parquet=str(av_p.relative_to(HERE)).replace("\\", "/"),
        ),
    )
    (out_dir / "dataset_audit_concorde_v2.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
    return audit


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 1: Equal-Area 19D Concorde 240x11 SU2 Source Library & Audit")
    ap.add_argument("--n-designs", type=int, default=240)
    ap.add_argument("--lc-airframe", type=float, default=0.36)
    ap.add_argument("--concurrent", type=int, default=6, help="Concurrent designs (concurrent * ranks <= 28)")
    ap.add_argument("--ranks", type=int, default=4, help="MPI ranks per SU2 job")
    ap.add_argument("--gmsh-threads", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--resample", action="store_true")
    args = ap.parse_args()

    ds_dir = HERE / "datasets"
    val_dir = HERE / "validation"
    run_dir = HERE / "runs" / "source240"
    eval_dir = run_dir / "evals"
    for d in (ds_dir, val_dir, run_dir, eval_dir):
        d.mkdir(parents=True, exist_ok=True)

    manifest_p = ds_dir / "source_240_manifest_v2.json"
    if args.resample or not manifest_p.is_file():
        manifest = sample_240_equal_area_manifest(ds_dir, n_total=args.n_designs)
    else:
        manifest = json.loads(manifest_p.read_text(encoding="utf-8"))

    designs = manifest["designs"][:args.limit] if args.limit > 0 else manifest["designs"]

    runner = SU2ConcordeV2Runner(
        cache_dir=run_dir / "su2_cache",
        work_dir=run_dir / "su2_work",
        ledger_path=run_dir / "source240_su2_ledger.jsonl",
        ranks=args.ranks,
        gmsh_threads=args.gmsh_threads,
        lc_airframe=args.lc_airframe,
        use_warm_start=True,
    )

    t0 = time.perf_counter()

    def _eval_one(item: dict[str, Any]) -> dict[str, Any]:
        did = item["design_id"]
        ep_p = eval_dir / f"{did}.json"
        if ep_p.is_file():
            ex = json.loads(ep_p.read_text(encoding="utf-8"))
            if abs(float(ex.get("lc_airframe", -1)) - args.lc_airframe) < 1e-4 and ex.get("n_cases_total") == 11:
                return ex
        d = ConcordeDesign19D.from_dict_compat(item["design_19d"])
        res = runner.evaluate_design(d, design_id=did, mach_grid=SOURCE_240_MACH_GRID, lc_override=args.lc_airframe)
        tmp = ep_p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(res, indent=1), encoding="utf-8")
        tmp.replace(ep_p)
        return res

    print(
        f"[STAGE 1.1] Launching {len(designs)} equal-area 19D designs x 11 SU2 = {len(designs)*11} SU2 runs "
        f"(lc={args.lc_airframe:.2f}m, concurrent={args.concurrent}, ranks={args.ranks})",
        flush=True,
    )
    records: list[dict[str, Any]] = []
    done = 0
    min_free_ram_gib = get_free_ram_gib()
    with ThreadPoolExecutor(max_workers=args.concurrent) as ex:
        futs = {ex.submit(_eval_one, it): it["design_id"] for it in designs}
        for f in as_completed(futs):
            res = f.result()
            records.append(res)
            done += 1
            fr = get_free_ram_gib()
            if fr > 0 and (min_free_ram_gib <= 0 or fr < min_free_ram_gib):
                min_free_ram_gib = fr
            if done % 10 == 0 or done == len(designs):
                ok_c = sum(r.get("n_cases_ok", 0) for r in records)
                tot_c = sum(r.get("n_cases_total", 0) for r in records)
                m_ok = sum(1 for r in records if r.get("status") not in ("MESH_FAIL", "L0_FAIL"))
                print(
                    f"[STAGE 1.1] {done:3d}/{len(designs)} done | mesh_ok={m_ok}/{done} ({m_ok/done*100:.1f}%) | "
                    f"su2_ok={ok_c}/{tot_c} ({ok_c/max(tot_c,1)*100:.2f}%) | "
                    f"freeRAM={fr:.2f}GiB (min={min_free_ram_gib:.2f}GiB) | elapsed={(time.perf_counter()-t0)/60:.1f} min",
                    flush=True,
                )

    records.sort(key=lambda r: r["design_id"])
    ds_audit = export_source240_v2_tables(records, ds_dir)
    # Also compute exact cumulative SU2 ledger totals (accounts cleanly for any resumed partial designs!)
    ledger_p = run_dir / "source240_su2_ledger.jsonl"
    if ledger_p.is_file():
        l_recs = [json.loads(l) for l in ledger_p.read_text(encoding="utf-8").splitlines() if l.strip()]
        l_su2 = [r for r in l_recs if r.get("event") == "SU2_CASE"]
        ds_audit["compute_cost"]["ledger_new_su2_runs"] = len(l_su2)
        ds_audit["compute_cost"]["ledger_su2_core_hours"] = round(sum(float(r.get("core_s", 0.0)) for r in l_su2) / 3600.0, 3)
        ds_audit["compute_cost"]["total_core_hours"] = round(
            (ds_audit["compute_cost"]["l0_s"] + ds_audit["compute_cost"]["boolean_s"] + ds_audit["compute_cost"]["gmsh_core_s"]) / 3600.0
            + ds_audit["compute_cost"]["ledger_su2_core_hours"],
            3,
        )
    ds_audit["min_free_ram_gib"] = round(min_free_ram_gib, 3)
    ds_audit["wall_time_s"] = round(time.perf_counter() - t0, 2)
    (ds_dir / "dataset_audit_concorde_v2.json").write_text(json.dumps(ds_audit, indent=2), encoding="utf-8")

    diff_audit = run_12task_differentiation_and_stage3_lock(records)
    (val_dir / "task_diff_audit_v2.json").write_text(json.dumps(diff_audit, indent=2), encoding="utf-8")

    print("\n=== STAGE 1.1 DATASET AUDIT ===", flush=True)
    print(json.dumps(ds_audit, indent=2), flush=True)
    print("\n=== STAGE 1.2 DIFFERENTIATION & STAGE 3 LOCK AUDIT ===", flush=True)
    print("cross_task_transfer:", json.dumps(diff_audit["cross_task_transfer"], indent=2), flush=True)
    print("same_mach_separation:", json.dumps(diff_audit["same_mach_separation"], indent=2), flush=True)
    print("distinct_top_dominant_constraints:", diff_audit["distinct_top_dominant_constraints"], flush=True)
    print("all_active_constraints_seen:", diff_audit["all_active_constraints_seen"], flush=True)
    print("stage3_targets_locked:", json.dumps(diff_audit["stage3_targets_locked"], indent=2), flush=True)
    print("gate1_checks:", diff_audit["gate1_checks"], flush=True)


if __name__ == "__main__":
    main()
