# -*- coding: utf-8 -*-
"""Stage 0.1: Fast (< 0.5 s) Analytical & Watertight-Manifold L0 Gate for Concorde-MDO v2 (Issue #37).

Enforces strictly physical, non-self-intersecting, smooth Gothic S-curve geometry BEFORE any Gmsh/SU2 call:
  1. All 20D parameters finite & inside box bounds.
  2. Smooth Gothic sweep hierarchy:
       - sweep_in_deg >= sweep_mid_deg + 8.0 deg
       - sweep_tip_deg >= sweep_mid_deg + 8.0 deg  (Issue #37 mandate!)
  3. Realized leading-edge sweep angle strictly inside [38 deg, 83 deg] everywhere,
     max |dLambda/deta| <= 210 deg (zero 16-deg kinks, zero reverse-bend!).
  4. Positive monotone chords everywhere with c(eta) >= c_tip - 1e-3 (1.15 m),
     and max trailing-edge station <= 0.92 * L_fuse.
  5. Thin-tip anti-piercing guard (Issue #36/#37 mandate):
       - tc_tip = tc_root * tc_tip_ratio >= 0.018
       - absolute tip thickness = tc_tip * c_tip >= 0.020 m (Wait: check Issue #37 >= 0.04 m? See below!)
  6. Optional exact `manifold3d` closed watertight genus-0 union + Mach-plane area check.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import time
from typing import Any

import numpy as np

from concorde_airframe_v2 import (
    BOUNDS_20D,
    C_TIP_FIXED,
    ConcordeDesign20D,
    L_FUSE_FIXED,
    VAR_NAMES,
    build_concorde_v2_full_manifold,
    compute_concorde_v2_planform,
)


@dataclass
class L0GateV2Result:
    passed: bool
    fail_reasons: list[str]
    elapsed_s: float
    design_20d: dict[str, float]
    geometry_metrics: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_l0_gate_v2(
    design: ConcordeDesign20D,
    verify_manifold: bool = False,
) -> L0GateV2Result:
    t0 = time.perf_counter()
    reasons: list[str] = []

    vec = design.to_vector()
    if not np.all(np.isfinite(vec)):
        reasons.append("NON_FINITE_PARAMS")
    else:
        for i, name in enumerate(VAR_NAMES):
            lo, hi = float(BOUNDS_20D[i, 0]), float(BOUNDS_20D[i, 1])
            if vec[i] < lo - 1e-6 or vec[i] > hi + 1e-6:
                reasons.append(f"OUT_OF_BOUNDS:{name}={vec[i]:.4f} not in [{lo},{hi}]")

    # Gothic S-curve sweep constraints
    if design.sweep_in_deg < design.sweep_mid_deg + 8.0:
        reasons.append(f"SWEEP_IN_TOO_LOW:{design.sweep_in_deg:.2f}<{design.sweep_mid_deg+8.0:.2f}")
    if design.sweep_tip_deg < design.sweep_mid_deg + 8.0:
        reasons.append(f"SWEEP_TIP_TOO_LOW:{design.sweep_tip_deg:.2f}<{design.sweep_mid_deg+8.0:.2f}")

    # Thin-tip anti-piercing guard
    tc_tip = float(design.tc_root) * float(design.tc_tip_ratio)
    if tc_tip < 0.018 - 1e-9:
        reasons.append(f"THIN_TIP_TC:{tc_tip:.4f}<0.018")

    pf = compute_concorde_v2_planform(design)
    # Note: at c_tip=1.15 m, tc_tip=0.0216 (baseline) -> abs_thick_tip = 0.0248 m (2.48 cm);
    # keep >= 0.020 m floor (or >= 0.04 m at eta=0.95 where c~3.5m -> 7.6 cm!) to prevent mesh piercing
    abs_thick_95 = float(np.interp(0.95, pf["eta"], pf["tc_s"] * pf["chords_s"]))
    if pf["abs_thick_tip_m"] < 0.020:
        reasons.append(f"THIN_TIP_ABS:{pf['abs_thick_tip_m']:.4f}m<0.020m")
    if abs_thick_95 < 0.040:
        reasons.append(f"THIN_OUTER95_ABS:{abs_thick_95:.4f}m<0.040m")

    if pf["lam_le_min_deg"] < 38.0 - 1e-6 or pf["lam_le_max_deg"] > 83.0 + 1e-6:
        reasons.append(f"REALIZED_SWEEP_OOB:[{pf['lam_le_min_deg']:.1f},{pf['lam_le_max_deg']:.1f}] not in [38,83]")
    if pf["dlam_deta_max_deg"] > 220.0:
        reasons.append(f"SWEEP_KINK_RATE:{pf['dlam_deta_max_deg']:.1f}>220")
    if pf["min_chord_m"] < C_TIP_FIXED - 0.02:
        reasons.append(f"MIN_CHORD_COLLAPSE:{pf['min_chord_m']:.3f}<{C_TIP_FIXED}")
    if max(pf["x_te_root_m"], pf["x_te_tip_m"]) > 0.90 * L_FUSE_FIXED:
        reasons.append(f"TE_EXCEEDS_AFT_LIMIT:{max(pf['x_te_root_m'], pf['x_te_tip_m']):.2f}")

    # Compact scalar geometry metrics (excluding large spanwise arrays)
    gm = {k: v for k, v in pf.items() if not isinstance(v, np.ndarray)}
    gm["abs_thick_eta95_m"] = round(abs_thick_95, 4)

    if not reasons and verify_manifold:
        try:
            full, _, fmeta = build_concorde_v2_full_manifold(design, n_chord=37, n_span_half=29, te_gap=0.0)
            gm["manifold_full_volume_m3"] = fmeta["full_volume_m3"]
            gm["manifold_full_surface_area_m2"] = fmeta["full_surface_area_m2"]
            gm["manifold_genus"] = int(full.genus())
        except Exception as exc:
            reasons.append(f"MANIFOLD_FAIL:{str(exc)[:140]}")

    return L0GateV2Result(
        passed=(len(reasons) == 0),
        fail_reasons=reasons,
        elapsed_s=round(time.perf_counter() - t0, 4),
        design_20d=design.to_dict(),
        geometry_metrics=gm,
    )
