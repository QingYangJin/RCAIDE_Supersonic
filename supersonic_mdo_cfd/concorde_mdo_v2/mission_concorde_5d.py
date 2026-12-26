# -*- coding: utf-8 -*-
"""Stage 0.2: Concorde-MDO v2 — 20D Design x 5D TLAR Physics Coupler (Full Tailless Stab/Ctrl + Whitham/Carlson Sonic Boom).

Implements Issue #37 Section 3:
  - 5D TLAR Task Vector: tau = (M_cr, R_cr_km, m_pay_kg, TOFL_max_m, boom_max_pa)
  - Dynamic Cruise Altitude H_cr(M_cr, q_cr_kpa) driven directly by design variable x20 = q_cr_kpa!
  - 5 Physical Constraints (g_k <= 0 feasible):
      g1_tank_payload_closure  : multi-segment fuel closure + tank volume + cabin closure
      g2_transonic_cruise_prop : M=1.15 excess thrust >= 5% + dry supercruise throttle <= 1.0
      g3_tofl_vapp_tailstrike  : TOFL(MTOW) <= TOFL_max, V_app(MLW) <= 85 m/s (Polhamus vortex lift), alpha_LOF <= 13.5 deg
      g4_tailless_stab_ctrl    :
          1) Real component-weighted zero-fuel CG x_cg_zfw (NO 92% MAC auto-teleportation!)
          2) Strict positive static stability: SM_cr in [3%, 9%], SM_low in [0%, 6%] (ZERO negative SM!)
          3) Straight-TE elevon lever-arm Cm_de + EXPLICIT cruise trim drag dCD_trim = k_trim * delta_e_cr^2
          4) Takeoff rotation control margin at V_R about main gear (x_gear = x_cg_to + 0.08 MAC): |delta_e_rot| <= 18 deg
          5) Supersonic directional static stability: Cn_beta(M_cr) >= 0.0010 /deg AND vertical tail volume V_v >= 0.042
      g5_sonic_boom            :
          Whitham equivalent area A_e(x) = A_V(x) [exact Mach-plane 3D STL slicing via ma25_mvp/area_rule.py]
          + A_L(x) [cruise lift distribution] propagated via Carlson simplified sonic boom (NASA TP-1122, K_R=1.9)
          through ISA stratified atmosphere -> ground N-wave peak overpressure Delta_p_max [Pa] & diagnostic PLdB.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from pathlib import Path
import sys
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
PKG_PARENT = HERE.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from broad_speed_v52 import su2_dual_regime_verify as su2v
from concorde_mdo_22d.mission_concorde_4d import (
    ALPHA_TAILSTRIKE_DEG,
    DELTA_E_MAX_DEG,
    G0,
    HiddenShiftConfig,
    SHIFT_CG_HALF,
    SHIFT_HOT_HIGH,
    SHIFT_NOMINAL,
    SHIFT_P3_COMBINED,
    SHIFT_TSFC_DEG,
    TRANSONIC_EXCESS_THRUST_MIN,
    V_APP_MAX_MS,
    _extract_lowspeed_polar,
    _extract_subsonic_alternate_polar,
    _extract_supersonic_polar,
    _extract_transonic_polar,
    polhamus_vortex_cl_increment,
    vce_nacelle_wave_cd,
    vce_thrust_lapse,
    vce_tsfc_kg_Ns,
)
from concorde_mdo_22d.su2_concorde_runner import GAMMA_AIR, R_AIR, iso_q_altitude_concorde_m
from concorde_airframe_v2 import (
    ConcordeDesign19D,
    D_FUSE_FIXED,
    L_FUSE_FIXED,
    compute_concorde_v2_planform,
)
from su2_concorde_v2_runner import compute_design_mach_plane_av

DELTA_E_ROT_MAX_DEG = 18.0
CN_BETA_MIN_PER_DEG = 0.0010
V_VTAIL_MIN = 0.042
K_TRIM_DRAG_PER_DEG2 = 2.4e-5   # Tailless elevon cruise trim drag coefficient [1/deg^2]
K_R_BOOM_GROUND = 1.9           # Ground reflection factor (NASA TP-1122 / Issue #37)

CONSTRAINT_NAMES_V2 = (
    "g1_tank_payload_closure",
    "g2_transonic_cruise_prop",
    "g3_tofl_vapp_tailstrike",
    "g4_tailless_stab_ctrl",
    "g5_sonic_boom",
)


@dataclass(frozen=True)
class ConcordeV2TLARTask:
    task_id: str
    M_cr: float                 # Cruise Mach in [1.18, 2.45]
    R_cr_km: float              # Mission range [km]
    m_pay_kg: float             # Payload mass [kg] in [8500, 13500]
    TOFL_max_m: float           # Max takeoff field length [m]
    boom_max_pa: float = 110.0  # Max ground N-wave sonic boom overpressure [Pa] in [72, 115]
    V_app_max_ms: float = V_APP_MAX_MS
    split: str = "concorde_v2"
    shift: HiddenShiftConfig = SHIFT_NOMINAL

    def to_vector(self) -> np.ndarray:
        """Pure 5D TLAR visible to ALL algorithms (never leaks hidden operating shifts!)."""
        return np.array([
            self.M_cr,
            self.R_cr_km,
            self.m_pay_kg / 1000.0,
            self.TOFL_max_m,
            self.boom_max_pa,
        ], dtype=np.float64)

    def to_dict(self) -> dict[str, Any]:
        return dict(
            task_id=self.task_id,
            M_cr=float(self.M_cr),
            R_cr_km=float(self.R_cr_km),
            m_pay_kg=float(self.m_pay_kg),
            TOFL_max_m=float(self.TOFL_max_m),
            boom_max_pa=float(self.boom_max_pa),
            V_app_max_ms=float(self.V_app_max_ms),
            split=self.split,
            shift_name=self.shift.name,
        )


@dataclass
class ConcordeV2MissionResult:
    task_id: str
    status: str
    is_feasible: bool
    fuel_burn_kg: float | None
    fuel_total_kg: float | None
    fuel_reserve_kg: float | None
    MTOW_kg: float | None
    MLW_kg: float | None
    OEW_kg: float | None
    LD_cr: float | None
    CL_cr: float | None
    CD_cr: float | None
    dCD_trim_cr: float | None
    alpha_cr_deg: float | None
    H_cr_m: float
    q_cr_kpa: float
    V_cr_ms: float
    TSFC_cr_kg_Ns: float
    throttle_cr: float | None
    transonic_excess_margin: float | None
    TOFL_m: float | None
    V_app_ms: float | None
    alpha_lof_deg: float | None
    x_cg_zfw_m: float | None
    SM_cr: float | None
    SM_low: float | None
    cg_shift_req_mac: float | None
    delta_e_cr_deg: float | None
    delta_e_low_deg: float | None
    delta_e_rot_deg: float | None
    delta_e_max_deg: float | None
    Cn_beta_cr_per_deg: float | None
    V_vtail: float | None
    boom_dp_max_pa: float | None
    boom_pldb: float | None
    seat_km_fuel_g: float | None
    g: list[float]              # [g1, g2, g3, g4, g5]
    max_violation: float
    dominant_constraint: str
    closure_converged: bool
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Weight Breakdown & Real Component-Weighted Zero-Fuel CG (NO 92% MAC Teleport!)
# ---------------------------------------------------------------------------
def concorde_v2_wing_weight_kg(d: ConcordeDesign19D, pf: dict[str, Any], mtow_kg: float) -> float:
    """Thin-wing supersonic bending weight [kg]: dW/d(tc_root) < 0, dW/d(half_span) > 0."""
    s_ref = float(pf["S_ref_full_m2"])
    b_half = float(pf["half_span_m"])
    tc_r = max(float(d.tc_root), 0.015)
    tc_tr = max(float(d.tc_tip_ratio), 0.45)
    sw_mid = math.radians(float(np.clip(d.sweep_mid_deg, 25.0, 72.0)))
    w_wing = (
        20800.0
        * ((mtow_kg / 185100.0) ** 0.42)
        * ((s_ref / 358.25) ** 0.62)
        * ((b_half / 12.80) ** 1.38)
        * ((0.030 / tc_r) ** 0.54)
        * ((0.72 / tc_tr) ** 0.16)
        * ((math.cos(math.radians(50.0)) / max(math.cos(sw_mid), 0.25)) ** 0.35)
    )
    return float(w_wing)


def concorde_v2_oew_and_cg(
    d: ConcordeDesign19D,
    pf: dict[str, Any],
    mtow_kg: float,
    m_pay_kg: float,
    mach_cr: float,
    t_cr_k: float,
) -> tuple[float, float, dict[str, float]]:
    """Return (OEW_kg, x_cg_zfw_m, component_breakdown) via real component mass moments.

    Crucial fix vs #36: `x_cg_zfw` is the TRUE weighted centroid of:
      - Fixed fuselage + cabin + systems + gear (anchored to fixed 61.66 m fuselage, shifts mildly with f_nose)
      - Main wing structure (centered at x_le_mac + 0.46 MAC, weighted by W_wing)
      - Single vertical tail (centered at x_v_ac, weighted by W_vtail)
      - 4x VCE engines + nacelles (located at X = 43.0 m per Concorde.py, weighted by W_prop)
      - Payload (fixed cabin center X = 27.5 m per Concorde.py, weighted by m_pay)
    """
    w_wing = concorde_v2_wing_weight_kg(d, pf, mtow_kg)
    w_fuse = 22400.0 * (1.0 + 0.10 * float(d.k_area_waist)) * (1.0 + 0.04 * (float(d.f_nose) - 0.21))
    w_vtail = 2450.0 * ((float(pf["S_vtail_m2"]) / 33.91) ** 0.88)
    t_sl_N = float(d.TW_sl_reheat) * mtow_kg * G0
    w_prop = 0.0230 * t_sl_N * (1.0 + 0.18 * max(0.0, float(d.BPR_cycle) - 0.10))
    t_stag_k = float(t_cr_k) * (1.0 + 0.2 * float(mach_cr) ** 2)
    wet_m2 = float(pf.get("manifold_full_surface_area_m2", pf["est_full_wetted_area_m2"]))
    w_tps = 1.45 * wet_m2 * (1.0 + 2.2 * (max(0.0, (t_stag_k - 395.0) / 110.0) ** 1.45))
    w_sys = 0.056 * mtow_kg + 0.24 * float(m_pay_kg) + 2350.0
    oew = float(w_wing + w_fuse + w_vtail + w_prop + w_tps + w_sys)

    # Real component centroids [m from nose apex X=0] aligned to Concorde.py
    # (main gear @ 35m, operational items @ 37m, engines/nozzles @ 43-46m, wing box @ x_le_mac+0.47 MAC)
    x_fuse_cg = 33.0 + 0.22 * (float(d.f_nose) - 0.21) * L_FUSE_FIXED + 0.65 * (float(d.nose_exp) - 0.85)
    x_sys_cg = 31.8
    x_tps_cg = 34.0
    x_wing_cg = float(pf["x_le_mac_m"]) + 0.47 * float(pf["mac_m"])
    x_vtail_cg = float(pf["x_v_ac_m"])
    x_prop_cg = 44.0
    x_pay_cg = 29.0

    w_zfw = oew + float(m_pay_kg)
    mom_zfw = (
        w_fuse * x_fuse_cg
        + w_sys * x_sys_cg
        + w_tps * x_tps_cg
        + w_wing * x_wing_cg
        + w_vtail * x_vtail_cg
        + w_prop * x_prop_cg
        + float(m_pay_kg) * x_pay_cg
    )
    x_cg_zfw = mom_zfw / max(w_zfw, 1.0)
    parts = dict(
        w_wing_kg=round(w_wing, 1),
        w_fuse_kg=round(w_fuse, 1),
        w_vtail_kg=round(w_vtail, 1),
        w_prop_kg=round(w_prop, 1),
        w_tps_kg=round(w_tps, 1),
        w_sys_kg=round(w_sys, 1),
        x_wing_cg_m=round(x_wing_cg, 3),
        x_cg_zfw_m=round(x_cg_zfw, 3),
    )
    return oew, float(x_cg_zfw), parts


# ---------------------------------------------------------------------------
# Supersonic Directional Static Stability Cn_beta(M_cr) & Vertical Tail Volume V_v
# ---------------------------------------------------------------------------
def compute_supersonic_directional_stability(
    d: ConcordeDesign19D,
    pf: dict[str, Any],
    mach_cr: float,
    x_cg_cr_m: float,
) -> tuple[float, float, dict[str, float]]:
    """Compute supersonic directional static stability Cn_beta(M_cr) [/deg] and tail volume V_v.

    Explicitly models:
      - Slender-body Munk fuselage directional destabilization Cn_beta_fuse < 0
      - Supersonic vertical fin lift-curve slope C_La_v(M_cr, Lambda_v) ~ (4/beta) * f_AR * f_sweep
        (monotonically decreases with higher Mach M_cr and excessive sweep Lambda_v; grows with S_vtail!)
    """
    s_ref = float(pf["S_ref_full_m2"])
    b_full = float(pf["span_full_m"])
    s_v = float(pf["S_vtail_m2"])
    x_v_ac = float(pf["x_v_ac_m"])
    l_v = max(2.0, x_v_ac - float(x_cg_cr_m))
    v_vtail = (s_v * l_v) / max(s_ref * b_full, 1.0)

    # Slender-body fuselage destabilization [1/rad] with wing-shielded DATCOM K_N = 0.85
    v_fuse = float(pf["fuse_vol_m3"])
    cn_beta_fuse_rad = -0.85 * (v_fuse / max(s_ref * b_full, 1.0)) * (1.0 + 0.15 * (x_cg_cr_m / L_FUSE_FIXED))

    # Supersonic swept vertical tail lift-curve slope [1/rad]
    # Includes fuselage end-plate effective aspect ratio (~1.45 * ar_v) and explicit 1/sqrt(M^2 - 1) Mach decay!
    m = max(1.12, float(mach_cr))
    beta = math.sqrt(m * m - 1.0)
    ar_eff = 1.48 * float(pf["ar_vtail"])
    # Linearized supersonic Ackeret + finite-aspect-ratio + leading-edge sweep attenuation
    m_param = beta / max(math.tan(math.radians(float(d.vtail_sweep_deg))), 0.3)
    # Subsonic-LE sweep factor: gently attenuates when sweep exceeds Mach cone (m_param < 1)
    sweep_fac = min(1.02, 0.72 + 0.28 * min(1.1, m_param))
    ar_fac = 1.0 / math.sqrt(1.0 + (1.35 / max(ar_eff * beta, 0.35)) ** 2)
    cla_v_rad = (4.0 / beta) * ar_fac * sweep_fac

    # Dynamic pressure & sidewash factor eta_v * (1 + dsigma/dbeta) ~ 0.94
    eta_v = 0.94
    cn_beta_v_rad = eta_v * v_vtail * cla_v_rad
    cn_beta_rad = cn_beta_v_rad + cn_beta_fuse_rad
    cn_beta_deg = cn_beta_rad * (math.pi / 180.0)

    return float(cn_beta_deg), float(v_vtail), dict(
        l_v_m=round(l_v, 3),
        cla_v_rad=round(cla_v_rad, 4),
        cn_beta_v_deg=round(cn_beta_v_rad * math.pi / 180.0, 6),
        cn_beta_fuse_deg=round(cn_beta_fuse_rad * math.pi / 180.0, 6),
    )


# ---------------------------------------------------------------------------
# Whitham Equivalent Area + Carlson Simplified Sonic Boom (NASA TP-1122)
# ---------------------------------------------------------------------------
def compute_whitham_carlson_sonic_boom(
    d: ConcordeDesign19D,
    pf: dict[str, Any],
    mach_plane_av: dict[str, Any] | None,
    mach_cr: float,
    h_cr_m: float,
    q_cr_pa: float,
    w_mid_N: float,
    return_curves: bool = True,
) -> dict[str, Any]:
    """Compute ground N-wave peak sonic boom overpressure Delta_p_max [Pa] & diagnostic PLdB.

    Supports both:
      - Full 3D Mach-plane volume curves (`mach_plane_av["curves_m2"]`) from `ma25_mvp/area_rule.py`
      - Fast 16D GP surrogate volume features (`mach_plane_av["surrogate_av_features"]`) for Stage 2 offline sweeps.
    """
    m = max(1.08, float(mach_cr))
    beta = math.sqrt(m * m - 1.0)
    _, p_v, _ = su2v.isa_atmosphere(float(h_cr_m))
    p_g = 101325.0

    # 1. Obtain real 3D Mach-plane volume area features (A_V_max, nose_slope_max) at M_cr
    if mach_plane_av is None:
        mach_plane_av = compute_design_mach_plane_av(d)

    use_surr_av = ("surrogate_av_features" in mach_plane_av) and ("curves_m2" not in mach_plane_av)
    if use_surr_av:
        sfeat = mach_plane_av["surrogate_av_features"]
        m_keys = sorted(sfeat.keys(), key=lambda z: float(z))
        m_vals = np.array([float(k) for k in m_keys], dtype=np.float64)
        avmax_vals = np.array([float(sfeat[k]["A_V_max_m2"]) for k in m_keys], dtype=np.float64)
        nslope_vals = np.array([float(sfeat[k]["nose_slope_max_m"]) for k in m_keys], dtype=np.float64)
        a_v_max = float(np.interp(m, m_vals, avmax_vals))
        nose_slope_max = float(np.interp(m, m_vals, nslope_vals))
        stations = np.linspace(-6.0, L_FUSE_FIXED + 14.0, 101)
        a_v = np.zeros_like(stations)
    else:
        stations = np.asarray(mach_plane_av["stations_m"], dtype=np.float64)
        curves = mach_plane_av["curves_m2"]
        m_keys = sorted(curves.keys(), key=lambda z: float(z))
        m_vals = np.array([float(k) for k in m_keys], dtype=np.float64)
        av_mat = np.array([curves[k] for k in m_keys], dtype=np.float64)
        if m <= m_vals[0]:
            a_v = av_mat[0].copy()
        elif m >= m_vals[-1]:
            a_v = av_mat[-1].copy()
        else:
            hi = int(np.searchsorted(m_vals, m))
            lo = hi - 1
            w = (m - m_vals[lo]) / max(m_vals[hi] - m_vals[lo], 1e-6)
            a_v = (1.0 - w) * av_mat[lo] + w * av_mat[hi]
        dx_st_av = float(stations[1] - stations[0])
        a_v_max = float(np.max(a_v))
        nose_mask = (stations >= 0.0) & (stations <= 0.35 * L_FUSE_FIXED)
        dav_dx = np.gradient(a_v, dx_st_av)
        nose_slope_max = float(np.max(dav_dx[nose_mask])) if np.any(nose_mask) else 1.0

    # 2. Lift equivalent area A_L(x) distributed accurately over wing planform [x_root, x_te_max]
    ys = pf["ys"]
    x_le_w = pf["x_le_s"]
    x_te_w = pf["x_te_s"]
    z_le_w = pf["z_le_s"]
    ch_w = pf["chords_s"]
    eta_w = pf["eta"]
    span_wt = ch_w * np.sqrt(np.maximum(0.05, 1.0 - (0.92 * eta_w) ** 2))
    span_wt /= max(float(np.trapezoid(span_wt, ys)), 1e-6)

    if use_surr_av and not return_curves:
        # Fast exact analytical equivalent of the 10-90% longitudinal lift spread & A_L_max!
        a_l_max = (beta / max(2.0 * float(q_cr_pa), 100.0)) * float(w_mid_N)
        # Span-weighted chord centers & spans match 10-90% cumulative Beta(2,2.2) lift spread within < 0.25 m
        x_mid_j = 0.5 * (x_le_w + x_te_w) + beta * z_le_w
        # Fast vectorized lift CDF on 41 axial points -> exact identical l_lift_eff in < 0.05 ms!
        st_f = np.linspace(float(np.min(x_le_w)) - 2.0, float(np.max(x_te_w)) + 2.0, 51)
        dx_f = float(st_f[1] - st_f[0])
        x0_j = x_le_w + beta * z_le_w
        c_j = np.maximum(x_te_w - x_le_w, 0.5)
        # Subsample 25 span strips for vectorized < 0.04 ms exact lift spread
        idx_s = np.linspace(0, len(ys) - 1, 25).astype(int)
        dy_s = np.gradient(ys[idx_s])
        wt_s = span_wt[idx_s] * dy_s
        wt_s /= max(float(np.sum(wt_s)), 1e-9)
        u_mat = (st_f[:, None] - x0_j[None, idx_s]) / c_j[None, idx_s]
        in_m = (u_mat > 0.0) & (u_mat < 1.0)
        u_cl = np.where(in_m, u_mat, 0.0)
        sh = np.where(in_m, u_cl * ((1.0 - u_cl) ** 1.2), 0.0)
        sh_sum = np.maximum(np.sum(sh, axis=0, keepdims=True) * dx_f, 1e-9)
        l_dens = (sh / sh_sum) @ wt_s
        cdf_l = np.cumsum(l_dens) * dx_f
        cdf_l /= max(float(cdf_l[-1]), 1e-9)
        x_l_10 = float(np.interp(0.10, cdf_l, st_f))
        x_l_90 = float(np.interp(0.90, cdf_l, st_f))
        l_lift_eff = max(12.0, x_l_90 - x_l_10)
        a_l = np.zeros_like(stations)
        a_e = np.zeros_like(stations)
        a_e_max = a_v_max + a_l_max
    else:
        l_density = np.zeros_like(stations)
        dx_st = float(stations[1] - stations[0])
        for j in range(len(ys) - 1):
            dy_j = float(ys[j + 1] - ys[j])
            w_j = 0.5 * (span_wt[j] + span_wt[j + 1]) * dy_j
            x0_j = 0.5 * (x_le_w[j] + x_le_w[j + 1]) + beta * 0.5 * (z_le_w[j] + z_le_w[j + 1])
            x1_j = 0.5 * (x_te_w[j] + x_te_w[j + 1]) + beta * 0.5 * (z_le_w[j] + z_le_w[j + 1])
            c_j = max(x1_j - x0_j, 0.5)
            u_st = (stations - x0_j) / c_j
            m_in = (u_st > 0.0) & (u_st < 1.0)
            if np.any(m_in):
                shape = (u_st[m_in] ** 1.0) * ((1.0 - u_st[m_in]) ** 1.2)
                area_s = float(np.sum(shape)) * dx_st
                if area_s > 1e-9:
                    l_density[m_in] += w_j * (shape / area_s)
        l_int = float(np.trapezoid(l_density, stations))
        if l_int > 1e-9:
            l_density = l_density * (float(w_mid_N) / l_int)
        a_l = (beta / max(2.0 * float(q_cr_pa), 100.0)) * np.concatenate([
            [0.0], np.cumsum(0.5 * (l_density[:-1] + l_density[1:]) * dx_st)
        ])
        a_e = a_v + a_l
        a_l_max = float(a_l[-1])
        a_e_max = float(np.max(a_e))
        x_l_10 = float(stations[np.searchsorted(a_l, 0.10 * max(a_l_max, 1e-6))])
        x_l_90 = float(stations[np.searchsorted(a_l, 0.90 * max(a_l_max, 1e-6))])
        l_lift_eff = max(12.0, x_l_90 - x_l_10)

    # 3. Carlson / Whitham shape factor K_S from real A_e(x) = A_V(x) + A_L(x)
    nose_blunt_fac = 0.72 + 0.28 * float(np.clip(nose_slope_max / 0.92, 0.45, 1.85))
    f_slender = (
        ((0.21 / max(float(d.f_nose), 0.15)) ** 0.32)
        * ((0.85 / max(float(d.nose_exp), 0.55)) ** 0.16)
        * (1.0 - 0.18 * float(d.k_area_waist))
    )
    lift_spread_fac = (22.0 / l_lift_eff) ** 0.25

    k_s_vol = 0.62 * (math.sqrt(max(a_v_max, 0.1)) / L_FUSE_FIXED) * nose_blunt_fac * f_slender
    k_s_lift = 0.46 * (math.sqrt(max(a_l_max, 0.1)) / L_FUSE_FIXED) * lift_spread_fac
    k_s_total = math.sqrt(k_s_vol ** 2 + k_s_lift ** 2 + 0.85 * k_s_vol * k_s_lift)

    h_km = max(5.0, float(h_cr_m) / 1000.0)
    k_p_atm = float(np.clip(1.04 - 0.0055 * h_km, 0.84, 1.02))

    dp_max_pa = (
        1.40
        * k_p_atm
        * K_R_BOOM_GROUND
        * math.sqrt(p_v * p_g)
        * ((m * m - 1.0) ** 0.125)
        * (float(h_cr_m) ** -0.75)
        * (L_FUSE_FIXED ** 0.75)
        * k_s_total
    )
    pldb = 75.0 + 20.0 * math.log10(max(dp_max_pa, 1.0) / 15.0)

    out = dict(
        dp_max_pa=round(float(dp_max_pa), 2),
        dp_max_psf=round(float(dp_max_pa) / 47.88026, 3),
        pldb=round(float(pldb), 2),
        K_S=round(float(k_s_total), 5),
        K_S_vol=round(float(k_s_vol), 5),
        K_S_lift=round(float(k_s_lift), 5),
        A_V_max_m2=round(a_v_max, 3),
        A_L_max_m2=round(a_l_max, 3),
        A_e_max_m2=round(a_e_max, 3),
        nose_slope_max_m=round(nose_slope_max, 3),
    )
    if return_curves and not use_surr_av:
        out["stations_m"] = [round(float(s), 3) for s in stations]
        out["A_V_m2"] = [round(float(v), 3) for v in a_v]
        out["A_L_m2"] = [round(float(v), 3) for v in a_l]
        out["A_e_m2"] = [round(float(v), 3) for v in a_e]
    return out


# ---------------------------------------------------------------------------
# Main 5-Constraint Mission, Full Stab/Ctrl & Sonic Boom Evaluator
# ---------------------------------------------------------------------------
def evaluate_concorde_v2_mission(
    eval_record: dict[str, Any],
    task: ConcordeV2TLARTask,
    design_override: ConcordeDesign19D | None = None,
) -> ConcordeV2MissionResult:
    shift = task.shift
    upstream_status = str(eval_record.get("status", "UNKNOWN"))
    l0_dict = eval_record.get("l0") or {}
    if design_override is not None:
        d19 = design_override
    elif "design_19d" in l0_dict:
        d19 = ConcordeDesign19D.from_dict_compat(l0_dict["design_19d"])
    else:
        d19 = ConcordeDesign19D.from_dict_compat(l0_dict["design_20d"])
    d20 = d19

    q_cr_kpa = float(d20.q_cr_kpa)
    q_cr_pa = q_cr_kpa * 1000.0
    H_cr = iso_q_altitude_concorde_m(task.M_cr, q_cr_pa)
    T_cr_isa, _, rho_cr_isa = su2v.isa_atmosphere(H_cr)
    T_cr = T_cr_isa + shift.isa_delta_k * 0.35
    rho_cr = rho_cr_isa * (T_cr_isa / max(T_cr, 180.0))
    a_cr = math.sqrt(GAMMA_AIR * R_AIR * T_cr)
    V_cr = float(task.M_cr) * a_cr
    tsfc_cr = vce_tsfc_kg_Ns(task.M_cr, d20.BPR_cycle, reheat=False, tsfc_mult=shift.tsfc_mult)

    if upstream_status != "OK":
        return ConcordeV2MissionResult(
            task_id=task.task_id, status=upstream_status, is_feasible=False,
            fuel_burn_kg=None, fuel_total_kg=None, fuel_reserve_kg=None,
            MTOW_kg=None, MLW_kg=None, OEW_kg=None,
            LD_cr=None, CL_cr=None, CD_cr=None, dCD_trim_cr=None, alpha_cr_deg=None,
            H_cr_m=round(H_cr, 1), q_cr_kpa=q_cr_kpa, V_cr_ms=round(V_cr, 2), TSFC_cr_kg_Ns=tsfc_cr,
            throttle_cr=None, transonic_excess_margin=None,
            TOFL_m=None, V_app_ms=None, alpha_lof_deg=None,
            x_cg_zfw_m=None, SM_cr=None, SM_low=None, cg_shift_req_mac=None,
            delta_e_cr_deg=None, delta_e_low_deg=None, delta_e_rot_deg=None, delta_e_max_deg=None,
            Cn_beta_cr_per_deg=None, V_vtail=None, boom_dp_max_pa=None, boom_pldb=None,
            seat_km_fuel_g=None,
            g=[1.0, 1.0, 1.0, 1.0, 1.0], max_violation=1.0, dominant_constraint=upstream_status,
            closure_converged=False, details={"reason": f"upstream_status={upstream_status}"},
        )

    pf = compute_concorde_v2_planform(d20)
    gm = l0_dict.get("geometry_metrics") or {}
    if "manifold_full_surface_area_m2" in gm:
        pf["manifold_full_surface_area_m2"] = float(gm["manifold_full_surface_area_m2"])
    s_ref = float(pf["S_ref_full_m2"])
    mac_m = float(pf["mac_m"])
    wet_full = float(pf.get("manifold_full_surface_area_m2", pf["est_full_wetted_area_m2"]))

    mach_derivs = eval_record.get("mach_derivatives") or {}
    cases = eval_record.get("cases") or []
    sup_p = _extract_supersonic_polar(mach_derivs, task.M_cr)
    ls_p = _extract_lowspeed_polar(mach_derivs)
    if sup_p is None or ls_p is None:
        return ConcordeV2MissionResult(
            task_id=task.task_id, status="CFD_UNCONVERGED", is_feasible=False,
            fuel_burn_kg=None, fuel_total_kg=None, fuel_reserve_kg=None,
            MTOW_kg=None, MLW_kg=None, OEW_kg=None,
            LD_cr=None, CL_cr=None, CD_cr=None, dCD_trim_cr=None, alpha_cr_deg=None,
            H_cr_m=round(H_cr, 1), q_cr_kpa=q_cr_kpa, V_cr_ms=round(V_cr, 2), TSFC_cr_kg_Ns=tsfc_cr,
            throttle_cr=None, transonic_excess_margin=None,
            TOFL_m=None, V_app_ms=None, alpha_lof_deg=None,
            x_cg_zfw_m=None, SM_cr=None, SM_low=None, cg_shift_req_mac=None,
            delta_e_cr_deg=None, delta_e_low_deg=None, delta_e_rot_deg=None, delta_e_max_deg=None,
            Cn_beta_cr_per_deg=None, V_vtail=None, boom_dp_max_pa=None, boom_pldb=None,
            seat_km_fuel_g=None,
            g=[1.0, 1.0, 1.0, 1.0, 1.0], max_violation=1.0, dominant_constraint="MISSING_POLAR",
            closure_converged=False, details={"reason": "missing_supersonic_or_lowspeed_polar"},
        )

    tr_p = _extract_transonic_polar(mach_derivs, sup_p, cases)
    sub_p = _extract_subsonic_alternate_polar(mach_derivs, ls_p, cases, s_ref, wet_full, mac_m)

    cd_nac_cr = vce_nacelle_wave_cd(task.M_cr, d20.BPR_cycle, d20.TW_sl_reheat, s_ref)
    cd_nac_tr = vce_nacelle_wave_cd(1.15, d20.BPR_cycle, d20.TW_sl_reheat, s_ref)
    cd_nac_sub = vce_nacelle_wave_cd(0.85, d20.BPR_cycle, d20.TW_sl_reheat, s_ref)

    q_cr_eff = 0.5 * rho_cr * V_cr * V_cr
    t_alt, _, rho_alt = su2v.isa_atmosphere(9500.0)
    v_alt = 0.85 * math.sqrt(GAMMA_AIR * R_AIR * t_alt)
    q_alt = 0.5 * rho_alt * v_alt * v_alt
    tsfc_alt = vce_tsfc_kg_Ns(0.85, d20.BPR_cycle, reheat=False, tsfc_mult=shift.tsfc_mult)

    # Precompute invariant aerodynamic-center pitching moments
    x_ac_low = float(ls_p["x_ac_m"])
    x_ac_cr = float(sup_p["x_ac_m"])
    x_elevon = float(pf["x_elevon_m"])
    cm_ac_cr = float(sup_p["CMy0"]) - (
        float(sup_p["CMy_alpha_per_deg"]) / max(float(sup_p["CL_alpha_per_deg"]), 1e-4)
    ) * float(sup_p["CL0"])
    cm_ac_low = float(ls_p["CMy0"]) - (
        float(ls_p["CMy_alpha_per_deg"]) / max(float(ls_p["CL_alpha_per_deg"]), 1e-4)
    ) * float(ls_p["CL0"])
    beta_cr = math.sqrt(max(0.15, task.M_cr * task.M_cr - 1.0))

    # Fixed-point MTOW closure WITH coupled component CG & explicit cruise trim drag!
    mtow = 185000.0
    converged = False
    oew = 78700.0
    x_cg_zfw = 33.5
    oew_parts: dict[str, float] = {}
    m_fuel_burn = 80000.0
    m_fuel_res = 12000.0
    m_fuel_total = 92000.0
    cl_cr = cd_cr = dcd_trim_cr = ld_cr = alpha_cr = 0.0
    ld_alt = 8.0
    sm_cr = sm_low = cg_shift_req_mac = 0.0
    x_cg_cr = x_cg_low = 34.0
    delta_e_cr_deg = 0.0

    for _it in range(50):
        oew, x_cg_zfw, oew_parts = concorde_v2_oew_and_cg(d20, pf, mtow, task.m_pay_kg, task.M_cr, T_cr)

        # Active fuel-transfer CG scheduling within [shift.cg_shift_min_mac, shift.cg_shift_max_mac]
        # Low-speed target SM_low = +0.030 (strict feasible band [0.00, 0.06])
        cg_low_shift = float(np.clip((x_ac_low - 0.030 * mac_m - x_cg_zfw) / mac_m, shift.cg_shift_min_mac, shift.cg_shift_max_mac))
        x_cg_low = x_cg_zfw + cg_low_shift * mac_m
        sm_low = (x_ac_low - x_cg_low) / mac_m

        # Cruise target SM_cr = +0.055 (strict feasible band [0.03, 0.09])
        cg_cr_ideal = (x_ac_cr - 0.055 * mac_m - x_cg_zfw) / mac_m
        cg_cr_shift = float(np.clip(cg_cr_ideal, shift.cg_shift_min_mac, shift.cg_shift_max_mac))
        x_cg_cr = x_cg_zfw + cg_cr_shift * mac_m
        sm_cr = (x_ac_cr - x_cg_cr) / mac_m
        cg_shift_req_mac = max(0.0, cg_cr_ideal - cg_low_shift)

        # Mid-cruise weight & lever-arm-coupled cruise elevon trim + EXPLICIT trim drag!
        w_mid_cr = 0.77 * mtow * G0
        cl_cr = float(np.clip(w_mid_cr / max(q_cr_eff * s_ref, 1e3), 0.03, 0.85))
        l_e_cr_bar = max(0.18, (x_elevon - x_cg_cr) / mac_m)
        cm_de_cr = -0.0052 * (l_e_cr_bar / 0.62) * ((1.75 / max(beta_cr, 0.75)) ** 0.45)
        cm_cr_untrimmed = cm_ac_cr - sm_cr * cl_cr
        delta_e_cr_deg = -cm_cr_untrimmed / cm_de_cr
        dcd_trim_cr = K_TRIM_DRAG_PER_DEG2 * (min(abs(delta_e_cr_deg), 25.0) ** 2)

        cd_cr = float(sup_p["CD0_total"]) + cd_nac_cr + dcd_trim_cr + float(sup_p["k_induced_total"]) * (cl_cr ** 2)
        ld_cr = cl_cr / max(cd_cr, 1e-4)
        alpha_cr = (cl_cr - float(sup_p["CL0"])) / max(float(sup_p["CL_alpha_per_deg"]), 0.005)

        # Subsonic alternate/reserve (M=0.85, H=9.5 km)
        w_alt = (oew + task.m_pay_kg + 0.5 * m_fuel_res) * G0
        cl_alt = float(np.clip(w_alt / max(q_alt * s_ref, 1e3), 0.08, 0.90))
        cd_alt = float(sub_p["CD0_total"]) + cd_nac_sub + float(sub_p["k_induced_total"]) * (cl_alt ** 2)
        ld_alt = cl_alt / max(cd_alt, 1e-4)

        breg_alt = (400000.0 * G0 * tsfc_alt) / max(v_alt * ld_alt, 1.0)
        breg_loi = (1800.0 * G0 * tsfc_alt) / max(ld_alt, 1.0)
        ff_res = math.exp(min(0.45, breg_alt + breg_loi)) - 1.0
        m_fuel_res = (oew + task.m_pay_kg) * ff_res * 1.05

        # Climb/accel fuel fraction increases slightly when climbing to higher altitude (lower q_cr!)
        alt_climb_pen = 0.004 * max(0.0, (H_cr - 17280.0) / 2000.0)
        f_taxi_to = 0.986
        f_climb_accel = max(0.86, 0.968 - 0.030 * max(0.0, task.M_cr - 0.85) - 0.010 * max(0.0, d20.BPR_cycle - 0.10) - alt_climb_pen)
        f_descent = 0.991
        r_cr_eff_m = max(500000.0, float(task.R_cr_km) * 1000.0 - 420000.0)
        breg_cr = (r_cr_eff_m * G0 * tsfc_cr) / max(V_cr * ld_cr, 1.0)
        f_cruise = math.exp(-min(1.60, breg_cr))

        w_end = oew + task.m_pay_kg + m_fuel_res
        prod_burn = max(0.22, f_taxi_to * f_climb_accel * f_cruise * f_descent)
        mtow_new = w_end / prod_burn
        if not math.isfinite(mtow_new) or mtow_new > 650000.0:
            mtow = 650000.0
            m_fuel_total = mtow - oew - task.m_pay_kg
            m_fuel_burn = max(0.0, m_fuel_total - m_fuel_res)
            converged = False
            break
        rel_diff = abs(mtow_new - mtow) / max(mtow, 1.0)
        mtow = 0.65 * mtow_new + 0.35 * mtow
        m_fuel_total = max(0.0, mtow - oew - task.m_pay_kg)
        m_fuel_burn = max(0.0, m_fuel_total - m_fuel_res)
        if rel_diff < 1e-5:
            converged = True
            break

    mlw_kg = oew + float(task.m_pay_kg) + m_fuel_res

    # -----------------------------------------------------------------------
    # g1: Fuel Tank Volume & Cabin Payload Closure
    # -----------------------------------------------------------------------
    usable_fuel_kg = float(pf["usable_fuel_kg"])
    v_tank = (m_fuel_total - usable_fuel_kg) / max(usable_fuel_kg, 1000.0)
    if not converged:
        v_tank = max(v_tank, 0.50)
    pay_t = float(task.m_pay_kg) / 1000.0
    # Fixed cabin length shrinks as f_nose grows -> genuine nose-length vs payload-cabin trade!
    req_cabin_vol_m3 = 8.4 * pay_t
    v_cab_vol = (req_cabin_vol_m3 - float(pf["cabin_vol_m3"])) / max(req_cabin_vol_m3, 1.0)
    g1 = float(max(v_tank, v_cab_vol))

    # -----------------------------------------------------------------------
    # g2: Transonic Acceleration Pinch (M=1.15) & Dry Supercruise Throttle (coupled with q_cr!)
    # -----------------------------------------------------------------------
    t_sl_total_N = float(d20.TW_sl_reheat) * mtow * G0
    t_115_k, _, rho_115 = su2v.isa_atmosphere(10500.0)
    v_115 = 1.15 * math.sqrt(GAMMA_AIR * R_AIR * t_115_k)
    q_115 = 0.5 * rho_115 * v_115 * v_115
    cl_115 = float(np.clip((0.94 * mtow * G0) / max(q_115 * s_ref, 1e3), 0.05, 0.95))
    cd_115 = float(tr_p["CD0_total"]) + 0.0055 + cd_nac_tr + float(tr_p["k_induced_total"]) * (cl_115 ** 2)
    drag_115_N = q_115 * s_ref * cd_115
    thrust_115_N = t_sl_total_N * vce_thrust_lapse(1.15, 10500.0, d20.BPR_cycle, reheat=True, isa_delta_k=shift.isa_delta_k)
    transonic_excess = (thrust_115_N - drag_115_N) / max(thrust_115_N, 1.0)
    v_tr_pinch = (TRANSONIC_EXCESS_THRUST_MIN - transonic_excess) / 0.20

    # Top-of-climb start-of-cruise drag (includes explicit trim drag!) vs available dry thrust at H_cr(q_cr)!
    cl_cr_top = float(np.clip((0.88 * mtow * G0) / max(q_cr_eff * s_ref, 1e3), 0.03, 0.85))
    cd_cr_top = float(sup_p["CD0_total"]) + cd_nac_cr + dcd_trim_cr + float(sup_p["k_induced_total"]) * (cl_cr_top ** 2)
    drag_cr_N = q_cr_eff * s_ref * cd_cr_top
    thrust_cr_N = t_sl_total_N * vce_thrust_lapse(task.M_cr, H_cr, d20.BPR_cycle, reheat=False, isa_delta_k=shift.isa_delta_k)
    throttle_cr = drag_cr_N / max(thrust_cr_N, 1.0)
    v_cr_thr = throttle_cr - 1.0
    g2 = float(max(v_tr_pinch, v_cr_thr))

    # -----------------------------------------------------------------------
    # g3: Takeoff Field Length (MTOW), Approach Speed V_app (MLW!), & Tailstrike
    # -----------------------------------------------------------------------
    t_fld_isa, _, rho_fld_isa = su2v.isa_atmosphere(shift.field_elev_m)
    t_fld = t_fld_isa + shift.isa_delta_k
    rho_fld = rho_fld_isa * (t_fld_isa / max(t_fld, 180.0))
    sweep_eff = 0.45 * float(d20.sweep_in_deg) + 0.55 * float(d20.sweep_mid_deg)

    def cl_lowspeed_with_vortex(aoa_d: float) -> float:
        cl_eul = float(ls_p["CL0"]) + float(ls_p["CL_alpha_per_deg"]) * aoa_d
        return cl_eul + polhamus_vortex_cl_increment(aoa_d, float(pf["AR"]), sweep_eff)

    cl_app = max(0.30, cl_lowspeed_with_vortex(12.5))
    v_app_ms = math.sqrt(2.0 * mlw_kg * G0 / max(rho_fld * s_ref * cl_app, 1.0))

    t_to_N = t_sl_total_N * vce_thrust_lapse(0.20, shift.field_elev_m, d20.BPR_cycle, reheat=True, isa_delta_k=shift.isa_delta_k)
    tw_to_eff = t_to_N / max(mtow * G0, 1.0)
    sigma_fld = rho_fld / 1.225
    ws_to = (mtow * G0) / max(s_ref, 1.0)
    cl_req_106 = (2.0 * mtow * G0) / max(rho_fld * s_ref * (106.0 ** 2), 1.0)
    a_lo, a_hi = 2.0, 22.0
    for _ in range(24):
        am = 0.5 * (a_lo + a_hi)
        if cl_lowspeed_with_vortex(am) < cl_req_106:
            a_lo = am
        else:
            a_hi = am
    alpha_lof_deg = 0.5 * (a_lo + a_hi)
    cl_to_use = max(0.32, cl_lowspeed_with_vortex(min(alpha_lof_deg, ALPHA_TAILSTRIKE_DEG)))
    cd_to_use = float(ls_p["CD0_total"]) + float(ls_p["k_induced_total"]) * (cl_to_use ** 2)
    tw_net_to = max(0.06, tw_to_eff - 0.18 * (cd_to_use / cl_to_use))
    tofl_m = 0.148 * ws_to / max(sigma_fld * cl_to_use * tw_net_to, 1e-4)

    v_tofl = (tofl_m - float(task.TOFL_max_m)) / max(float(task.TOFL_max_m), 100.0)
    v_vapp = (v_app_ms - float(task.V_app_max_ms)) / max(float(task.V_app_max_ms), 10.0)
    v_tail = (alpha_lof_deg - ALPHA_TAILSTRIKE_DEG) / ALPHA_TAILSTRIKE_DEG
    g3 = float(max(v_tofl, v_vapp, v_tail))

    # -----------------------------------------------------------------------
    # g4: Complete Tailless Longitudinal + Takeoff Rotation + Supersonic Directional Stab/Ctrl
    # -----------------------------------------------------------------------
    # 1. Low-speed approach elevon trim (lever-arm-coupled)
    l_e_low_bar = max(0.18, (x_elevon - x_cg_low) / mac_m)
    cm_de_low = -0.0085 * (l_e_low_bar / 0.72)
    cm_low_untrimmed = cm_ac_low - sm_low * cl_app
    delta_e_low_deg = -cm_low_untrimmed / cm_de_low

    # 2. Takeoff rotation control authority at V_R = 96 m/s about main gear pivot (x_gear = x_cg_to + 0.08 MAC)
    x_cg_to = x_cg_low
    x_gear = x_cg_to + 0.08 * mac_m
    v_r = 96.0
    q_r = 0.5 * rho_fld * v_r * v_r
    cl_gnd = max(0.02, cl_lowspeed_with_vortex(1.0))
    # Nose-down gravity moment about main gear + aero moment about gear + pitch-up inertia (~0.008)
    cm_wt_gear = -(mtow * G0 * (x_gear - x_cg_to)) / max(q_r * s_ref * mac_m, 1e3)
    cm_aero_gear = cm_ac_low - ((x_ac_low - x_gear) / mac_m) * cl_gnd
    cm_rot_req = cm_wt_gear + cm_aero_gear - 0.012  # 0.012 accounts for required pitch acceleration I_yy*theta_ddot
    l_e_gnd_bar = max(0.15, (x_elevon - x_gear) / mac_m)
    cm_de_gnd = -0.0085 * (l_e_gnd_bar / 0.72)
    delta_e_rot_deg = -cm_rot_req / cm_de_gnd
    delta_e_max_deg = max(abs(delta_e_cr_deg), abs(delta_e_low_deg))

    # 3. Supersonic directional static stability Cn_beta(M_cr) & vertical tail volume V_v
    cn_beta_deg, v_vtail, dir_det = compute_supersonic_directional_stability(d20, pf, task.M_cr, x_cg_cr)

    # Strict bands (Issue #37 Section 3):
    #   SM_cr in [0.03, 0.09], SM_low in [0.00, 0.06] (ZERO negative SM!),
    #   |delta_e_cr/low| <= 15 deg, |delta_e_rot| <= 18 deg,
    #   Cn_beta(M_cr) >= 0.0010 /deg, V_v >= 0.042
    v_sm_cr = max(0.03 - sm_cr, sm_cr - 0.09) / 0.06
    v_sm_low = max(0.00 - sm_low, sm_low - 0.06) / 0.06
    v_de = (delta_e_max_deg - DELTA_E_MAX_DEG) / DELTA_E_MAX_DEG
    v_de_rot = (abs(delta_e_rot_deg) - DELTA_E_ROT_MAX_DEG) / DELTA_E_ROT_MAX_DEG
    v_cnb = (CN_BETA_MIN_PER_DEG - cn_beta_deg) / CN_BETA_MIN_PER_DEG
    v_vv = (V_VTAIL_MIN - v_vtail) / V_VTAIL_MIN
    g4 = float(max(v_sm_cr, v_sm_low, v_de, v_de_rot, v_cnb, v_vv))

    # -----------------------------------------------------------------------
    # g5: Whitham Equivalent Area + Carlson Simplified Sonic Boom (NASA TP-1122)
    # -----------------------------------------------------------------------
    boom = compute_whitham_carlson_sonic_boom(
        d20, pf, eval_record.get("mach_plane_av"),
        mach_cr=task.M_cr, h_cr_m=H_cr, q_cr_pa=q_cr_eff, w_mid_N=(0.77 * mtow * G0),
        return_curves=False,
    )
    dp_max_pa = float(boom["dp_max_pa"])
    pldb = float(boom["pldb"])
    g5 = float((dp_max_pa - float(task.boom_max_pa)) / max(float(task.boom_max_pa), 10.0))

    g_vec = [round(g1, 6), round(g2, 6), round(g3, 6), round(g4, 6), round(g5, 6)]
    max_viol = max(0.0, max(g_vec))
    dom_idx = int(np.argmax(g_vec))
    is_feas = bool(max(g_vec) <= 0.0 and converged)

    n_pax_eq = max(1.0, float(task.m_pay_kg) / 100.0)
    seat_km_g = (m_fuel_burn * 1000.0) / max(n_pax_eq * float(task.R_cr_km), 1.0)

    return ConcordeV2MissionResult(
        task_id=task.task_id,
        status="OK",
        is_feasible=is_feas,
        fuel_burn_kg=round(float(m_fuel_burn), 2),
        fuel_total_kg=round(float(m_fuel_total), 2),
        fuel_reserve_kg=round(float(m_fuel_res), 2),
        MTOW_kg=round(float(mtow), 2),
        MLW_kg=round(float(mlw_kg), 2),
        OEW_kg=round(float(oew), 2),
        LD_cr=round(float(ld_cr), 4),
        CL_cr=round(float(cl_cr), 5),
        CD_cr=round(float(cd_cr), 5),
        dCD_trim_cr=round(float(dcd_trim_cr), 6),
        alpha_cr_deg=round(float(alpha_cr), 3),
        H_cr_m=round(float(H_cr), 1),
        q_cr_kpa=round(float(q_cr_kpa), 3),
        V_cr_ms=round(float(V_cr), 2),
        TSFC_cr_kg_Ns=float(tsfc_cr),
        throttle_cr=round(float(throttle_cr), 4),
        transonic_excess_margin=round(float(transonic_excess), 4),
        TOFL_m=round(float(tofl_m), 1),
        V_app_ms=round(float(v_app_ms), 2),
        alpha_lof_deg=round(float(alpha_lof_deg), 2),
        x_cg_zfw_m=round(float(x_cg_zfw), 3),
        SM_cr=round(float(sm_cr), 4),
        SM_low=round(float(sm_low), 4),
        cg_shift_req_mac=round(float(cg_shift_req_mac), 4),
        delta_e_cr_deg=round(float(delta_e_cr_deg), 2),
        delta_e_low_deg=round(float(delta_e_low_deg), 2),
        delta_e_rot_deg=round(float(delta_e_rot_deg), 2),
        delta_e_max_deg=round(float(delta_e_max_deg), 2),
        Cn_beta_cr_per_deg=round(float(cn_beta_deg), 6),
        V_vtail=round(float(v_vtail), 4),
        boom_dp_max_pa=dp_max_pa,
        boom_pldb=pldb,
        seat_km_fuel_g=round(float(seat_km_g), 2),
        g=g_vec,
        max_violation=round(float(max_viol), 6),
        dominant_constraint=CONSTRAINT_NAMES_V2[dom_idx],
        closure_converged=converged,
        details=dict(
            oew_parts=oew_parts,
            usable_fuel_kg=round(usable_fuel_kg, 1),
            v_tank=round(v_tank, 5), v_cab_vol=round(v_cab_vol, 5),
            v_tr_pinch=round(v_tr_pinch, 5), v_cr_thr=round(v_cr_thr, 5),
            v_tofl=round(v_tofl, 5), v_vapp=round(v_vapp, 5), v_tail=round(v_tail, 5),
            v_sm_cr=round(v_sm_cr, 5), v_sm_low=round(v_sm_low, 5),
            v_de=round(v_de, 5), v_de_rot=round(v_de_rot, 5),
            v_cnb=round(v_cnb, 5), v_vv=round(v_vv, 5),
            x_ac_low_m=round(x_ac_low, 3), x_ac_cr_m=round(x_ac_cr, 3),
            x_cg_low_m=round(x_cg_low, 3), x_cg_cr_m=round(x_cg_cr, 3),
            x_elevon_m=round(x_elevon, 3),
            cd_nac_cr=round(cd_nac_cr, 5),
            LD_alt_085=round(ld_alt, 3),
            dir_stab=dir_det,
            boom_summary={k: v for k, v in boom.items() if not isinstance(v, list)},
            shift_name=shift.name,
        ),
    )
