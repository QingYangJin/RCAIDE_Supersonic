# -*- coding: utf-8 -*-
"""Stage 1: Concorde 240-Config x 11-Case (= 2,640 SU2) Shared Source Library & 12-Task Differentiation Audit (Issue #36 v1.1).

Pipeline:
  1.1a Sample 240 L0-valid & manifold3d-verified 22D Concorde configs:
       - CON240_000: Production Concorde baseline (C_BASE_000)
       - CON240_001..015: 15 physical-corner anchors spanning Ma 1.2-2.4, widebody payload, short TOFL, reflex trim
       - CON240_016..239: 224 scrambled Sobol configs (12 points per geometric dim across 20D)
  1.1b Run 240 x 11 = 2,640 steady half-model SU2 8.5.0 runs at locked lc_prod with crash-resume,
       content-addressed caching, Parquet/CSV export (`datasets/source_240_concorde.parquet`).
  1.2  Run 12-task 4D TLAR cross-task transfer, 4-class active constraint switching, same-Mach shape separation,
       and 22D physical sensitivity audit (`validation/task_diff_audit_concorde.json`) + Gate 1 check.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
import json
import math
from pathlib import Path
import sys
import time
from typing import Any


def get_free_ram_gib() -> float:
    """Query Windows available physical memory in GiB (zero external deps)."""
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

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from scipy.stats.qmc import Sobol

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from concorde_airframe_22d import BOUNDS_22D, ConcordeDesign22D, VAR_NAMES
from l0_gate_concorde import evaluate_l0_gate_concorde
from mission_concorde_4d import CONSTRAINT_NAMES, ConcordeTLARTask, evaluate_concorde_mission
from su2_concorde_runner import SOURCE_240_MACH_GRID, SU2ConcordeRunner, now_iso


def build_15_concorde_anchors() -> list[tuple[str, ConcordeDesign22D]]:
    """15 physical-corner anchors spanning Ma 1.2-2.4, payload/cabin, TOFL, transonic pinch & tailless trim."""
    return [
        # 1-3: Low-supersonic Ma 1.2-1.5 (higher span, gentler mid sweep, higher BPR VCE, short TOFL)
        ("anchor_low_sup_high_span_vce", ConcordeDesign22D(
            L_fuse_m=58.0, D_fuse_m=3.10, f_nose=0.19, k_area_waist=0.06,
            x_root_frac=0.22, half_span_m=17.2, c_root_frac=0.46,
            sweep_in_deg=68.0, sweep_mid_deg=44.0, sweep_tip_deg=55.0,
            eta_kink1=0.36, c_kink1_ratio=0.48, te_sweep_deg=4.0,
            tc_root=0.042, tc_tip_ratio=0.76, cst_camber_in=0.012, cst_camber_out=0.018,
            cst_thick_pos=0.42, twist_washout_deg=-3.5, S_vtail_ratio=0.090,
            TW_sl_reheat=0.39, BPR_cycle=0.75,
        )),
        ("anchor_low_sup_short_tofl", ConcordeDesign22D(
            L_fuse_m=56.0, D_fuse_m=2.95, f_nose=0.18, k_area_waist=0.04,
            x_root_frac=0.21, half_span_m=16.5, c_root_frac=0.50,
            sweep_in_deg=69.0, sweep_mid_deg=45.0, sweep_tip_deg=56.0,
            eta_kink1=0.40, c_kink1_ratio=0.46, te_sweep_deg=3.0,
            tc_root=0.040, tc_tip_ratio=0.78, cst_camber_in=0.016, cst_camber_out=0.022,
            cst_thick_pos=0.40, twist_washout_deg=-4.0, S_vtail_ratio=0.095,
            TW_sl_reheat=0.45, BPR_cycle=0.55,
        )),
        ("anchor_low_sup_high_bpr", ConcordeDesign22D(
            L_fuse_m=60.0, D_fuse_m=3.20, f_nose=0.20, k_area_waist=0.08,
            x_root_frac=0.23, half_span_m=15.8, c_root_frac=0.48,
            sweep_in_deg=70.0, sweep_mid_deg=47.0, sweep_tip_deg=58.0,
            eta_kink1=0.42, c_kink1_ratio=0.45, te_sweep_deg=2.0,
            tc_root=0.038, tc_tip_ratio=0.74, cst_camber_in=0.010, cst_camber_out=0.015,
            cst_thick_pos=0.44, twist_washout_deg=-3.0, S_vtail_ratio=0.092,
            TW_sl_reheat=0.41, BPR_cycle=1.05,
        )),
        # 4-6: Widebody heavy-payload & long-range tank configurations (large D_fuse, L_fuse, thick wing tank)
        ("anchor_widebody_heavy_pay", ConcordeDesign22D(
            L_fuse_m=70.0, D_fuse_m=3.65, f_nose=0.20, k_area_waist=0.10,
            x_root_frac=0.22, half_span_m=14.8, c_root_frac=0.52,
            sweep_in_deg=73.0, sweep_mid_deg=52.0, sweep_tip_deg=64.0,
            eta_kink1=0.46, c_kink1_ratio=0.45, te_sweep_deg=2.0,
            tc_root=0.038, tc_tip_ratio=0.75, cst_camber_in=0.008, cst_camber_out=0.014,
            cst_thick_pos=0.46, twist_washout_deg=-2.8, S_vtail_ratio=0.100,
            TW_sl_reheat=0.42, BPR_cycle=0.18,
        )),
        ("anchor_long_range_tank", ConcordeDesign22D(
            L_fuse_m=68.0, D_fuse_m=3.25, f_nose=0.22, k_area_waist=0.12,
            x_root_frac=0.21, half_span_m=14.2, c_root_frac=0.56,
            sweep_in_deg=74.0, sweep_mid_deg=54.0, sweep_tip_deg=66.0,
            eta_kink1=0.48, c_kink1_ratio=0.44, te_sweep_deg=1.0,
            tc_root=0.042, tc_tip_ratio=0.78, cst_camber_in=0.006, cst_camber_out=0.012,
            cst_thick_pos=0.48, twist_washout_deg=-2.5, S_vtail_ratio=0.095,
            TW_sl_reheat=0.40, BPR_cycle=0.12,
        )),
        ("anchor_compact_light_biz", ConcordeDesign22D(
            L_fuse_m=54.0, D_fuse_m=2.72, f_nose=0.22, k_area_waist=0.06,
            x_root_frac=0.22, half_span_m=11.4, c_root_frac=0.53,
            sweep_in_deg=73.0, sweep_mid_deg=53.0, sweep_tip_deg=65.0,
            eta_kink1=0.46, c_kink1_ratio=0.42, te_sweep_deg=2.0,
            tc_root=0.032, tc_tip_ratio=0.75, cst_camber_in=0.005, cst_camber_out=0.010,
            cst_thick_pos=0.48, twist_washout_deg=-2.5, S_vtail_ratio=0.090,
            TW_sl_reheat=0.38, BPR_cycle=0.15,
        )),
        # 7-9: Classic Ma 2.0-2.2 Concorde refined variants (area-rule waisting, camber/reflex, high thrust)
        ("anchor_m20_arearule_waist", ConcordeDesign22D(
            L_fuse_m=63.0, D_fuse_m=3.00, f_nose=0.23, k_area_waist=0.24,
            x_root_frac=0.23, half_span_m=13.2, c_root_frac=0.54,
            sweep_in_deg=74.5, sweep_mid_deg=55.0, sweep_tip_deg=67.0,
            eta_kink1=0.48, c_kink1_ratio=0.42, te_sweep_deg=2.0,
            tc_root=0.031, tc_tip_ratio=0.74, cst_camber_in=0.005, cst_camber_out=0.010,
            cst_thick_pos=0.50, twist_washout_deg=-2.8, S_vtail_ratio=0.095,
            TW_sl_reheat=0.40, BPR_cycle=0.09,
        )),
        ("anchor_m20_high_tw_pinch", ConcordeDesign22D(
            L_fuse_m=64.0, D_fuse_m=3.15, f_nose=0.21, k_area_waist=0.14,
            x_root_frac=0.22, half_span_m=13.8, c_root_frac=0.54,
            sweep_in_deg=74.0, sweep_mid_deg=53.0, sweep_tip_deg=65.0,
            eta_kink1=0.47, c_kink1_ratio=0.43, te_sweep_deg=3.0,
            tc_root=0.034, tc_tip_ratio=0.76, cst_camber_in=0.008, cst_camber_out=0.015,
            cst_thick_pos=0.47, twist_washout_deg=-3.2, S_vtail_ratio=0.098,
            TW_sl_reheat=0.46, BPR_cycle=0.08,
        )),
        ("anchor_m21_aft_thick_biconvex", ConcordeDesign22D(
            L_fuse_m=65.0, D_fuse_m=3.05, f_nose=0.24, k_area_waist=0.18,
            x_root_frac=0.23, half_span_m=13.0, c_root_frac=0.55,
            sweep_in_deg=75.0, sweep_mid_deg=56.0, sweep_tip_deg=68.0,
            eta_kink1=0.49, c_kink1_ratio=0.41, te_sweep_deg=1.0,
            tc_root=0.029, tc_tip_ratio=0.75, cst_camber_in=0.002, cst_camber_out=0.006,
            cst_thick_pos=0.56, twist_washout_deg=-2.0, S_vtail_ratio=0.095,
            TW_sl_reheat=0.43, BPR_cycle=0.07,
        )),
        # 10-12: High-supersonic Ma 2.3-2.45 slender low-wave-drag Mach-cone geometries
        ("anchor_m24_slender_arrow", ConcordeDesign22D(
            L_fuse_m=69.0, D_fuse_m=2.95, f_nose=0.27, k_area_waist=0.22,
            x_root_frac=0.23, half_span_m=12.4, c_root_frac=0.54,
            sweep_in_deg=77.5, sweep_mid_deg=61.0, sweep_tip_deg=70.0,
            eta_kink1=0.48, c_kink1_ratio=0.40, te_sweep_deg=2.0,
            tc_root=0.026, tc_tip_ratio=0.78, cst_camber_in=0.000, cst_camber_out=0.004,
            cst_thick_pos=0.55, twist_washout_deg=-1.8, S_vtail_ratio=0.105,
            TW_sl_reheat=0.45, BPR_cycle=0.06,
        )),
        ("anchor_m24_high_range_tank", ConcordeDesign22D(
            L_fuse_m=72.0, D_fuse_m=3.18, f_nose=0.26, k_area_waist=0.16,
            x_root_frac=0.22, half_span_m=13.4, c_root_frac=0.55,
            sweep_in_deg=77.0, sweep_mid_deg=59.0, sweep_tip_deg=69.0,
            eta_kink1=0.47, c_kink1_ratio=0.42, te_sweep_deg=2.5,
            tc_root=0.030, tc_tip_ratio=0.75, cst_camber_in=0.002, cst_camber_out=0.008,
            cst_thick_pos=0.52, twist_washout_deg=-2.2, S_vtail_ratio=0.102,
            TW_sl_reheat=0.46, BPR_cycle=0.06,
        )),
        ("anchor_m23_sharp_thin", ConcordeDesign22D(
            L_fuse_m=66.0, D_fuse_m=2.88, f_nose=0.25, k_area_waist=0.20,
            x_root_frac=0.24, half_span_m=12.2, c_root_frac=0.52,
            sweep_in_deg=76.5, sweep_mid_deg=58.0, sweep_tip_deg=68.0,
            eta_kink1=0.46, c_kink1_ratio=0.42, te_sweep_deg=3.0,
            tc_root=0.025, tc_tip_ratio=0.80, cst_camber_in=-0.002, cst_camber_out=0.002,
            cst_thick_pos=0.54, twist_washout_deg=-1.5, S_vtail_ratio=0.100,
            TW_sl_reheat=0.44, BPR_cycle=0.07,
        )),
        # 13-15: Stability & tailless trim boundary probes (reflex camber, forward/aft wing, swept TE)
        ("anchor_reflex_trim_probe", ConcordeDesign22D(
            L_fuse_m=62.5, D_fuse_m=3.05, f_nose=0.21, k_area_waist=0.10,
            x_root_frac=0.20, half_span_m=13.5, c_root_frac=0.54,
            sweep_in_deg=73.5, sweep_mid_deg=53.0, sweep_tip_deg=64.0,
            eta_kink1=0.45, c_kink1_ratio=0.43, te_sweep_deg=-4.0,
            tc_root=0.034, tc_tip_ratio=0.76, cst_camber_in=-0.006, cst_camber_out=-0.010,
            cst_thick_pos=0.48, twist_washout_deg=-4.2, S_vtail_ratio=0.110,
            TW_sl_reheat=0.40, BPR_cycle=0.12,
        )),
        ("anchor_pos_camber_fwd_wing", ConcordeDesign22D(
            L_fuse_m=61.0, D_fuse_m=3.10, f_nose=0.19, k_area_waist=0.08,
            x_root_frac=0.18, half_span_m=14.0, c_root_frac=0.53,
            sweep_in_deg=72.0, sweep_mid_deg=50.0, sweep_tip_deg=62.0,
            eta_kink1=0.44, c_kink1_ratio=0.44, te_sweep_deg=6.0,
            tc_root=0.036, tc_tip_ratio=0.76, cst_camber_in=0.022, cst_camber_out=0.028,
            cst_thick_pos=0.43, twist_washout_deg=-2.0, S_vtail_ratio=0.085,
            TW_sl_reheat=0.39, BPR_cycle=0.25,
        )),
        ("anchor_aft_wing_large_fin", ConcordeDesign22D(
            L_fuse_m=64.0, D_fuse_m=3.20, f_nose=0.23, k_area_waist=0.12,
            x_root_frac=0.26, half_span_m=13.0, c_root_frac=0.50,
            sweep_in_deg=74.0, sweep_mid_deg=55.0, sweep_tip_deg=65.0,
            eta_kink1=0.46, c_kink1_ratio=0.44, te_sweep_deg=-3.0,
            tc_root=0.035, tc_tip_ratio=0.78, cst_camber_in=0.004, cst_camber_out=0.010,
            cst_thick_pos=0.49, twist_washout_deg=-1.0, S_vtail_ratio=0.125,
            TW_sl_reheat=0.42, BPR_cycle=0.14,
        )),
    ]


def default_12_concorde_audit_tasks() -> list[ConcordeTLARTask]:
    """12 representative 4D TLAR tasks spanning Ma 1.30-2.40 including same-Mach contrasting pairs."""
    return [
        # Low-supersonic (Ma 1.30 & 1.50): contrasting short-field vs heavy-payload
        ConcordeTLARTask("T01_M130_ShortField",    1.30, 4800.0, 10500.0, 2600.0, split="audit"),
        ConcordeTLARTask("T02_M150_ShortField",    1.50, 5000.0, 11000.0, 2750.0, split="audit"),
        ConcordeTLARTask("T03_M150_WidebodyPay",   1.50, 5600.0, 16500.0, 3350.0, split="audit"),
        # Mid-supersonic (Ma 1.80): balanced vs long-range
        ConcordeTLARTask("T04_M180_Balanced",      1.80, 5800.0, 12500.0, 3200.0, split="audit"),
        ConcordeTLARTask("T05_M180_LongHeavy",     1.80, 7200.0, 15500.0, 3450.0, split="audit"),
        # Classic Concorde Mach 2.02: 3 SAME-MACH tasks with contrasting payload/TOFL/range!
        ConcordeTLARTask("T06_M202_ConcordeNom",   2.02, 6200.0, 13000.0, 3550.0, split="audit"),
        ConcordeTLARTask("T07_M202_ShortField",    2.02, 5400.0, 11000.0, 2750.0, split="audit"),
        ConcordeTLARTask("T08_M202_HeavyWidebody", 2.02, 6600.0, 17000.0, 3550.0, split="audit"),
        # Upper-core Mach 2.10-2.20
        ConcordeTLARTask("T09_M210_HeavyLong",     2.10, 7100.0, 15800.0, 3150.0, split="audit"),
        ConcordeTLARTask("T10_M220_FastRange",     2.20, 7000.0, 12000.0, 3400.0, split="audit"),
        # High-supersonic Mach 2.38-2.40
        ConcordeTLARTask("T11_M238_HighMachOOD",   2.38, 7600.0, 12500.0, 3600.0, split="audit"),
        ConcordeTLARTask("T12_M240_ExtremeFast",   2.40, 6500.0, 10000.0, 3300.0, split="audit"),
    ]


def sample_240_manifest(out_dir: Path, n_total: int = 240, seed: int = 20261225) -> dict[str, Any]:
    """Generate 240 L0-valid + manifold3d-verified 22D Concorde configs (1 base + 15 anchors + 224 Sobol)."""
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    accepted: list[dict[str, Any]] = []
    seen_geom: set[str] = set()
    fail_counts: dict[str, int] = {}
    proposed = 0

    def try_add(d: ConcordeDesign22D, source: str, tag: str) -> bool:
        nonlocal proposed
        gkey = d.geom_key()
        if gkey in seen_geom:
            return False
        proposed += 1
        rep = evaluate_l0_gate_concorde(d, verify_manifold=False)
        if not rep.passed:
            for k, ok in rep.checks.items():
                if not ok:
                    fail_counts[k] = fail_counts.get(k, 0) + 1
            return False
        rep_m = evaluate_l0_gate_concorde(d, verify_manifold=True)
        if not rep_m.passed:
            fail_counts["manifold_watertight"] = fail_counts.get("manifold_watertight", 0) + 1
            return False
        seen_geom.add(gkey)
        idx = len(accepted)
        accepted.append(dict(
            design_id=f"CON240_{idx:03d}",
            source=source,
            tag=tag,
            geom_key=gkey,
            full_key=d.full_key(),
            design_22d=d.to_dict(),
            geometry_metrics=rep_m.geometry_metrics,
        ))
        return True

    assert try_add(ConcordeDesign22D(), "baseline", "C_BASE_000"), "Baseline C_BASE_000 failed L0!"
    for tag, d_anc in build_15_concorde_anchors():
        ok = try_add(d_anc, "anchor", tag)
        if not ok:
            print(f"[WARN] Anchor {tag} rejected by L0; check geometry bounds!", flush=True)

    sobol = Sobol(d=22, scramble=True, seed=seed)
    batch_u = sobol.random(8192)
    cursor = 0
    while len(accepted) < n_total:
        if cursor >= len(batch_u):
            batch_u = sobol.random(8192)
            cursor = 0
        u = batch_u[cursor]
        cursor += 1
        d_cand = ConcordeDesign22D.from_unit(u)
        try_add(d_cand, "sobol", f"sobol_{cursor}")

    manifest = dict(
        schema="concorde_source_240_manifest_v1",
        generated_at=now_iso(),
        n_designs=len(accepted),
        n_proposed=proposed,
        l0_acceptance_rate=round(len(accepted) / max(proposed, 1), 4),
        l0_reject_counts=fail_counts,
        elapsed_s=round(time.perf_counter() - t0, 2),
        designs=accepted,
    )
    (out_dir / "source_240_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    pd.DataFrame([dict(design_id=x["design_id"], source=x["source"], tag=x["tag"], **x["design_22d"]) for x in accepted]).to_csv(
        out_dir / "source_240_manifest.csv", index=False
    )
    print(
        f"[STAGE 1.1a] Sampled {len(accepted)}/{n_total} L0+manifold-valid Concorde 22D configs "
        f"(proposed={proposed}, accept_rate={manifest['l0_acceptance_rate']*100:.1f}%, wall={manifest['elapsed_s']}s)",
        flush=True,
    )
    return manifest


def run_12task_differentiation_audit(eval_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Stage 1.2: 12-task cross-transfer matrix, 4-class active constraint switching, same-Mach drift & 22D sensitivity."""
    tasks = default_12_concorde_audit_tasks()
    results_by_task: dict[str, dict[str, dict[str, Any]]] = {}
    per_task_summary: dict[str, dict[str, Any]] = {}
    top_designs: dict[str, list[dict[str, Any]]] = {}
    all_dom_classes_seen: set[str] = set()

    for task in tasks:
        t_res = {}
        dom_counts = {c: 0 for c in CONSTRAINT_NAMES}
        dom_counts["UPSTREAM_NUM_FAIL"] = 0
        feas_list = []
        for ev in eval_records:
            r = evaluate_concorde_mission(ev, task).to_dict()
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
                SM_cr=r["SM_cr"],
                design_22d=ev["l0"]["design_22d"],
            )
            for ev, r in feas_list[:3]
        ]

        # Dominant infeasible constraint for this task
        phys_dom = {c: dom_counts[c] for c in CONSTRAINT_NAMES}
        if sum(phys_dom.values()) > 0:
            top_c = max(phys_dom, key=lambda k: phys_dom[k])
            all_dom_classes_seen.add(top_c)
            # Also track all constraints with significant (>10%) activation share
            tot_inf = sum(phys_dom.values())
            for c, cnt in phys_dom.items():
                if cnt >= max(3, 0.10 * tot_inf):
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
            dominant_infeasible_counts=dom_counts,
            top_dominant_constraint=(max(phys_dom, key=lambda k: phys_dom[k]) if sum(phys_dom.values()) > 0 else "NONE"),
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

    # Same-Mach optimal shape separation check (Ma=2.02 trio & Ma=1.50 pair)
    same_mach_pairs = [
        ("T06_M202_ConcordeNom", "T07_M202_ShortField"),
        ("T06_M202_ConcordeNom", "T08_M202_HeavyWidebody"),
        ("T07_M202_ShortField", "T08_M202_HeavyWidebody"),
        ("T02_M150_ShortField", "T03_M150_WidebodyPay"),
    ]
    same_mach_sep = []
    for ta, tb in same_mach_pairs:
        a1 = top_designs[ta][0] if top_designs[ta] else None
        b1 = top_designs[tb][0] if top_designs[tb] else None
        if a1 and b1:
            ua = ConcordeDesign22D(**a1["design_22d"]).to_unit()
            ub = ConcordeDesign22D(**b1["design_22d"]).to_unit()
            same_mach_sep.append(dict(
                task_a=ta, task_b=tb,
                best_a=a1["design_id"], best_b=b1["design_id"],
                distinct=(a1["design_id"] != b1["design_id"]),
                unit_l2_dist=round(float(np.linalg.norm(ua - ub)), 4),
            ))

    # 22D variable Spearman sensitivity on M=1.50, M=2.02, M=2.38 tasks
    sens = {}
    ok_evals = [ev for ev in eval_records if ev.get("status") == "OK"]
    if len(ok_evals) >= 20:
        X = np.array([[ev["l0"]["design_22d"][vn] for vn in VAR_NAMES] for ev in ok_evals], dtype=float)
        for tid in ("T02_M150_ShortField", "T06_M202_ConcordeNom", "T11_M238_HighMachOOD"):
            y_fuel = np.array([results_by_task[tid][ev["design_id"]]["fuel_burn_kg"] or np.nan for ev in ok_evals], dtype=float)
            m = np.isfinite(y_fuel)
            if np.sum(m) >= 15:
                s_map = {}
                for j, vn in enumerate(VAR_NAMES):
                    rho, pval = spearmanr(X[m, j], y_fuel[m])
                    s_map[vn] = dict(rho=round(float(rho), 4) if np.isfinite(rho) else 0.0, p=round(float(pval), 5) if np.isfinite(pval) else 1.0)
                sens[tid] = s_map

    top1_infeas_rate = off_infeas / max(off_pairs, 1)
    distinct_top_dom = sorted({v["top_dominant_constraint"] for v in per_task_summary.values() if v["top_dominant_constraint"] != "NONE"})
    unique_best_designs = sorted({v["best_design_id"] for v in per_task_summary.values() if v["best_design_id"] is not None})

    # Issue #36 v1.1 Stage 3 Task #2 lock rule: if P3_ID_M210_HeavyLong feas_rate < 2%, lock P3_ID_M150_ShortField
    m210_feas = per_task_summary["T09_M210_HeavyLong"]["feasible_rate"]
    m150_feas = per_task_summary["T02_M150_ShortField"]["feasible_rate"]
    p3_task2_locked = "P3_ID_M210_HeavyLong" if m210_feas >= 0.02 else "P3_ID_M150_ShortField"

    return dict(
        schema="concorde_task_diff_audit_v1",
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
        sensitivity_22d=sens,
        p3_task2_lock=dict(
            m210_heavylong_feas_rate=m210_feas,
            m150_shortfield_feas_rate=m150_feas,
            selected_stage3_task2=p3_task2_locked,
            threshold=0.02,
        ),
        gate1_checks=dict(
            cross_task_infeas_ge_25pct=(top1_infeas_rate >= 0.25),
            all_4_constraints_active=(len(all_dom_classes_seen) == 4),
            same_mach_shape_separated=any(s["distinct"] for s in same_mach_sep),
        ),
    )


