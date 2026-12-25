# -*- coding: utf-8 -*-
"""Stage 0.1: Fast (< 0.5 s) Zero-SU2 L0 Geometric & Watertightness Hard Gate for Concorde 22D.

Pre-screens every candidate design BEFORE invoking Gmsh or SU2:
  1. Bounds & finite checks across all 22D variables.
  2. Planform validity: sweep_mid <= sweep_in - 4 deg, monotone chords c_root > c_k1 > c_k2 > c_tip >= 1.25 m,
     trailing edge strictly ahead of tailcone (x_te <= 0.97 * L_f), monotone LE sweep.
  3. Issue #36 v1.1 Anti-Piercing Guard: tc_tip = tc_root * tc_tip_ratio >= 0.018 AND
     absolute wingtip thickness tc_tip * c_tip >= 0.04 m (4 cm).
  4. Positive CST interior thickness across all wing stations & valid vertical tail seating.
  5. Optional fast (< 0.12 s) manifold3d boolean union + Y >= 0 half-cut watertightness verification.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from pathlib import Path
import sys
import tempfile
import time
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from concorde_airframe_22d import (
    BOUNDS_22D,
    ConcordeDesign22D,
    _make_cst_section,
    build_concorde_watertight_half_stl,
    compute_concorde_planform,
)

# Mandatory v1.1 hard thresholds
MIN_SWEEP_DIFF_DEG = 4.0
MIN_TIP_CHORD_M = 1.25
MAX_TE_FRAC_LF = 0.97
MIN_TC_TIP = 0.018
MIN_ABS_THICK_TIP_M = 0.040


@dataclass
class ConcordeL0Report:
    passed: bool
    status: str                  # "OK" or "L0_FAIL"
    geom_key: str
    full_key: str
    elapsed_s: float
    checks: dict[str, bool]
    violations: dict[str, float]
    max_violation: float
    design_22d: dict[str, float]
    geometry_metrics: dict[str, float]
    fail_reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_l0_gate_concorde(
    design: ConcordeDesign22D,
    verify_manifold: bool = True,
) -> ConcordeL0Report:
    """Evaluate all L0 geometric & anti-piercing guards in < 0.5 s (zero SU2 overhead)."""
    t0 = time.perf_counter()
    vec = design.to_vector()
    d_dict = design.to_dict()
    checks: dict[str, bool] = {}
    violations: dict[str, float] = {}
    reasons: list[str] = []

    # 1. Finite & box bounds
    finite_ok = bool(np.all(np.isfinite(vec)))
    checks["finite"] = finite_ok
    if not finite_ok:
        return ConcordeL0Report(
            passed=False, status="L0_FAIL", geom_key=design.geom_key(), full_key=design.full_key(),
            elapsed_s=round(time.perf_counter() - t0, 4), checks=checks, violations={"finite": 1.0},
            max_violation=1.0, design_22d=d_dict, geometry_metrics={}, fail_reasons=["non_finite_design"],
        )

    b_lo_v = float(np.max((BOUNDS_22D[:, 0] - vec) / np.maximum(BOUNDS_22D[:, 1] - BOUNDS_22D[:, 0], 1e-6)))
    b_hi_v = float(np.max((vec - BOUNDS_22D[:, 1]) / np.maximum(BOUNDS_22D[:, 1] - BOUNDS_22D[:, 0], 1e-6)))
    box_v = max(b_lo_v, b_hi_v)
    checks["in_bounds"] = box_v <= 1e-7
    violations["in_bounds"] = max(0.0, box_v)
    if not checks["in_bounds"]:
        reasons.append(f"out_of_bounds({box_v:.4f})")

    pf = compute_concorde_planform(design)
    geom_scalar = {
        k: float(v) for k, v in pf.items()
        if isinstance(v, (int, float, np.floating, np.integer))
    }

    # 2. Inner-to-mid sweep margin (sweep_mid <= sweep_in - 4 deg)
    sw_v = (design.sweep_mid_deg - (design.sweep_in_deg - MIN_SWEEP_DIFF_DEG)) / 10.0
    checks["sweep_margin"] = sw_v <= 0.0
    violations["sweep_margin"] = max(0.0, sw_v)
    if not checks["sweep_margin"]:
        reasons.append(f"sweep_mid({design.sweep_mid_deg:.1f})>sweep_in({design.sweep_in_deg:.1f})-4")

    # 3. Monotone chords & minimum tip chord >= 1.25 m
    c_r, c_k1, c_k2, c_tip = pf["c_root_m"], pf["c_k1_m"], pf["c_k2_m"], pf["c_tip_m"]
    c_mono_v = max(
        (c_k1 - c_r + 1.0) / max(c_r, 1.0),
        (c_k2 - c_k1 + 0.4) / max(c_k1, 1.0),
        (c_tip - c_k2 + 0.4) / max(c_k2, 1.0),
        (MIN_TIP_CHORD_M - c_tip) / MIN_TIP_CHORD_M,
        (MIN_TIP_CHORD_M - pf["min_chord_m"]) / MIN_TIP_CHORD_M,
    )
    checks["chord_monotone_and_tip"] = c_mono_v <= 0.0
    violations["chord_monotone_and_tip"] = max(0.0, c_mono_v)
    if not checks["chord_monotone_and_tip"]:
        reasons.append(f"chord_invalid(c_r={c_r:.2f},c_k1={c_k1:.2f},c_k2={c_k2:.2f},c_tip={c_tip:.2f})")

    # 4. Monotone leading edge axial stations
    le_v = max(
        (pf["x_root_m"] - pf["x_le_k1_m"] + 1.0) / pf["L_fuse_m"],
        (pf["x_le_k1_m"] - pf["x_le_k2_m"] + 0.5) / pf["L_fuse_m"],
        (pf["x_le_k2_m"] - pf["x_le_tip_m"] + 0.5) / pf["L_fuse_m"],
    )
    checks["le_monotone"] = le_v <= 0.0
    violations["le_monotone"] = max(0.0, le_v)
    if not checks["le_monotone"]:
        reasons.append("le_non_monotone")

    # 5. Trailing edge strictly ahead of aft tailcone (<= 0.97 * L_f)
    te_v = (pf["max_x_te_m"] - MAX_TE_FRAC_LF * pf["L_fuse_m"]) / pf["L_fuse_m"]
    checks["te_within_fuselage"] = te_v <= 0.0
    violations["te_within_fuselage"] = max(0.0, te_v)
    if not checks["te_within_fuselage"]:
        reasons.append(f"te_exceeds_0.97Lf({pf['max_x_te_m']:.2f}>{MAX_TE_FRAC_LF*pf['L_fuse_m']:.2f})")

    # 6. v1.1 Anti-Piercing Guard: tc_tip >= 0.018 AND abs_thick_tip >= 0.04 m (4 cm)
    tc_tip_v = (MIN_TC_TIP - pf["tc_tip"]) / MIN_TC_TIP
    abs_t_v = (MIN_ABS_THICK_TIP_M - pf["abs_thick_tip_m"]) / MIN_ABS_THICK_TIP_M
    checks["tc_tip_min_0p018"] = tc_tip_v <= 0.0
    checks["abs_thick_tip_min_4cm"] = abs_t_v <= 0.0
    violations["tc_tip_min_0p018"] = max(0.0, tc_tip_v)
    violations["abs_thick_tip_min_4cm"] = max(0.0, abs_t_v)
    if not checks["tc_tip_min_0p018"]:
        reasons.append(f"tc_tip({pf['tc_tip']:.4f})<0.018")
    if not checks["abs_thick_tip_min_4cm"]:
        reasons.append(f"abs_thick_tip({pf['abs_thick_tip_m']*100:.2f}cm)<4.0cm")

    # 7. Positive CST interior thickness across inner/mid/tip sections
    cst_ok = True
    try:
        for e_chk in (0.0, 0.5, 1.0):
            tc_i = design.tc_root * (1.0 - (1.0 - design.tc_tip_ratio) * e_chk)
            w_out = float(np.clip((e_chk - 0.25) / 0.55, 0.0, 1.0))
            cam_i = (1.0 - w_out) * design.cst_camber_in + w_out * design.cst_camber_out
            _make_cst_section(tc_i, cam_i, design.cst_thick_pos, te_gap=0.0)
    except Exception as exc:
        cst_ok = False
        reasons.append(f"cst_invalid({exc})")
    checks["cst_positive_thickness"] = cst_ok
    violations["cst_positive_thickness"] = 0.0 if cst_ok else 1.0

    # 8. Vertical tail sanity & seating
    vt_ok = (pf["x_v_te_root_m"] <= 0.975 * pf["L_fuse_m"]) and (pf["x_v_le_root_m"] < pf["x_v_te_root_m"] - 3.0) and (pf["S_vtail_m2"] >= 10.0)
    checks["vtail_seating"] = vt_ok
    violations["vtail_seating"] = 0.0 if vt_ok else 0.5
    if not vt_ok:
        reasons.append("vtail_seating_invalid")

    # 9. Fast manifold3d closed watertight boolean union + Y>=0 half-cut check (~0.08 s)
    analytic_ok = all(checks.values())
    if verify_manifold and analytic_ok:
        mf_ok = True
        try:
            with tempfile.TemporaryDirectory(prefix="concorde_l0_") as td:
                _, b_info = build_concorde_watertight_half_stl(
                    Path(td), design=design, n_chord=33, n_span_half=25, te_gap=0.0,
                    simplify_tol_m=0.0, export_full_stl=False,
                )
                geom_scalar["manifold_full_volume_m3"] = float(b_info["full_volume_m3"])
                geom_scalar["manifold_full_surface_area_m2"] = float(b_info["full_surface_area_m2"])
        except Exception as exc:
            mf_ok = False
            reasons.append(f"manifold_watertight_fail({exc})")
        checks["manifold_watertight"] = mf_ok
        violations["manifold_watertight"] = 0.0 if mf_ok else 1.0
    elif verify_manifold:
        checks["manifold_watertight"] = False
        violations["manifold_watertight"] = 0.0

    passed = all(checks.values())
    max_v = max(violations.values()) if violations else 0.0
    return ConcordeL0Report(
        passed=passed,
        status=("OK" if passed else "L0_FAIL"),
        geom_key=design.geom_key(),
        full_key=design.full_key(),
        elapsed_s=round(time.perf_counter() - t0, 4),
        checks=checks,
        violations={k: round(float(v), 5) for k, v in violations.items()},
        max_violation=round(float(max_v), 5),
        design_22d=d_dict,
        geometry_metrics=geom_scalar,
        fail_reasons=reasons,
    )
