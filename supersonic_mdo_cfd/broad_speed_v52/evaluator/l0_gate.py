"""Fast L0 geometric, continuity, cargo-clearance, fuel-volume & CG hard gate (< 0.5 s).

Strictly enforces all Issue #32 Task 1.2 L0 checks on the finalized v5.2 18D design space:
  1. 18D bounds, sweep_out <= sweep_in - 4 deg, outer-wing span lower bound, wing-forebody clearance.
  2. Canonical v5.2 surface continuity (|kappa_y|_max < 0.35 1/m, V-groove dip <= 1e-4 m,
     strictly monotonic wing washout, V-tail root outside fraction == 0.0, 26x5.2x4.4 m cargo clearances > 0).
  3. Primary-airframe watertight closed-manifold verification (+ optional manifold3d full-union check).
  4. Physical wing+fuselage usable fuel tank volume and longitudinal CG / nose-wheel load pre-screen.

Zero hardcoded filesystem paths.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np

PKG_PARENT = Path(__file__).resolve().parent.parent.parent
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import airframe_v52 as af

# Canonical reference normalization shared across all v5.2 SU2 runs (matching README & verify script)
REF_AREA_FULL_M2 = 1200.0
REF_AREA_HALF_M2 = 600.0
REF_LEN_M = 34.80
REF_MOM_X_M = 44.816

# Physical constants for layout pre-screening
JET_A_DENSITY_KG_M3 = 804.0
MIN_USABLE_FUEL_VOL_M3 = 120.0       # Minimum viable fuel volume for 4,000+ km supersonic transport
NOSE_WHEEL_LOAD_BOUNDS = (0.06, 0.22)  # Standard tricycle gear static nose-wheel load fraction


@dataclass
class L0Report:
    status: str                  # "OK" or "L0_FAIL"
    passed: bool
    geometry_hash: str | None
    elapsed_s: float
    checks: dict[str, bool]
    margins: dict[str, float]    # Positive = inside feasible margin; negative = violated
    failure_reasons: list[str]
    g4_violation: float          # Standardized signed constraint g4 <= 0 iff L0 passed
    geometry_metrics: dict[str, Any]
    design_18d: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _check_closed_manifold_edges(faces: np.ndarray) -> tuple[bool, int, int]:
    """Verify every undirected edge has exactly 2 incident triangles (watertight 2-manifold)."""
    edges = np.sort(faces[:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    n_boundary = int(np.sum(counts == 1))
    n_nonman = int(np.sum(counts > 2))
    return (n_boundary == 0 and n_nonman == 0), n_boundary, n_nonman


def _compute_planform_and_layout(d: af.Design18D, rep: dict[str, Any]) -> dict[str, Any]:
    """Compute exact exposed wing planform, MAC, usable fuel tank volume, and longitudinal CG."""
    wm = rep["wing_meta"]
    sy = np.asarray(wm["stations_y"], dtype=float)  # [y_root, y_kink, y_shld, b/2]
    sx = np.asarray(wm["stations_x"], dtype=float)
    sc = np.asarray(wm["stations_c"], dtype=float)

    # Exact trapezoidal integration of half-wing planform area, MAC, x_mac_le, and wing-box fuel volume
    half_exposed_area = 0.0
    mac_num = 0.0
    x_mac_num = 0.0
    wing_box_vol_half = 0.0
    wing_area_x_moment = 0.0
    for i in range(len(sy) - 1):
        dy = sy[i + 1] - sy[i]
        c0, c1 = sc[i], sc[i + 1]
        x0, x1 = sx[i], sx[i + 1]
        seg_area = 0.5 * (c0 + c1) * dy
        half_exposed_area += seg_area
        # Integral of c(y)^2 dy = dy/3 * (c0^2 + c0*c1 + c1^2)
        c2_int = (dy / 3.0) * (c0 * c0 + c0 * c1 + c1 * c1)
        mac_num += c2_int
        # Integral of x_le(y) * c(y) dy
        xc_int = (dy / 6.0) * (2.0 * x0 * c0 + x0 * c1 + x1 * c0 + 2.0 * x1 * c1)
        x_mac_num += xc_int
        # Centroid x of panel (approx 0.42 chord)
        x_c0 = x0 + 0.42 * c0
        x_c1 = x1 + 0.42 * c1
        wing_area_x_moment += (dy / 6.0) * (2.0 * x_c0 * c0 + x_c0 * c1 + x_c1 * c0 + 2.0 * x_c1 * c1)
        # Usable structural wing-box cross-section ~ 0.50 * (t/c) * c^2 (only inboard of wingtip droop)
        if i < 2:
            wing_box_vol_half += 0.50 * d.wing_tc * c2_int

    # Include carry-through centerbody planform strip [0, y_root]
    center_half_area = sy[0] * sc[0]
    planform_full_m2 = 2.0 * (half_exposed_area + center_half_area)
    exposed_full_m2 = 2.0 * half_exposed_area
    mac_m = float(mac_num / max(half_exposed_area, 1e-6))
    x_mac_le_m = float(x_mac_num / max(half_exposed_area, 1e-6))
    x_wing_centroid_m = float(wing_area_x_moment / max(half_exposed_area, 1e-6))
    span_full_m = 2.0 * d.half_span_m
    aspect_ratio = float(span_full_m**2 / max(planform_full_m2, 1e-6))

    # V-tail geometry (exact parameters matching airframe_v52.py)
    x_w_te = float(sx[0] + sc[0])
    x_v_root = min(74.2, x_w_te - 8.8)
    # Two panels per side: span [0, 3.8, 10.8], chords [11.8, 8.0, 3.3]
    vtail_area_each = 0.5 * (11.8 + 8.0) * 3.8 + 0.5 * (8.0 + 3.3) * 7.0
    vtail_area_full_m2 = 2.0 * vtail_area_each
    vtail_horiz_proj_m2 = vtail_area_full_m2 * (math.cos(math.radians(d.tail_cant_deg)) ** 2)
    x_vtail_ac_m = x_v_root + 5.2

    # Usable internal fuel volume:
    # 1) Wing torsion-box tanks (2 sides, integral thermal insulation + dry bays + spar/rib fill efficiency 0.36)
    wing_fuel_vol_m3 = 2.0 * wing_box_vol_half * 0.36
    # 2) Fuselage/fairing auxiliary & trim tanks (excludes 594.88 m3 cargo bay, cockpit/avionics,
    #    landing-gear bays, propulsion ducts, and structural shell; scales physically with primary volume & dH_upper)
    cargo_vol_m3 = 26.0 * 5.2 * 4.4  # 594.88 m^3
    non_wing_body_vol_m3 = max(0.0, float(rep["primary_volume_m3"]) - 2.0 * wing_box_vol_half * 1.65)
    body_usable_tank_m3 = max(25.0, 0.045 * max(0.0, non_wing_body_vol_m3 - cargo_vol_m3 - 650.0) + 18.0 * d.dH_upper_m)
    usable_fuel_vol_m3 = float(wing_fuel_vol_m3 + body_usable_tank_m3)
    usable_fuel_mass_kg = float(usable_fuel_vol_m3 * JET_A_DENSITY_KG_M3)

    # Component-weighted takeoff longitudinal CG estimation (dimensionless mass fractions)
    # Keeps cargo centered at [50..76] -> 63.0 m, forward fuselage/trim tank & nose systems forward,
    # wing structure & main wing fuel near wing centroid, engines near aft wing root.
    x_nose_sys = 0.62 * d.L_fb_m
    x_fuse_struct = 48.0 + 0.25 * (d.L_fb_m - 24.0)
    x_cargo = 63.0
    x_engines = x_w_te - 9.0
    x_fwd_trim_fuel = max(d.L_fb_m + 6.0, 0.5 * (d.L_fb_m + 50.0))
    # Weighted nominal MTOW CG (12% nose/cockpit/fwd-body, 20% fuselage/TPS, 14% wing,
    # 11% propulsion, 3% tails, 10% payload/cargo, 30% fuel split 60% wing + 40% fwd/trim tanks)
    x_fuel_cg = 0.60 * x_wing_centroid_m + 0.40 * x_fwd_trim_fuel
    x_cg_m = float(
        0.12 * x_nose_sys
        + 0.20 * x_fuse_struct
        + 0.14 * x_wing_centroid_m
        + 0.11 * x_engines
        + 0.03 * x_vtail_ac_m
        + 0.10 * x_cargo
        + 0.30 * x_fuel_cg
    )
    # Tricycle landing gear stations anchored to structural bulkheads:
    # - Nose gear beneath forward avionics bulkhead (0.72 * L_fb_m)
    # - Main gear mounted on main wing rear-spar / cargo-bay mid-box bulkhead (x_root + 0.52 * c_root)
    x_nose_gear_m = 0.72 * d.L_fb_m
    x_main_gear_m = min(62.5, max(52.5, sx[0] + 0.52 * sc[0]))
    wheelbase_m = max(x_main_gear_m - x_nose_gear_m, 1.0)
    nose_wheel_load_frac = float((x_main_gear_m - x_cg_m) / wheelbase_m)

    vtail_arm_m = max(1.0, x_vtail_ac_m - x_cg_m)
    vtail_volume_coeff = float((vtail_horiz_proj_m2 * vtail_arm_m) / max(REF_AREA_FULL_M2 * mac_m, 1e-6))

    return dict(
        planform_full_m2=planform_full_m2,
        exposed_wing_full_m2=exposed_full_m2,
        ref_area_full_m2=REF_AREA_FULL_M2,
        ref_len_m=REF_LEN_M,
        ref_mom_x_m=REF_MOM_X_M,
        span_full_m=span_full_m,
        aspect_ratio=aspect_ratio,
        mac_m=mac_m,
        x_mac_le_m=x_mac_le_m,
        x_wing_centroid_m=x_wing_centroid_m,
        x_w_le_m=float(sx[0]),
        x_w_te_m=x_w_te,
        wing_box_vol_m3=float(2.0 * wing_box_vol_half),
        wing_fuel_vol_m3=float(wing_fuel_vol_m3),
        body_usable_tank_m3=float(body_usable_tank_m3),
        usable_fuel_vol_m3=usable_fuel_vol_m3,
        usable_fuel_mass_kg=usable_fuel_mass_kg,
        primary_volume_m3=float(rep["primary_volume_m3"]),
        primary_wetted_area_m2=float(rep["primary_wetted_area_m2"]),
        # Full wetted area including V-tail & ventral fins (v5.2 baseline ratio ~1.087x primary)
        est_full_wetted_area_m2=float(rep["primary_wetted_area_m2"] + 2.05 * (vtail_area_full_m2 + rep["ventral_fin"]["total_area_m2"])),
        x_cg_m=x_cg_m,
        x_nose_gear_m=x_nose_gear_m,
        x_main_gear_m=x_main_gear_m,
        nose_wheel_load_frac=nose_wheel_load_frac,
        x_vtail_ac_m=x_vtail_ac_m,
        vtail_area_full_m2=vtail_area_full_m2,
        vtail_horiz_proj_m2=vtail_horiz_proj_m2,
        vtail_arm_m=vtail_arm_m,
        vtail_volume_coeff=vtail_volume_coeff,
        outer_wing_span_m=float(sy[2] - sy[1]),
    )


def evaluate_l0_gate(
    design: af.Design18D | np.ndarray | list[float] | dict[str, float],
    verify_manifold3d: bool = False,
    min_fuel_vol_m3: float = MIN_USABLE_FUEL_VOL_M3,
) -> L0Report:
    """Run complete L0 geometry, continuity, cargo, watertightness & layout pre-screen.

    Default runs at canonical v5.2 surface resolution (n_chord=91, n_body_y=33, te_gap=0.001)
    in ~0.40 s (< 0.5 s requirement). Set verify_manifold3d=True to additionally verify full
    manifold3d boolean union + Y>=0 half-cut closure.
    """
    t0 = time.perf_counter()
    if isinstance(design, af.Design18D):
        d = design
    elif isinstance(design, dict):
        d = af.Design18D(**{k: float(v) for k, v in design.items()})
    else:
        d = af.Design18D.from_vector(design)

    d_dict = asdict(d)
    checks: dict[str, bool] = {}
    margins: dict[str, float] = {}
    failures: list[str] = []

    # 1. Exact 18D box bounds + analytical planform pre-checks (instant, < 1 ms)
    min_bound_margin = float("inf")
    bounds_ok = True
    for name, lo, hi, _ in af.VAR_SPECS:
        val = float(d_dict[name])
        span = max(hi - lo, 1e-9)
        m_lo = (val - lo) / span
        m_hi = (hi - val) / span
        m_var = min(m_lo, m_hi)
        min_bound_margin = min(min_bound_margin, m_var)
        if not math.isfinite(val) or val < lo - 1e-12 or val > hi + 1e-12:
            bounds_ok = False
            failures.append(f"bound:{name}={val:.4g} not in [{lo}, {hi}]")
    checks["bounds_18d"] = bounds_ok
    margins["bounds_18d_norm"] = float(min_bound_margin)

    sweep_margin_deg = (d.sweep_in_deg - d.sweep_out_deg) - 4.0
    checks["sweep_order"] = sweep_margin_deg >= 0.0
    margins["sweep_order_deg"] = float(sweep_margin_deg)
    if not checks["sweep_order"]:
        failures.append(f"sweep_order: sweep_in({d.sweep_in_deg:.2f}) - sweep_out({d.sweep_out_deg:.2f}) < 4.0 deg")

    # Forebody tail half-width is fixed at 8.3688/2 = 4.1844 m -> y_root = max(4.85, 4.1844 + 0.65) = 4.85 m
    y_root_est = 4.85
    y_kink_est = max(y_root_est + 2.5, d.eta_kink * d.half_span_m)
    y_shld_est = d.half_span_m - 2.0
    outer_span_margin_m = (y_shld_est - y_kink_est) - 3.0
    checks["outer_wing_span"] = outer_span_margin_m >= 0.0
    margins["outer_wing_span_m"] = float(outer_span_margin_m)
    if not checks["outer_wing_span"]:
        failures.append(f"outer_wing_span: y_shld-y_kink={y_shld_est - y_kink_est:.2f} m < 3.0 m")

    wing_fb_margin_m = d.x_root_m - (d.L_fb_m + 0.35)
    checks["wing_aft_of_forebody"] = wing_fb_margin_m > 0.0
    margins["wing_aft_of_forebody_m"] = float(wing_fb_margin_m)
    if not checks["wing_aft_of_forebody"]:
        failures.append(f"wing_aft_of_forebody: x_root({d.x_root_m:.2f}) <= L_fb+0.35({d.L_fb_m + 0.35:.2f})")

    # If structural geometry cannot even be constructed, fail gracefully with smooth violation g4 > 0
    if not (checks["bounds_18d"] and checks["sweep_order"] and checks["outer_wing_span"] and checks["wing_aft_of_forebody"]):
        g4 = max(
            max(0.0, -margins["bounds_18d_norm"]),
            max(0.0, -margins["sweep_order_deg"] / 10.0),
            max(0.0, -margins["outer_wing_span_m"] / 5.0),
            max(0.0, -margins["wing_aft_of_forebody_m"] / 5.0),
            0.05,
        )
        return L0Report(
            status="L0_FAIL",
            passed=False,
            geometry_hash=None,
            elapsed_s=round(time.perf_counter() - t0, 4),
            checks=checks,
            margins=margins,
            failure_reasons=failures,
            g4_violation=float(g4),
            geometry_metrics={},
            design_18d=d_dict,
        )

    # 2. Construct canonical v5.2 airframe & run continuity / cargo / V-tail checks
    try:
        verts, faces, regs, _, _, _, rep = af.build_redesigned_airframe(
            d, n_chord=91, n_body_y=33, te_gap=0.001
        )
    except Exception as exc:
        failures.append(f"geometry_build_error:{type(exc).__name__}:{exc}")
        checks["geometry_build"] = False
        return L0Report(
            status="L0_FAIL",
            passed=False,
            geometry_hash=None,
            elapsed_s=round(time.perf_counter() - t0, 4),
            checks=checks,
            margins=margins,
            failure_reasons=failures,
            g4_violation=1.0,
            geometry_metrics={},
            design_18d=d_dict,
        )

    checks["geometry_build"] = True
    l0c = rep["l0_continuity_checks"]

    kappa_val = float(l0c["lower_surface_max_abs_kappa_y_per_m"])
    dip_val = float(l0c["lower_surface_max_vgroove_dip_m"])
    bot_clr = float(l0c["cargo_bottom_margin_above_clearance_m"])
    top_clr = float(l0c["cargo_top_margin_above_clearance_m"])
    lat_clr = float(l0c["cargo_lateral_margin_above_clearance_m"])
    vtail_out = float(rep["vtail_root_outside_fraction"])
    twist_mono = bool(l0c["wing_twist_strictly_monotonic"])

    margins["kappa_y_margin_per_m"] = float(0.35 - kappa_val)
    margins["vgroove_dip_margin_m"] = float(1e-4 - dip_val)
    margins["cargo_bottom_margin_m"] = bot_clr
    margins["cargo_top_margin_m"] = top_clr
    margins["cargo_lateral_margin_m"] = lat_clr
    margins["vtail_root_seated_margin"] = float(-vtail_out)

    checks["lower_surface_kappa"] = kappa_val < 0.35
    checks["lower_surface_vgroove"] = dip_val <= 1e-4
    checks["cargo_bottom_clearance"] = bot_clr > 0.0
    checks["cargo_top_clearance"] = top_clr > 0.0
    checks["cargo_lateral_clearance"] = lat_clr > 0.0
    checks["wing_twist_monotonic"] = twist_mono
    checks["vtail_root_seated"] = vtail_out == 0.0

    for ck, msg in [
        ("lower_surface_kappa", f"kappa_y={kappa_val:.4f} >= 0.35 1/m"),
        ("lower_surface_vgroove", f"vgroove_dip={dip_val:.5f} > 1e-4 m"),
        ("cargo_bottom_clearance", f"cargo_bot_clr={bot_clr:.4f} <= 0"),
        ("cargo_top_clearance", f"cargo_top_clr={top_clr:.4f} <= 0"),
        ("cargo_lateral_clearance", f"cargo_lat_clr={lat_clr:.4f} <= 0"),
        ("wing_twist_monotonic", "wing_twist not strictly monotonic"),
        ("vtail_root_seated", f"vtail_outside_frac={vtail_out:.4f} > 0"),
    ]:
        if not checks[ck]:
            failures.append(msg)

    # 3. Watertight closed 2-manifold check on primary airframe (+ optional manifold3d union check)
    tail_tags = ("vertical_tail_right", "vertical_tail_left", "ventral_fin_right", "ventral_fin_left")
    prim_faces = faces[~np.isin(regs, tail_tags)]
    is_closed, n_bnd, n_nonman = _check_closed_manifold_edges(prim_faces)
    checks["primary_watertight_manifold"] = bool(is_closed and rep["primary_volume_m3"] > 0.0)
    margins["primary_nonmanifold_edges"] = float(-(n_bnd + n_nonman))
    if not checks["primary_watertight_manifold"]:
        failures.append(f"primary_watertight: bnd={n_bnd}, nonman={n_nonman}, vol={rep['primary_volume_m3']:.1f}")

    if verify_manifold3d:
        try:
            from manifold3d import Error, Manifold, Mesh64, OpType
            # Fast coarse manifold3d union verification matching half_model_mesh.py
            v_c, f_c, r_c, _, _, _, _ = af.build_redesigned_airframe(d, n_chord=55, n_body_y=21, te_gap=0.0)
            is_t = np.isin(r_c, tail_tags)
            def _mk(mask):
                sf = f_c[mask]
                u, inv = np.unique(sf, return_inverse=True)
                return Manifold(Mesh64(np.ascontiguousarray(v_c[u], np.float64), np.ascontiguousarray(inv.reshape(-1, 3), np.uint64)))
            body_m = _mk(~is_t)
            parts = [body_m]
            ok_ov = True
            for tg in tail_tags:
                tm = _mk(r_c == tg)
                if float((body_m ^ tm).volume()) <= 0.0:
                    ok_ov = False
                    failures.append(f"manifold3d_no_overlap:{tg}")
                parts.append(tm)
            full_m = Manifold.batch_boolean(parts, OpType.Add)
            ok_bool = ok_ov and (full_m.status() == Error.NoError) and (len(full_m.decompose()) == 1) and (full_m.genus() == 0)
            checks["manifold3d_union_closed"] = bool(ok_bool)
            if not ok_bool:
                failures.append(f"manifold3d_union: status={full_m.status()}, comps={len(full_m.decompose())}, genus={full_m.genus()}")
        except Exception as exc:
            checks["manifold3d_union_closed"] = False
            failures.append(f"manifold3d_error:{type(exc).__name__}:{exc}")

    # 4. Fuel tank volume & longitudinal CG / nose-wheel load pre-screen
    geom_metrics = _compute_planform_and_layout(d, rep)
    fuel_vol_margin = geom_metrics["usable_fuel_vol_m3"] - min_fuel_vol_m3
    checks["min_fuel_volume"] = fuel_vol_margin >= 0.0
    margins["fuel_volume_margin_m3"] = float(fuel_vol_margin)
    if not checks["min_fuel_volume"]:
        failures.append(f"fuel_vol={geom_metrics['usable_fuel_vol_m3']:.1f} < {min_fuel_vol_m3:.1f} m3")

    nw = geom_metrics["nose_wheel_load_frac"]
    nw_lo, nw_hi = NOSE_WHEEL_LOAD_BOUNDS
    nw_margin = min(nw - nw_lo, nw_hi - nw)
    checks["nose_wheel_load_envelope"] = nw_margin >= 0.0
    margins["nose_wheel_load_margin"] = float(nw_margin)
    if not checks["nose_wheel_load_envelope"]:
        failures.append(f"nose_wheel_load={nw:.3f} not in [{nw_lo}, {nw_hi}]")

    # Standardized smooth signed constraint g4 <= 0 iff all checks pass
    # Negative values indicate positive safety reserve; positive values indicate degree of violation
    g4_terms = [
        (kappa_val - 0.35) / 0.10,
        (dip_val - 1e-4) / 0.01,
        -bot_clr / 0.25,
        -top_clr / 0.25,
        -lat_clr / 1.0,
        vtail_out / 0.10 if vtail_out > 0.0 else -0.10,
        -fuel_vol_margin / max(min_fuel_vol_m3, 1.0),
        -nw_margin / 0.05,
        -margins["sweep_order_deg"] / 10.0,
        -margins["outer_wing_span_m"] / 5.0,
        -margins["wing_aft_of_forebody_m"] / 5.0,
    ]
    if not checks["primary_watertight_manifold"]:
        g4_terms.append(0.5)
    if not checks["wing_twist_monotonic"]:
        g4_terms.append(0.5)
    if verify_manifold3d and not checks.get("manifold3d_union_closed", True):
        g4_terms.append(0.5)
    g4_val = float(max(g4_terms))

    all_passed = all(checks.values())
    return L0Report(
        status="OK" if all_passed else "L0_FAIL",
        passed=all_passed,
        geometry_hash=str(rep["geometry_hash"]),
        elapsed_s=round(time.perf_counter() - t0, 4),
        checks=checks,
        margins=margins,
        failure_reasons=failures,
        g4_violation=g4_val,
        geometry_metrics=geom_metrics,
        design_18d=d_dict,
    )
