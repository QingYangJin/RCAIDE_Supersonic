# -*- coding: utf-8 -*-
"""Stage 0 / 0b: 11 Mandatory Physics, Equal-Area 19D Geometry, Stability/Control & Sonic Boom Unit Tests (Issues #37/#38).

All 11 tests MUST PASS (11/11) before Stage 1 unlock:
  1. Frozen #35 MSCA-v2 bitwise SHA-256 lock
  2. C_TRUE_000 official Concorde.py blueprint precision (S_ref=358.25, AR=1.830, b=25.60, fixed skeleton)
  3. C-infinity Gothic LE sweep continuity & zero-kink check + strictly straight TE check
  4. Thin-tip anti-piercing guard (tc_tip >= 0.018) & sweep_tip >= sweep_mid + 8 deg rejection
  5. V_app(MLW) strictly computed at MLW + Polhamus vortex lift increment on slender delta
  6. Variable-cycle propulsion (BPR thrust lapse & nacelle wave drag) + thin-wing bending weight monotonicity
  7. Complete longitudinal stab/ctrl: real component-weighted x_cg_zfw, SM_low < 0 rejected,
     explicit cruise trim drag dCD_trim > 0 increasing with |delta_e|, takeoff rotation check
  8. Supersonic directional stability Cn_beta(M_cr): drops with smaller S_vtail & higher Mach, triggers g4 violation
  9. Whitham/Carlson sonic boom physical monotonicity: d(dp)/d(q_cr) > 0, d(dp)/d(MTOW) > 0, d(dp)/d(f_nose) < 0,
     C_TRUE_000 in [90, 105] Pa + equal-area low-boom corner >= 18% reduction (< 79 Pa)
 10. Upstream numerical failure zero-contamination isolation (L0_FAIL / MESH_FAIL / CFD_DIVERGED / CFD_UNCONVERGED)
 11. Strict Equal-Area 19D Closure (Issue #38): 50 random legal 19D samples ALL satisfy |S_ref - 358.25| < 0.05 m^2,
     half_span in [11.2, 14.6] m, AR in [1.40, 2.38], Lambda_LE(eta) in [42, 82] deg, plus OOB span/sweep rejection.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import sys

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
PKG_PARENT = HERE.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from msca_v2_frozen import FROZEN_SHA256
from concorde_airframe_v2 import (
    BOUNDS_19D,
    CONCORDE_PY_BLUEPRINT,
    C_ROOT_FIXED,
    ConcordeDesign19D,
    D_FUSE_FIXED,
    HALF_SPAN_MAX_M,
    HALF_SPAN_MIN_M,
    LAM_LE_MAX_DEG,
    LAM_LE_MIN_DEG,
    L_FUSE_FIXED,
    S_REF_FIXED,
    X_ROOT_FIXED,
    X_TE_ROOT_FIXED,
    compute_concorde_v2_planform,
)
from l0_gate_v2 import evaluate_l0_gate_v2
from mission_concorde_5d import (
    ConcordeV2TLARTask,
    G0,
    compute_supersonic_directional_stability,
    compute_whitham_carlson_sonic_boom,
    concorde_v2_oew_and_cg,
    concorde_v2_wing_weight_kg,
    evaluate_concorde_v2_mission,
    iso_q_altitude_concorde_m,
    polhamus_vortex_cl_increment,
    vce_nacelle_wave_cd,
    vce_thrust_lapse,
)
from su2_concorde_v2_runner import compute_design_mach_plane_av


def _make_synthetic_eval(d: ConcordeDesign19D, x_ac_low_frac: float = 0.365, x_ac_cr_frac: float = 0.515, cm_ac_cr: float = -0.008):
    pf = compute_concorde_v2_planform(d)
    x_le_mac = float(pf["x_le_mac_m"])
    mac = float(pf["mac_m"])
    x_ac_low = x_le_mac + x_ac_low_frac * mac
    x_ac_cr = x_le_mac + x_ac_cr_frac * mac
    x_ref = float(pf["x_ref_mom_m"])

    def _mk_deriv(cl0, cla, cd0, k_ind, x_ac, cm_ac):
        dcm_dcl = (x_ref - x_ac) / mac
        cma = dcm_dcl * cla
        cm0 = cm_ac + dcm_dcl * cl0
        return dict(
            valid=True, CL0=cl0, CL_alpha_per_deg=cla, CD0_total=cd0, k_induced_total=k_ind,
            CMy0=cm0, CMy_alpha_per_deg=cma, dCMy_dCL=dcm_dcl, x_ac_m=x_ac,
        )

    derivs = {
        "0.25": _mk_deriv(0.01, 0.044, 0.012, 0.34, x_ac_low, -0.005),
        "1.15": _mk_deriv(0.005, 0.048, 0.021, 0.27, x_le_mac + 0.47 * mac, cm_ac_cr),
        "1.50": _mk_deriv(0.003, 0.039, 0.0155, 0.29, x_le_mac + 0.505 * mac, cm_ac_cr),
        "1.95": _mk_deriv(0.002, 0.032, 0.0135, 0.32, x_ac_cr, cm_ac_cr),
        "2.40": _mk_deriv(0.001, 0.027, 0.0125, 0.36, x_le_mac + 0.508 * mac, cm_ac_cr),
    }
    return dict(
        design_id="UNIT_SYNTH",
        status="OK",
        l0=dict(design_19d=d.to_dict(), geometry_metrics={k: v for k, v in pf.items() if not isinstance(v, np.ndarray)}),
        mach_plane_av=compute_design_mach_plane_av(d),
        cases=[],
        mach_derivatives=derivs,
    )


# 1. Bitwise SHA-256 freeze lock on #35 MSCA-v2
def test_01_frozen_msca_v2_sha256_lock():
    fdir = HERE / "msca_v2_frozen"
    for fname, expected in FROZEN_SHA256.items():
        fpath = fdir / fname
        assert fpath.is_file(), f"Missing frozen MSCA-v2 file: {fpath}"
        actual = sha256(fpath.read_bytes()).hexdigest()
        assert actual == expected, f"Frozen MSCA-v2 modified! {fname}: {actual} != {expected}"


# 2. C_TRUE_000 official Concorde.py blueprint precision (zero geometric drift under equal-area 19D!)
def test_02_ctrue000_blueprint_precision():
    d = ConcordeDesign19D()
    pf = compute_concorde_v2_planform(d)
    assert pf["L_fuse_m"] == pytest.approx(L_FUSE_FIXED, abs=1e-6)
    assert pf["D_fuse_m"] == pytest.approx(D_FUSE_FIXED, abs=1e-6)
    assert pf["x_root_m"] == pytest.approx(X_ROOT_FIXED, abs=1e-6)
    assert pf["c_root_m"] == pytest.approx(C_ROOT_FIXED, abs=1e-6)
    assert pf["x_te_root_m"] == pytest.approx(X_TE_ROOT_FIXED, abs=1e-6)
    assert abs(pf["S_ref_full_m2"] - S_REF_FIXED) < 1e-4
    assert abs(pf["AR"] - CONCORDE_PY_BLUEPRINT["AR"]) <= 0.01
    assert abs(pf["span_full_m"] - CONCORDE_PY_BLUEPRINT["b_full_m"]) <= 0.01
    assert abs(pf["x_le_eta048_m"] - CONCORDE_PY_BLUEPRINT["x_le_eta048_m"]) <= 0.80
    assert abs(pf["x_te_tip_m"] - CONCORDE_PY_BLUEPRINT["x_te_tip_m"]) <= 0.50
    assert abs(pf["S_vtail_m2"] - CONCORDE_PY_BLUEPRINT["vtail_S_m2"]) <= 1.0
    l0 = evaluate_l0_gate_v2(d, verify_manifold=True)
    assert l0.passed, f"C_TRUE_000 failed L0: {l0.fail_reasons}"
    assert l0.elapsed_s < 0.5, f"L0 gate too slow: {l0.elapsed_s}s"


# 3. C-infinity Gothic LE sweep continuity & zero-kink + strictly straight TE
def test_03_gothic_le_smoothness_and_straight_te():
    for d in (
        ConcordeDesign19D(),
        ConcordeDesign19D(sweep_in_deg=76.5, sweep_mid_deg=43.0, sweep_tip_deg=66.5, eta_infl=0.71, te_sweep_deg=+0.8),
        ConcordeDesign19D(sweep_in_deg=79.5, sweep_mid_deg=57.0, sweep_tip_deg=78.5, eta_infl=0.50, te_sweep_deg=-7.4),
    ):
        pf = compute_concorde_v2_planform(d)
        assert LAM_LE_MIN_DEG <= pf["lam_le_min_deg"] <= pf["lam_le_max_deg"] <= LAM_LE_MAX_DEG
        d2 = np.abs(np.diff(pf["lam_le_deg_s"], n=2))
        assert float(np.max(d2)) < 0.25, f"LE sweep discontinuity detected: max d2={np.max(d2)}"
        ys = pf["ys"]
        x_te = pf["x_te_s"]
        x_te_line = X_TE_ROOT_FIXED + ys * np.tan(np.radians(d.te_sweep_deg))
        assert float(np.max(np.abs(x_te - x_te_line))) < 1e-9


# 4. Thin-tip anti-piercing guard & sweep_tip >= sweep_mid + 8 deg
def test_04_thin_tip_and_sweep_guards():
    bad_thin = ConcordeDesign19D(tc_root=0.025, tc_tip_ratio=0.60)  # tc_tip = 0.015 < 0.018
    r_thin = evaluate_l0_gate_v2(bad_thin, verify_manifold=False)
    assert not r_thin.passed
    assert any("THIN_TIP_TC" in s for s in r_thin.fail_reasons)

    bad_sw = ConcordeDesign19D(sweep_mid_deg=60.0, sweep_tip_deg=65.0)  # gap 5 < 8 deg
    r_sw = evaluate_l0_gate_v2(bad_sw, verify_manifold=False)
    assert not r_sw.passed
    assert any("SWEEP_TIP_TOO_LOW" in s for s in r_sw.fail_reasons)


# 5. V_app(MLW) strictly computed at MLW + Polhamus slender-delta vortex lift
def test_05_vapp_mlw_and_polhamus_vortex_lift():
    dcl_12 = polhamus_vortex_cl_increment(12.5, ar=1.83, sweep_eff_deg=65.0)
    assert 0.08 < dcl_12 < 0.20
    d = ConcordeDesign19D()
    ev = _make_synthetic_eval(d)
    tk = ConcordeV2TLARTask("T_NOM", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=11000.0, TOFL_max_m=3550.0, boom_max_pa=110.0)
    res = evaluate_concorde_v2_mission(ev, tk, design_override=d)
    assert res.status == "OK"
    assert res.MLW_kg < res.MTOW_kg * 0.72
    assert res.V_app_ms < 85.0


# 6. Variable-cycle propulsion & thin-wing structural weight monotonicity (at equal S_ref!)
def test_06_vce_propulsion_and_thin_wing_monotonicity():
    t_lo = vce_thrust_lapse(2.02, 17280.0, bpr=0.10, reheat=False)
    t_hi = vce_thrust_lapse(2.02, 17280.0, bpr=0.55, reheat=False)
    assert t_hi < t_lo, "High BPR must degrade supersonic thrust lapse!"

    cd_lo = vce_nacelle_wave_cd(2.02, bpr=0.10, tw_sl=0.373, s_ref_full_m2=358.25)
    cd_hi = vce_nacelle_wave_cd(2.02, bpr=0.55, tw_sl=0.373, s_ref_full_m2=358.25)
    assert cd_hi > cd_lo, "High BPR must increase supersonic nacelle wave drag!"

    d_thick = ConcordeDesign19D(tc_root=0.036)
    d_thin = ConcordeDesign19D(tc_root=0.026)
    w_thick = concorde_v2_wing_weight_kg(d_thick, compute_concorde_v2_planform(d_thick), 185000.0)
    w_thin = concorde_v2_wing_weight_kg(d_thin, compute_concorde_v2_planform(d_thin), 185000.0)
    assert w_thin > w_thick, "Thinner wing must increase structural bending mass!"

    # Under equal wing area S_ref=358.25, wider equal-area span (higher AR) still increases bending weight!
    d_low_ar = ConcordeDesign19D(sweep_in_deg=79.5, sweep_mid_deg=57.5, sweep_tip_deg=78.5, eta_infl=0.49, te_sweep_deg=-7.2)
    d_high_ar = ConcordeDesign19D(sweep_in_deg=79.8, sweep_mid_deg=43.0, sweep_tip_deg=66.5, eta_infl=0.72, te_sweep_deg=+0.8)
    pf_lo, pf_hi = compute_concorde_v2_planform(d_low_ar), compute_concorde_v2_planform(d_high_ar)
    assert pf_hi["half_span_m"] > pf_lo["half_span_m"] + 2.5
    w_sb = concorde_v2_wing_weight_kg(d_low_ar, pf_lo, 185000.0)
    w_lb = concorde_v2_wing_weight_kg(d_high_ar, pf_hi, 185000.0)
    assert w_lb > w_sb, "Larger equal-area span (higher AR) must increase wing bending weight!"


# 7. Complete longitudinal stab/ctrl: real component CG, SM_low >= 0 strict, explicit dCD_trim > 0, rotation check
def test_07_complete_longitudinal_stab_and_trim_drag():
    d_base = ConcordeDesign19D(TW_sl_reheat=0.34)
    d_heavy_eng = ConcordeDesign19D(TW_sl_reheat=0.45)
    pf = compute_concorde_v2_planform(d_base)
    _, cg1, _ = concorde_v2_oew_and_cg(d_base, pf, 185000.0, 11000.0, 2.02, 216.65)
    _, cg2, _ = concorde_v2_oew_and_cg(d_heavy_eng, pf, 185000.0, 11000.0, 2.02, 216.65)
    assert cg2 > cg1 + 0.15, f"Heavier aft engines must shift x_cg_zfw aft: {cg1:.3f} -> {cg2:.3f}"

    tk = ConcordeV2TLARTask("T_STAB", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=11000.0, TOFL_max_m=3550.0, boom_max_pa=110.0)
    ev_neg_sm = _make_synthetic_eval(ConcordeDesign19D(), x_ac_low_frac=0.22)
    res_neg = evaluate_concorde_v2_mission(ev_neg_sm, tk, design_override=ConcordeDesign19D())
    assert res_neg.SM_low < 0.0
    assert res_neg.g[3] > 0.0 and not res_neg.is_feasible, "SM_low < 0 MUST trigger g4 violation!"

    ev_low_cm = _make_synthetic_eval(ConcordeDesign19D(), cm_ac_cr=-0.002)
    ev_high_cm = _make_synthetic_eval(ConcordeDesign19D(), cm_ac_cr=-0.030)
    r1 = evaluate_concorde_v2_mission(ev_low_cm, tk, design_override=ConcordeDesign19D())
    r2 = evaluate_concorde_v2_mission(ev_high_cm, tk, design_override=ConcordeDesign19D())
    assert r1.dCD_trim_cr > 0.0 and r2.dCD_trim_cr > r1.dCD_trim_cr
    assert abs(r2.delta_e_cr_deg) > abs(r1.delta_e_cr_deg)
    assert r2.fuel_burn_kg > r1.fuel_burn_kg
    assert r1.delta_e_rot_deg is not None and abs(r1.delta_e_rot_deg) > 0.5


# 8. Supersonic directional static stability Cn_beta(M_cr) & V_vtail
def test_08_supersonic_directional_stability():
    d_base = ConcordeDesign19D(S_vtail_ratio=0.095)
    pf_b = compute_concorde_v2_planform(d_base)
    cnb_202, vv_202, _ = compute_supersonic_directional_stability(d_base, pf_b, 2.02, 36.2)
    cnb_238, _, _ = compute_supersonic_directional_stability(d_base, pf_b, 2.38, 36.2)
    assert cnb_202 >= 0.0010 and vv_202 >= 0.042
    assert cnb_238 < cnb_202

    d_small_fin = ConcordeDesign19D(S_vtail_ratio=0.065)
    cnb_sm, _, _ = compute_supersonic_directional_stability(d_small_fin, compute_concorde_v2_planform(d_small_fin), 2.02, 36.2)
    assert cnb_sm < cnb_202 and cnb_sm < 0.0010
    tk_238 = ConcordeV2TLARTask("T_M238", M_cr=2.38, R_cr_km=6000.0, m_pay_kg=10000.0, TOFL_max_m=3600.0, boom_max_pa=120.0)
    res_238 = evaluate_concorde_v2_mission(_make_synthetic_eval(d_base), tk_238, design_override=d_base)
    assert res_238.details["v_cnb"] > 0.0 and res_238.g[3] > 0.0


# 9. Whitham/Carlson sonic boom monotonicity & equal-area Concorde physical calibration
def test_09_whitham_carlson_sonic_boom_monotonicity():
    base = ConcordeDesign19D()
    pf_b = compute_concorde_v2_planform(base)
    av_b = compute_design_mach_plane_av(base)
    h24 = iso_q_altitude_concorde_m(2.02, 24000.0)
    h18 = iso_q_altitude_concorde_m(2.02, 18000.0)

    bm_nom = compute_whitham_carlson_sonic_boom(base, pf_b, av_b, 2.02, h24, 24000.0, 0.77 * 185000.0 * G0)
    assert 90.0 <= bm_nom["dp_max_pa"] <= 105.0, f"C_TRUE_000 boom outside [90,105] Pa: {bm_nom['dp_max_pa']}"

    bm_hi_alt = compute_whitham_carlson_sonic_boom(base, pf_b, av_b, 2.02, h18, 18000.0, 0.77 * 185000.0 * G0)
    assert bm_hi_alt["dp_max_pa"] < bm_nom["dp_max_pa"] - 6.0

    bm_heavy = compute_whitham_carlson_sonic_boom(base, pf_b, av_b, 2.02, h24, 24000.0, 0.77 * 215000.0 * G0)
    assert bm_heavy["dp_max_pa"] > bm_nom["dp_max_pa"] + 3.0

    d_longnose = ConcordeDesign19D(f_nose=0.28)
    bm_ln = compute_whitham_carlson_sonic_boom(
        d_longnose, compute_concorde_v2_planform(d_longnose), compute_design_mach_plane_av(d_longnose),
        2.02, h24, 24000.0, 0.77 * 185000.0 * G0,
    )
    assert bm_ln["dp_max_pa"] < bm_nom["dp_max_pa"] - 2.0

    # Equal-area low-boom corner achieves >= 20% real boom reduction (< 79 Pa) WITHOUT enlarging wing area!
    lowb = ConcordeDesign19D(
        f_nose=0.28, nose_exp=1.20, k_area_waist=0.20,
        sweep_in_deg=79.50, sweep_mid_deg=44.00, sweep_tip_deg=68.50, eta_infl=0.64,
        te_sweep_deg=-2.50, tc_root=0.026, tc_tip_ratio=0.72, q_cr_kpa=17.5,
    )
    pf_lb = compute_concorde_v2_planform(lowb)
    assert abs(pf_lb["S_ref_full_m2"] - S_REF_FIXED) < 0.05
    h175 = iso_q_altitude_concorde_m(2.02, 17500.0)
    bm_lb = compute_whitham_carlson_sonic_boom(
        lowb, pf_lb, compute_design_mach_plane_av(lowb),
        2.02, h175, 17500.0, 0.77 * 165000.0 * G0,
    )
    red_pct = (bm_nom["dp_max_pa"] - bm_lb["dp_max_pa"]) / bm_nom["dp_max_pa"] * 100.0
    assert red_pct >= 20.0 and 65.0 <= bm_lb["dp_max_pa"] <= 79.0, f"Low-boom={bm_lb['dp_max_pa']} Pa ({red_pct:.1f}%)"


# 10. Upstream numerical failure zero-contamination isolation
def test_10_upstream_failure_isolation():
    d = ConcordeDesign19D()
    tk = ConcordeV2TLARTask("T_ISO", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=11000.0, TOFL_max_m=3550.0, boom_max_pa=105.0)
    for st in ("L0_FAIL", "MESH_FAIL", "CFD_DIVERGED", "CFD_UNCONVERGED"):
        ev = dict(status=st, l0=dict(design_19d=d.to_dict()), cases=[], mach_derivatives={})
        res = evaluate_concorde_v2_mission(ev, tk, design_override=d)
        assert res.status == st
        assert not res.is_feasible
        assert res.fuel_burn_kg is None and res.boom_dp_max_pa is None
        assert res.g == [1.0, 1.0, 1.0, 1.0, 1.0]
        assert res.dominant_constraint == st


# 11. Strict Equal-Area 19D Closure (Issue #38 Section 1.2)
def test_11_exact_equal_area_closure():
    rng = np.random.default_rng(20261226)
    n_legal = 0
    ars: list[float] = []
    bhs: list[float] = []
    attempts = 0
    while n_legal < 50 and attempts < 500:
        attempts += 1
        u = rng.uniform(0.0, 1.0, size=19)
        d = ConcordeDesign19D.from_unit(u)
        l0 = evaluate_l0_gate_v2(d, verify_manifold=False)
        if not l0.passed:
            continue
        gm = l0.geometry_metrics
        assert abs(gm["S_ref_full_m2"] - S_REF_FIXED) < 0.05, f"S_ref drift: {gm['S_ref_full_m2']}"
        assert HALF_SPAN_MIN_M - 1e-6 <= gm["half_span_m"] <= HALF_SPAN_MAX_M + 1e-6
        assert 1.39 <= gm["AR"] <= 2.39
        assert LAM_LE_MIN_DEG - 1e-6 <= gm["lam_le_min_deg"] <= gm["lam_le_max_deg"] <= LAM_LE_MAX_DEG + 1e-6
        ars.append(float(gm["AR"]))
        bhs.append(float(gm["half_span_m"]))
        n_legal += 1

    assert n_legal == 50, f"Only found {n_legal}/50 legal equal-area 19D samples in {attempts} attempts!"
    # Confirm wide real aspect-ratio exploration range even under S_ref ≡ 358.25 m^2
    assert (max(ars) - min(ars)) >= 0.55, f"AR range too narrow: [{min(ars):.2f}, {max(ars):.2f}]"

    # Reject out-of-range derived half_span_m (< 11.2 m extreme stubby wing)
    bad_stubby = ConcordeDesign19D(sweep_in_deg=73.5, sweep_mid_deg=61.0, sweep_tip_deg=80.5, eta_infl=0.46, te_sweep_deg=-8.5)
    r_stub = evaluate_l0_gate_v2(bad_stubby, verify_manifold=False)
    assert not r_stub.passed
    assert any("HALF_SPAN_OOB" in s or "SWEEP_IN_TOO_LOW" in s for s in r_stub.fail_reasons)
