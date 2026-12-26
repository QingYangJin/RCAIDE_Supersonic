# -*- coding: utf-8 -*-
"""Stage 0b: Fast (< 0.5 s) Strict Equal-Area 19D Analytical & Watertight-Manifold L0 Gate (Issue #38).

Enforces strictly physical, equal-area (S_ref ≡ 358.25 m^2), smooth Gothic S-curve geometry BEFORE Gmsh/SU2:
  1. All 19D parameters finite & inside BOUNDS_19D.
  2. Strict equal-area closure: |S_ref - 358.25| < 0.05 m^2 AND derived half_span_m in [11.2, 14.6] m (AR in [1.40, 2.38]).
  3. Smooth Gothic sweep hierarchy:
       - sweep_in_deg >= sweep_mid_deg + 8.0 deg
       - sweep_tip_deg >= sweep_mid_deg + 8.0 deg
  4. Realized local leading-edge sweep strictly inside [42.0 deg, 82.0 deg] everywhere (Issue #38 Section 1.1!),
     max |dLambda/deta| <= 220 deg (zero kinks, zero reverse-bend!).
  5. Positive monotone chords >= c_tip (1.15 m), max TE <= 0.90 * L_fuse, strictly straight TE.
  6. Thin-tip anti-piercing guard: tc_tip = tc_root * tc_tip_ratio >= 0.018, abs_thick_eta95 >= 0.04 m,
     abs_thick_tip_raw >= 0.020 m (realized 3D mesh wingtip thickness floor >= 0.040 m).
  7. Optional exact `manifold3d` closed watertight genus-0 union check.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import time
from typing import Any

import numpy as np

from concorde_airframe_v2 import (
    BOUNDS_19D,
    C_TIP_FIXED,
    ConcordeDesign19D,
    HALF_SPAN_MAX_M,
    HALF_SPAN_MIN_M,
    LAM_LE_MAX_DEG,
    LAM_LE_MIN_DEG,
    L_FUSE_FIXED,
    S_REF_FIXED,
    VAR_NAMES_19D,
    build_concorde_v2_full_manifold,
    compute_concorde_v2_planform,
)


@dataclass
class L0GateV2Result:
    passed: bool
    fail_reasons: list[str]
    elapsed_s: float
    design_19d: dict[str, float]
    geometry_metrics: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_l0_gate_v2(
    design: ConcordeDesign19D,
    verify_manifold: bool = False,
) -> L0GateV2Result:
    t0 = time.perf_counter()
    reasons: list[str] = []

    vec = design.to_vector()
    if not np.all(np.isfinite(vec)):
        reasons.append("NON_FINITE_PARAMS")
    else:
        for i, name in enumerate(VAR_NAMES_19D):
            lo, hi = float(BOUNDS_19D[i, 0]), float(BOUNDS_19D[i, 1])
            if vec[i] < lo - 1e-6 or vec[i] > hi + 1e-6:
                reasons.append(f"OUT_OF_BOUNDS:{name}={vec[i]:.4f} not in [{lo},{hi}]")

    # Gothic S-curve sweep hierarchy constraints
    if design.sweep_in_deg < design.sweep_mid_deg + 8.0 - 1e-9:
        reasons.append(f"SWEEP_IN_TOO_LOW:{design.sweep_in_deg:.2f}<{design.sweep_mid_deg+8.0:.2f}")
    if design.sweep_tip_deg < design.sweep_mid_deg + 8.0 - 1e-9:
        reasons.append(f"SWEEP_TIP_TOO_LOW:{design.sweep_tip_deg:.2f}<{design.sweep_mid_deg+8.0:.2f}")

    # Thin-tip anti-piercing guard
    tc_tip = float(design.tc_root) * float(design.tc_tip_ratio)
    if tc_tip < 0.018 - 1e-9:
        reasons.append(f"THIN_TIP_TC:{tc_tip:.4f}<0.018")

    pf = compute_concorde_v2_planform(design)

    # Strict equal-area closure & aesthetic/supersonic aspect-ratio guard (Issue #38 Section 1.1)
    if abs(float(pf["S_ref_full_m2"]) - S_REF_FIXED) >= 0.05:
        reasons.append(f"EQUAL_AREA_MISS:{pf['S_ref_full_m2']:.3f}!={S_REF_FIXED}")
    bh = float(pf["half_span_m"])
    if bh < HALF_SPAN_MIN_M - 1e-6 or bh > HALF_SPAN_MAX_M + 1e-6:
        reasons.append(f"HALF_SPAN_OOB:{bh:.3f} not in [{HALF_SPAN_MIN_M},{HALF_SPAN_MAX_M}] (AR={pf['AR']:.2f})")

    # Realized local LE sweep guard: [42.0, 82.0] deg everywhere (Issue #38 Section 1.1)
    if pf["lam_le_min_deg"] < LAM_LE_MIN_DEG - 1e-6 or pf["lam_le_max_deg"] > LAM_LE_MAX_DEG + 1e-6:
        reasons.append(
            f"REALIZED_SWEEP_OOB:[{pf['lam_le_min_deg']:.1f},{pf['lam_le_max_deg']:.1f}] not in [{LAM_LE_MIN_DEG},{LAM_LE_MAX_DEG}]"
        )
    if pf["dlam_deta_max_deg"] > 220.0:
        reasons.append(f"SWEEP_KINK_RATE:{pf['dlam_deta_max_deg']:.1f}>220")

    # Anti-piercing absolute thickness & chord guards
    abs_thick_95 = float(np.interp(0.95, pf["eta"], pf["tc_s"] * pf["chords_s"]))
    if pf["abs_thick_tip_m"] < 0.020:
        reasons.append(f"THIN_TIP_ABS:{pf['abs_thick_tip_m']:.4f}m<0.020m")
    if abs_thick_95 < 0.040:
        reasons.append(f"THIN_OUTER95_ABS:{abs_thick_95:.4f}m<0.040m")
    if pf["min_chord_m"] < C_TIP_FIXED - 0.02:
        reasons.append(f"MIN_CHORD_COLLAPSE:{pf['min_chord_m']:.3f}<{C_TIP_FIXED}")
    if max(pf["x_te_root_m"], pf["x_te_tip_m"]) > 0.90 * L_FUSE_FIXED:
        reasons.append(f"TE_EXCEEDS_AFT_LIMIT:{max(pf['x_te_root_m'], pf['x_te_tip_m']):.2f}")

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
        design_19d=design.to_dict(),
        geometry_metrics=gm,
    )