def export_source240_tables(eval_records: list[dict[str, Any]], out_dir: Path) -> dict[str, Any]:
    rows = []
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

        d22 = ev["l0"]["design_22d"]
        gm = ev["l0"].get("geometry_metrics") or {}
        m_tets = ev["mesh"]["mesh"]["volume_tets"] if (ev.get("mesh") and ev["mesh"].get("mesh")) else None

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
                S_ref_full_m2=gm.get("S_ref_full_m2"), AR=gm.get("AR"), mac_m=gm.get("mac_m"),
                usable_fuel_kg=gm.get("usable_fuel_kg"), cabin_vol_m3=gm.get("cabin_vol_m3"),
                est_full_wetted_area_m2=gm.get("est_full_wetted_area_m2"),
            )
            row.update(d22)
            rows.append(row)

    df = pd.DataFrame(rows)
    out_dir.mkdir(parents=True, exist_ok=True)
    pq_p = out_dir / "source_240_concorde.parquet"
    csv_p = out_dir / "source_240_concorde.csv"
    df.to_parquet(pq_p, index=False)
    df.to_csv(csv_p, index=False)

    for mk, bm in by_mach.items():
        es = bm.pop("elapsed_s")
        bm["pass_rate"] = round(bm["ok"] / max(bm["total"], 1), 4)
        bm["mean_elapsed_s"] = round(float(np.mean(es)), 2) if es else 0.0

    n_designs = len(eval_records)
    n_mesh_ok = sum(1 for e in eval_records if e["status"] != "MESH_FAIL" and e["status"] != "L0_FAIL")
    n_cases = len(rows)
    n_ok = status_counts.get("OK", 0)
    audit = dict(
        schema="concorde_source_240_audit_v1",
        generated_at=now_iso(),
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
        compute_cost=dict(
            l0_s=round(t_l0, 2), boolean_s=round(t_bool, 2),
            gmsh_s=round(t_gmsh, 2), gmsh_core_s=round(t_gmsh_c, 2),
            su2_wall_s=round(t_su2, 2), su2_core_s=round(t_su2_c, 2),
            total_core_hours=round((t_l0 + t_bool + t_gmsh_c + t_su2_c) / 3600.0, 3),
            cache_hits=hits, new_su2_runs=new_runs,
        ),
        files=dict(parquet=str(pq_p), csv=str(csv_p)),
    )
    (out_dir / "dataset_audit_concorde.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
    return audit


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 1: Concorde 240-config x 11-case SU2 source library & audit")
    ap.add_argument("--n-designs", type=int, default=240)
    ap.add_argument("--lc-airframe", type=float, default=0.36)
    ap.add_argument("--concurrent", type=int, default=6, help="Concurrent designs (concurrent * ranks <= 28)")
    ap.add_argument("--ranks", type=int, default=4, help="MPI ranks per SU2 case")
    ap.add_argument("--gmsh-threads", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="Optional limit for smoke test")
    ap.add_argument("--resample", action="store_true", help="Force re-sampling 240 manifest")
    args = ap.parse_args()

    ds_dir = HERE / "datasets"
    val_dir = HERE / "validation"
    run_dir = HERE / "runs" / "stage1_source240"
    val_dir.mkdir(parents=True, exist_ok=True)
    manifest_p = ds_dir / "source_240_manifest.json"
    if args.resample or not manifest_p.is_file():
        manifest = sample_240_manifest(ds_dir, n_total=args.n_designs)
    else:
        manifest = json.loads(manifest_p.read_text(encoding="utf-8"))

    designs = manifest["designs"][:args.limit] if args.limit > 0 else manifest["designs"]
    eval_dir = ds_dir / "source_240_evals"
    eval_dir.mkdir(parents=True, exist_ok=True)

    runner = SU2ConcordeRunner(
        cache_dir=run_dir / "cache",
        work_dir=run_dir / "work",
        ledger_path=run_dir / "source240_ledger.jsonl",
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
        d = ConcordeDesign22D(**item["design_22d"])
        res = runner.evaluate_design(d, design_id=did, mach_grid=SOURCE_240_MACH_GRID, lc_override=args.lc_airframe)
        tmp = ep_p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(res, indent=1), encoding="utf-8")
        tmp.replace(ep_p)
        return res

    print(
        f"[STAGE 1.1] Launching {len(designs)} designs x 11 SU2 cases = {len(designs)*11} SU2 runs "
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
    ds_audit = export_source240_tables(records, ds_dir)
    ds_audit["min_free_ram_gib"] = round(min_free_ram_gib, 3)
    ds_audit["wall_time_s"] = round(time.perf_counter() - t0, 2)
    (ds_dir / "dataset_audit_concorde.json").write_text(json.dumps(ds_audit, indent=2), encoding="utf-8")
    diff_audit = run_12task_differentiation_audit(records)
    (val_dir / "task_diff_audit_concorde.json").write_text(json.dumps(diff_audit, indent=2), encoding="utf-8")

    print("\n=== STAGE 1.1 DATASET AUDIT ===", flush=True)
    print(json.dumps(ds_audit, indent=2), flush=True)
    print("\n=== STAGE 1.2 DIFFERENTIATION & GATE 1 AUDIT ===", flush=True)
    print("cross_task_transfer:", json.dumps(diff_audit["cross_task_transfer"], indent=2), flush=True)
    print("same_mach_separation:", json.dumps(diff_audit["same_mach_separation"], indent=2), flush=True)
    print("distinct_top_dominant_constraints:", diff_audit["distinct_top_dominant_constraints"], flush=True)
    print("all_active_constraints_seen:", diff_audit["all_active_constraints_seen"], flush=True)
    print("gate1_checks:", diff_audit["gate1_checks"], flush=True)


if __name__ == "__main__":
    main()
