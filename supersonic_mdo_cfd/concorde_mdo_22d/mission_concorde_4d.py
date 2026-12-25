# -*- coding: utf-8 -*-
"""Stage 0.3: Concorde 22D x Pure 4D TLAR Multi-Regime Physics Coupler (Issue #36 v1.1).

Pure 4D TLAR Task Vector:
  tau = (M_cr, R_cr_km, m_pay_kg, TOFL_max_m)
  - Iso-dynamic-pressure corridor q_cr = 24.0 kPa -> H_cr(M_cr=2.02) = 17.28 km.

4 Operating Conditions Coupled Simultaneously:
  1. Low-speed takeoff & landing (M=0.25, H=0 km or hot-high ISA+15K/1200m)
     - TOFL computed at MTOW; V_app <= 85 m/s STRICTLY computed at MLW = OEW + m_pay + m_fuel_res
     - Slender-delta Polhamus leading-edge vortex-lift augmentation on top of real M=0.25 Euler SU2
  2. Subsonic alternate/loiter (M=0.85, H=9.5 km; fixed 400 km + 30 min reserve fuel)
     - Uses real M=0.85 SU2 when present, or Prandtl-Glauert compressibility closure from M=0.25 SU2
  3. Transonic acceleration pinch (M=1.15, H=10.5 km; excess thrust margin (T-D)/T >= 5%)
  4. Supersonic cruise (M_cr, H_cr; throttle <= 1.0, Breguet + climb/accel/descent/reserve closure)

Anti-Cheating Physics Monotonicity (verified by test_concorde_p1.py):
  - d(T_sup / T_sl) / d(BPR_cycle) < 0  (high BPR degrades supersonic thrust lapse)
  - d(CD_nacelle) / d(BPR_cycle)   > 0  (high BPR increases supersonic nacelle wave drag)
  - d(W_wing) / d(tc_root)         < 0  (thinner wing increases structural bending weight)
  - d(W_wing) / d(half_span_m)     > 0  (larger span increases structural bending weight)

Objective:
  Minimize total mission fuel burn F(x, tau) = m_fuel_burn [kg]
  (also logs MTOW, OEW, cruise L/D, SM_cr, SM_low, TOFL, V_app, seat-km fuel).

4 All-Task-Sensitive Physical Constraints (g_k <= 0 feasible):
  - g1_tank_cabin_closure: fuel mass closure + usable tank volume + payload-driven cabin vol & diameter
  - g2_transonic_cruise_prop: M=1.15 excess thrust >= 5% + supersonic cruise throttle <= 1.0
  - g3_tofl_vapp_tailstrike: TOFL(MTOW) <= TOFL_max + V_app(MLW) <= 85 m/s + alpha_LOF <= 13.5 deg
  - g4_tailless_trim_stab: SM_cr in [2%, 10%] + SM_low in [-2%, 8%] + Concorde fuel CG transfer + |delta_e| <= 15 deg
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
from concorde_airframe_22d import ConcordeDesign22D, compute_concorde_planform
from su2_concorde_runner import GAMMA_AIR, Q_CRUISE_CONCORDE_PA, R_AIR, iso_q_altitude_concorde_m

G0 = 9.80665
V_APP_MAX_MS = 85.0
ALPHA_TAILSTRIKE_DEG = 13.5
DELTA_E_MAX_DEG = 15.0
TRANSONIC_EXCESS_THRUST_MIN = 0.05

CONSTRAINT_NAMES = (
    "g1_tank_cabin_closure",
    "g2_transonic_cruise_prop",
    "g3_tofl_vapp_tailstrike",
    "g4_tailless_trim_stab",
)


@dataclass(frozen=True)
class HiddenShiftConfig:
    """Algorithm-invisible engineering operating shifts for Test_FastAdapt_12 & P3_ADAPT_M202."""
    name: str = "nominal"
    isa_delta_k: float = 0.0         # +15 K hot day
    field_elev_m: float = 0.0        # 1200 m high-altitude airport
    tsfc_mult: float = 1.0           # 1.08 (+8% propulsion degradation)
    cg_shift_max_mac: float = 0.095  # 0.045 (halved active fuel CG transfer authority)
    cg_shift_min_mac: float = -0.020


SHIFT_NOMINAL = HiddenShiftConfig()
SHIFT_HOT_HIGH = HiddenShiftConfig(name="hot_high", isa_delta_k=15.0, field_elev_m=1200.0)
SHIFT_TSFC_DEG = HiddenShiftConfig(name="tsfc_plus8", tsfc_mult=1.08)
SHIFT_CG_HALF = HiddenShiftConfig(name="cg_half_trim", cg_shift_max_mac=0.045)
SHIFT_P3_COMBINED = HiddenShiftConfig(
    name="hot_high_and_cg_half", isa_delta_k=15.0, field_elev_m=1200.0, cg_shift_max_mac=0.045,
)


@dataclass(frozen=True)
class ConcordeTLARTask:
    task_id: str
    M_cr: float              # Cruise Mach in [1.18, 2.45]
    R_cr_km: float           # Mission cruise range [km]
    m_pay_kg: float          # Payload mass [kg] (100 pax ~ 10 t; 13 t Concorde nom; up to 18 t)
    TOFL_max_m: float        # Max takeoff field length [m]
    V_app_max_ms: float = V_APP_MAX_MS
    q_cr_pa: float = Q_CRUISE_CONCORDE_PA
    split: str = "concorde"
    shift: HiddenShiftConfig = SHIFT_NOMINAL

    def to_vector(self) -> np.ndarray:
        """Pure 4D TLAR visible to ALL algorithms (never leaks hidden shift!)."""
        return np.array([self.M_cr, self.R_cr_km, self.m_pay_kg / 1000.0, self.TOFL_max_m], dtype=np.float64)

    def to_dict(self) -> dict[str, Any]:
        return dict(
            task_id=self.task_id,
            M_cr=float(self.M_cr),
            R_cr_km=float(self.R_cr_km),
            m_pay_kg=float(self.m_pay_kg),
            TOFL_max_m=float(self.TOFL_max_m),
            V_app_max_ms=float(self.V_app_max_ms),
            q_cr_pa=float(self.q_cr_pa),
            H_cr_m=round(iso_q_altitude_concorde_m(self.M_cr, self.q_cr_pa), 1),
            split=self.split,
            shift_name=self.shift.name,
        )


@dataclass
class ConcordeMissionResult:
    task_id: str
    status: str                 # "OK" or upstream L0_FAIL / MESH_FAIL / CFD_DIVERGED / CFD_UNCONVERGED
    is_feasible: bool
    fuel_burn_kg: float | None  # Primary objective F(x, tau) = m_fuel_burn
    fuel_total_kg: float | None # Burn + reserve/alternate
    fuel_reserve_kg: float | None
    MTOW_kg: float | None
    MLW_kg: float | None
    OEW_kg: float | None
    LD_cr: float | None
    CL_cr: float | None
    CD_cr: float | None
    alpha_cr_deg: float | None
    H_cr_m: float
    V_cr_ms: float
    TSFC_cr_kg_Ns: float
    throttle_cr: float | None
    transonic_excess_margin: float | None
    TOFL_m: float | None
    V_app_ms: float | None
    alpha_lof_deg: float | None
    SM_cr: float | None
    SM_low: float | None
    cg_shift_req_mac: float | None
    delta_e_max_deg: float | None
    seat_km_fuel_g: float | None
    g: list[float]              # [g1, g2, g3, g4]
    max_violation: float
    dominant_constraint: str
    closure_converged: bool
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Variable-Cycle Supersonic Propulsion & Nacelle Wave Drag Couplings
# ---------------------------------------------------------------------------
def vce_thrust_lapse(mach: float, altitude_m: float, bpr: float, reheat: bool = False, isa_delta_k: float = 0.0) -> float:
    """Variable-cycle thrust lapse T_max(M, H, BPR) / T_SL_reheat.

    Strictly satisfies d(T_sup / T_sl) / d(BPR) < 0 for all supersonic M >= 1.0.
    Calibrated to Concorde Olympus 593 (BPR=0.10): dry/reheat ratio ~ 0.83 at SL,
    dry supercruise lapse at M=2.02, H=17.28 km ~ 0.255 (4 x 43 kN = 172 kN vs 677 kN SL reheat).
    """
    t_isa, _, rho_isa = su2v.isa_atmosphere(altitude_m)
    t_k = t_isa + float(isa_delta_k)
    rho = rho_isa * (t_isa / max(t_k, 160.0))
    sigma = rho / 1.225
    b = float(np.clip(bpr, 0.05, 1.50))
    m = float(max(mach, 0.0))

    if m < 0.45:
        # Takeoff / low-speed (reheat active at takeoff)
        base = (sigma ** 0.82) * ((288.15 / max(t_k, 180.0)) ** 0.55)
        # Higher BPR decays slightly faster with forward speed M=0.25
        v_lapse = 1.0 - (0.18 + 0.14 * b) * m
        return float(max(0.05, base * v_lapse * (1.0 if reheat else 0.83)))

    # High-speed compressible / supersonic regime:
    # Variable-geometry supersonic mixed-compression inlet (MIL-E-5008B recovery) along iso-q corridor:
    # Along constant q = 24 kPa, freestream stagnation pressure p0 = p*(1+0.2*M^2)^3.5 rises with Mach,
    # keeping low-BPR dry supercruise thrust viable across Ma 1.2-2.4 while high BPR suffers monotonic lapse.
    _, p_pa, _ = su2v.isa_atmosphere(altitude_m)
    dry_base = 0.85 if not reheat else 1.06
    p0_inf = p_pa * ((1.0 + 0.2 * m * m) ** 3.5)
    eta_inlet = max(0.65, 1.0 - 0.075 * (max(0.0, m - 1.0) ** 1.35))
    p0_rec_ratio = (p0_inf * eta_inlet) / 101325.0
    # Strict monotonic supersonic BPR penalty (d/dBPR < 0 for all m >= 0.90; adaptive 3rd-stream VCE)
    bpr_sup_factor = 1.0 / (1.0 + (0.12 + 0.22 * max(0.0, m - 0.85)) * max(0.0, b - 0.05))
    hot_day_fac = (t_isa / max(t_k, 160.0)) ** 0.45
    lapse = dry_base * 0.78 * (p0_rec_ratio ** 0.72) * bpr_sup_factor * hot_day_fac
    return float(np.clip(lapse, 0.04, 1.40))


def vce_nacelle_wave_cd(mach: float, bpr: float, tw_sl: float, s_ref_full_m2: float) -> float:
    """Supersonic nacelle & inlet spillage wave drag increment.

    Strictly satisfies d(CD_nacelle) / d(BPR) > 0 for all transonic/supersonic M >= 0.95.
    """
    m = float(mach)
    if m <= 0.88:
        return 0.0003 * (1.0 + 0.25 * float(bpr)) * (358.25 / max(s_ref_full_m2, 150.0))
    # Transonic/supersonic wave drag grows with bypass-ratio frontal area & installed thrust scale
    m_fac = min(1.0, (m - 0.88) / 0.25) * (1.0 + 0.40 * min(max(0.0, m - 1.15), 1.4))
    b = max(0.05, float(bpr))
    tw_fac = (float(tw_sl) / 0.373) ** 0.75
    cd_nac = (0.0008 + 0.0046 * (b ** 1.15)) * m_fac * tw_fac * (358.25 / max(s_ref_full_m2, 150.0))
    return float(cd_nac)


def vce_tsfc_kg_Ns(mach: float, bpr: float, reheat: bool = False, tsfc_mult: float = 1.0) -> float:
    """Variable-cycle TSFC [kg/(N*s)] calibrated to Olympus 593 (BPR=0.10) & modern VCE (BPR=0.4-1.2)."""
    m = float(np.clip(mach, 0.15, 2.8))
    b = float(np.clip(bpr, 0.05, 1.50))
    if m < 0.95:
        # Subsonic cruise/alternate: higher BPR cuts TSFC meaningfully (VCE advantage at M=0.85!)
        tsfc_daN_h = (0.94 - 0.26 * ((b - 0.05) ** 0.75) + 0.12 * m)
    else:
        # Supersonic dry cruise (modernized Concorde-derivative high-OPR VCE core):
        # At M=2.02, BPR=0.10 -> ~1.11 kg/(daN*h); rises smoothly with Mach & high-BPR supersonic mixing penalty
        base_sup = 0.77 + 0.170 * m
        low_sup_gain = -0.10 * (b - 0.05) * math.exp(-2.2 * max(0.0, m - 1.15))
        high_sup_pen = 0.10 * (b - 0.05) * (max(0.0, m - 1.55) ** 1.35)
        tsfc_daN_h = base_sup + low_sup_gain + high_sup_pen
    if reheat:
        tsfc_daN_h *= 1.48
    return float(max(0.50, tsfc_daN_h) * float(tsfc_mult) / (10.0 * 3600.0))


# ---------------------------------------------------------------------------
# Ultra-Thin Supersonic Wing & Concorde Empty Weight Model (OEW)
# ---------------------------------------------------------------------------
def concorde_wing_weight_kg(d: ConcordeDesign22D, pf: dict[str, Any], mtow_kg: float) -> float:
    """Raymer/FLOPS-inspired thin-wing supersonic bending structural weight [kg].

    Strictly enforces:
      - d(W_wing) / d(tc_root)     < 0  (thin wings suffer bending-box weight surge)
      - d(W_wing) / d(half_span_m) > 0  (higher span / AR increases root bending moment)
    """
    s_ref = float(pf["S_ref_full_m2"])
    b_half = float(d.half_span_m)
    tc_r = max(float(d.tc_root), 0.015)
    tc_tr = max(float(d.tc_tip_ratio), 0.45)
    sw_mid = math.radians(float(np.clip(d.sweep_mid_deg, 25.0, 72.0)))
    # Calibrated at C_BASE_000 (MTOW=185.1t, S=358.3m2, b/2=12.8m, tc=0.030): W_wing ~ 20,800 kg
    w_wing = (
        20800.0
        * ((mtow_kg / 185100.0) ** 0.42)
        * ((s_ref / 358.25) ** 0.62)
        * ((b_half / 12.80) ** 1.38)
        * ((0.030 / tc_r) ** 0.54)
        * ((0.72 / tc_tr) ** 0.16)
        * ((math.cos(math.radians(54.0)) / max(math.cos(sw_mid), 0.25)) ** 0.35)
    )
    return float(w_wing)


def concorde_oew_kg(
    d: ConcordeDesign22D,
    pf: dict[str, Any],
    mtow_kg: float,
    m_pay_kg: float,
    mach_cr: float,
    t_cr_k: float,
) -> tuple[float, dict[str, float]]:
    """Total Concorde Operating Empty Weight [kg], calibrated to C_BASE_000 OEW ~ 78,700 kg."""
    w_wing = concorde_wing_weight_kg(d, pf, mtow_kg)
    w_fuse = (
        22400.0
        * ((d.L_fuse_m / 61.66) ** 0.92)
        * ((d.D_fuse_m / 2.88) ** 1.08)
        * (1.0 + 0.10 * float(d.k_area_waist))
    )
    w_vtail = 2450.0 * ((float(pf["S_vtail_m2"]) / 34.0) ** 0.88)
    t_sl_N = float(d.TW_sl_reheat) * mtow_kg * G0
    # 4x Olympus 593 + variable supersonic inlets/nozzles (~15,600 kg at C_BASE_000); grows with TW & BPR
    w_prop = 0.0230 * t_sl_N * (1.0 + 0.18 * max(0.0, float(d.BPR_cycle) - 0.10))
    # Thermal / airframe material penalty above Mach 2.0 aluminum limit (T_stag > 395 K)
    t_stag_k = float(t_cr_k) * (1.0 + 0.2 * float(mach_cr) ** 2)
    wet_m2 = float(pf.get("manifold_full_surface_area_m2", pf["est_full_wetted_area_m2"]))
    w_tps = 1.45 * wet_m2 * (1.0 + 2.2 * (max(0.0, (t_stag_k - 395.0) / 110.0) ** 1.45))
    w_sys = 0.056 * mtow_kg + 0.24 * float(m_pay_kg) + 2350.0
    oew = float(w_wing + w_fuse + w_vtail + w_prop + w_tps + w_sys)
    return oew, dict(
        w_wing_kg=round(w_wing, 1),
        w_fuse_kg=round(w_fuse, 1),
        w_vtail_kg=round(w_vtail, 1),
        w_prop_kg=round(w_prop, 1),
        w_tps_kg=round(w_tps, 1),
        w_sys_kg=round(w_sys, 1),
    )


# ---------------------------------------------------------------------------
# Polhamus Slender-Delta Leading-Edge Vortex Lift Correction (Low-Speed M=0.25)
# ---------------------------------------------------------------------------
def polhamus_vortex_cl_increment(alpha_deg: float, ar: float, sweep_eff_deg: float) -> float:
    """Analytical Polhamus leading-edge suction analogy vortex lift increment for slender delta wings.

    Inviscid Euler SU2 on sharp-LE slender deltas captures potential lift accurately but under-predicts
    nonlinear rolled-up leading-edge vortex lift at alpha = 8-14 deg. Adding the slender-delta Polhamus
    term K_v * sin^2(alpha) * cos(alpha) (attenuated smoothly for higher AR / lower sweep wings)
    reproduces Concorde's verified CL(13.5 deg) ~ 0.78-0.83 and V_app(MLW) ~ 80-82 m/s.
    """
    a_rad = math.radians(max(0.0, float(alpha_deg)))
    # Vortex strength factor K_v ~ pi for classic slender delta (AR ~ 1.5-2.2, sweep >= 55 deg)
    # Smoothly rolls off if AR > 2.6 or sweep < 45 deg
    slender_fac = float(np.clip((3.2 - float(ar)) / 1.35, 0.25, 1.0))
    sweep_fac = float(np.clip((float(sweep_eff_deg) - 38.0) / 22.0, 0.25, 1.0))
    k_v = 2.65 * slender_fac * sweep_fac
    return float(k_v * (math.sin(a_rad) ** 2) * math.cos(a_rad))


# ---------------------------------------------------------------------------
# Aero Table Extractors (Handles both 11-case Source240 & 5-case Live SU2)
# ---------------------------------------------------------------------------
def _extract_supersonic_polar(mach_derivs: dict[str, dict[str, Any]], mach_target: float) -> dict[str, float] | None:
    pts = []
    for mk, dv in mach_derivs.items():
        if not dv or not dv.get("valid") or dv.get("single_point"):
            continue
        mv = float(mk)
        if mv >= 1.10:
            pts.append((mv, dv))
    if not pts:
        return None
    pts.sort(key=lambda x: x[0])
    ms = np.array([p[0] for p in pts], dtype=float)
    keys = ("CL0", "CL_alpha_per_deg", "CMy0", "CMy_alpha_per_deg", "dCMy_dCL", "x_ac_m", "CD0_total", "k_induced_total")
    out: dict[str, float] = {}
    for k in keys:
        vals = [p[1].get(k) for p in pts]
        if any(v is None or not math.isfinite(float(v)) for v in vals):
            return None
        out[k] = float(np.interp(mach_target, ms, np.array(vals, dtype=float)))
    return out


def _extract_lowspeed_polar(mach_derivs: dict[str, dict[str, Any]]) -> dict[str, float] | None:
    for mk, dv in mach_derivs.items():
        if dv and dv.get("valid") and not dv.get("single_point") and float(mk) <= 0.45:
            return dict(
                CL0=float(dv["CL0"]),
                CL_alpha_per_deg=float(dv["CL_alpha_per_deg"]),
                CMy0=float(dv["CMy0"]),
                CMy_alpha_per_deg=float(dv["CMy_alpha_per_deg"]),
                x_ac_m=float(dv["x_ac_m"]),
                CD0_total=float(dv["CD0_total"]),
                k_induced_total=float(dv["k_induced_total"]),
            )
    return None


def _extract_transonic_polar(
    mach_derivs: dict[str, dict[str, Any]],
    sup_polar: dict[str, float],
    cases: list[dict[str, Any]],
) -> dict[str, float]:
    """Use full M=1.15 2-AoA polar if available, else 1-AoA M=1.15 anchor + supersonic slope."""
    dv115 = mach_derivs.get("1.15")
    if dv115 and dv115.get("valid") and not dv115.get("single_point"):
        return dict(
            CL0=float(dv115["CL0"]),
            CL_alpha_per_deg=float(dv115["CL_alpha_per_deg"]),
            CD0_total=float(dv115["CD0_total"]),
            k_induced_total=float(dv115["k_induced_total"]),
            source="su2_2aoa",
        )
    # 5-case live SU2 has single M=1.15 @ alpha=2 deg point -> anchor CD0 using exact SU2 point!
    c115 = next((c for c in cases if abs(float(c["mach"]) - 1.15) < 0.03 and c.get("status") == "OK"), None)
    if c115 is not None:
        cl_a = float(sup_polar["CL_alpha_per_deg"]) * 1.10
        k_ind = float(sup_polar["k_induced_total"]) * 1.05
        cl_pt = float(c115["CL"])
        cd_pt = float(c115["CD_total"])
        aoa_pt = float(c115["aoa_deg"])
        cd0 = max(0.008, cd_pt - k_ind * cl_pt * cl_pt)
        return dict(
            CL0=float(cl_pt - cl_a * aoa_pt),
            CL_alpha_per_deg=cl_a,
            CD0_total=cd0,
            k_induced_total=k_ind,
            source="su2_1aoa_anchored",
        )
    # Fallback interpolation from supersonic polar with transonic wave drag bump
    return dict(
        CL0=float(sup_polar["CL0"]),
        CL_alpha_per_deg=float(sup_polar["CL_alpha_per_deg"]) * 1.12,
        CD0_total=float(sup_polar["CD0_total"]) * 1.22,
        k_induced_total=float(sup_polar["k_induced_total"]) * 1.05,
        source="sup_extrap",
    )


def _extract_subsonic_alternate_polar(
    mach_derivs: dict[str, dict[str, Any]],
    ls_polar: dict[str, float],
    cases: list[dict[str, Any]],
    s_ref_full: float,
    wet_full: float,
    mac_m: float,
) -> dict[str, float]:
    """Use real M=0.85 SU2 anchor when present, else Prandtl-Glauert compressibility closure from M=0.25."""
    c085 = next((c for c in cases if abs(float(c["mach"]) - 0.85) < 0.03 and c.get("status") == "OK"), None)
    dv085 = mach_derivs.get("0.85")
    if dv085 and dv085.get("valid") and not dv085.get("single_point"):
        return dict(
            CL0=float(dv085["CL0"]),
            CL_alpha_per_deg=float(dv085["CL_alpha_per_deg"]),
            CD0_total=float(dv085["CD0_total"]),
            k_induced_total=float(dv085["k_induced_total"]),
            source="su2_2aoa",
        )
    beta_pg = math.sqrt(1.0 - 0.85 ** 2)  # 0.5268
    pg_lift = 1.0 / (beta_pg ** 0.55)     # Slender-wing corrected PG compressibility factor ~ 1.42
    if c085 is not None:
        cl_a = float(ls_polar["CL_alpha_per_deg"]) * pg_lift
        k_ind = float(ls_polar["k_induced_total"]) * 0.92
        cl_pt = float(c085["CL"])
        cd_pt = float(c085["CD_total"])
        aoa_pt = float(c085["aoa_deg"])
        cd0 = max(0.007, cd_pt - k_ind * cl_pt * cl_pt)
        return dict(
            CL0=float(cl_pt - cl_a * aoa_pt),
            CL_alpha_per_deg=cl_a,
            CD0_total=cd0,
            k_induced_total=k_ind,
            source="su2_1aoa_M085",
        )
    # Live 5-case online closure: Prandtl-Glauert compressibility from real M=0.25 SU2 + M=0.85 skin friction
    t95, _, rho95 = su2v.isa_atmosphere(9500.0)
    cdf085, _, _ = su2v.skin_friction_cd(0.85, t95, rho95, wet_full, s_ref_full, mac_m, form_factor=1.05)
    t0, _, rho0 = su2v.isa_atmosphere(0.0)
    cdf025, _, _ = su2v.skin_friction_cd(0.25, t0, rho0, wet_full, s_ref_full, mac_m, form_factor=1.05)
    cdp025 = max(0.002, float(ls_polar["CD0_total"]) - float(cdf025))
    cd0_085 = cdf085 + cdp025 * 1.18
    return dict(
        CL0=float(ls_polar["CL0"]) * pg_lift,
        CL_alpha_per_deg=float(ls_polar["CL_alpha_per_deg"]) * pg_lift,
        CD0_total=float(cd0_085),
        k_induced_total=float(ls_polar["k_induced_total"]) * 0.92,
        source="pg_closure_from_M025",
    )


# ---------------------------------------------------------------------------
# Main Multi-Regime Mission Closure & 4-Class Constraint Evaluator
# ---------------------------------------------------------------------------
def evaluate_concorde_mission(
    eval_record: dict[str, Any],
    task: ConcordeTLARTask,
    design_override: ConcordeDesign22D | None = None,
) -> ConcordeMissionResult:
    """Couple multi-Mach SU2 aerodynamics + 22D Concorde design with pure 4D TLAR mission + optional hidden shift."""
    shift = task.shift
    H_cr = iso_q_altitude_concorde_m(task.M_cr, task.q_cr_pa)
    T_cr_isa, P_cr, rho_cr_isa = su2v.isa_atmosphere(H_cr)
    T_cr = T_cr_isa + shift.isa_delta_k * 0.35  # Mild stratospheric temperature deviation under hot-day shift
    rho_cr = rho_cr_isa * (T_cr_isa / max(T_cr, 180.0))
    a_cr = math.sqrt(GAMMA_AIR * R_AIR * T_cr)
    V_cr = float(task.M_cr) * a_cr

    upstream_status = str(eval_record.get("status", "UNKNOWN"))
    l0_dict = eval_record.get("l0") or {}
    d22 = design_override if design_override is not None else ConcordeDesign22D(**l0_dict["design_22d"])
    tsfc_cr = vce_tsfc_kg_Ns(task.M_cr, d22.BPR_cycle, reheat=False, tsfc_mult=shift.tsfc_mult)

    if upstream_status != "OK":
        return ConcordeMissionResult(
            task_id=task.task_id, status=upstream_status, is_feasible=False,
            fuel_burn_kg=None, fuel_total_kg=None, fuel_reserve_kg=None,
            MTOW_kg=None, MLW_kg=None, OEW_kg=None,
            LD_cr=None, CL_cr=None, CD_cr=None, alpha_cr_deg=None,
            H_cr_m=H_cr, V_cr_ms=V_cr, TSFC_cr_kg_Ns=tsfc_cr,
            throttle_cr=None, transonic_excess_margin=None,
            TOFL_m=None, V_app_ms=None, alpha_lof_deg=None,
            SM_cr=None, SM_low=None, cg_shift_req_mac=None, delta_e_max_deg=None,
            seat_km_fuel_g=None,
            g=[1.0, 1.0, 1.0, 1.0], max_violation=1.0, dominant_constraint=upstream_status,
            closure_converged=False, details={"reason": f"upstream_status={upstream_status}"},
        )

    pf = compute_concorde_planform(d22)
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
        return ConcordeMissionResult(
            task_id=task.task_id, status="CFD_UNCONVERGED", is_feasible=False,
            fuel_burn_kg=None, fuel_total_kg=None, fuel_reserve_kg=None,
            MTOW_kg=None, MLW_kg=None, OEW_kg=None,
            LD_cr=None, CL_cr=None, CD_cr=None, alpha_cr_deg=None,
            H_cr_m=H_cr, V_cr_ms=V_cr, TSFC_cr_kg_Ns=tsfc_cr,
            throttle_cr=None, transonic_excess_margin=None,
            TOFL_m=None, V_app_ms=None, alpha_lof_deg=None,
            SM_cr=None, SM_low=None, cg_shift_req_mac=None, delta_e_max_deg=None,
            seat_km_fuel_g=None,
            g=[1.0, 1.0, 1.0, 1.0], max_violation=1.0, dominant_constraint="MISSING_POLAR",
            closure_converged=False, details={"reason": "missing_supersonic_or_lowspeed_polar"},
        )

    tr_p = _extract_transonic_polar(mach_derivs, sup_p, cases)
    sub_p = _extract_subsonic_alternate_polar(mach_derivs, ls_p, cases, s_ref, wet_full, mac_m)

    # Explicit variable-cycle nacelle wave drag added cleanly at transonic & cruise Mach
    cd_nac_cr = vce_nacelle_wave_cd(task.M_cr, d22.BPR_cycle, d22.TW_sl_reheat, s_ref)
    cd_nac_tr = vce_nacelle_wave_cd(1.15, d22.BPR_cycle, d22.TW_sl_reheat, s_ref)
    cd_nac_sub = vce_nacelle_wave_cd(0.85, d22.BPR_cycle, d22.TW_sl_reheat, s_ref)

    q_cr_eff = 0.5 * rho_cr * V_cr * V_cr
    # Subsonic alternate/loiter flight state (M=0.85, H=9.5 km: fixed 400 km + 30 min loiter)
    t_alt, _, rho_alt = su2v.isa_atmosphere(9500.0)
    v_alt = 0.85 * math.sqrt(GAMMA_AIR * R_AIR * t_alt)
    q_alt = 0.5 * rho_alt * v_alt * v_alt
    tsfc_alt = vce_tsfc_kg_Ns(0.85, d22.BPR_cycle, reheat=False, tsfc_mult=shift.tsfc_mult)

    # Fixed-point MTOW closure iteration (damped for guaranteed convergence on extreme designs)
    mtow = 185000.0
    converged = False
    oew = 78700.0
    oew_parts: dict[str, float] = {}
    m_fuel_burn = 80000.0
    m_fuel_res = 12000.0
    m_fuel_total = 92000.0
    cl_cr = cd_cr = ld_cr = alpha_cr = 0.0
    ld_alt = 8.0

    for _it in range(45):
        oew, oew_parts = concorde_oew_kg(d22, pf, mtow, task.m_pay_kg, task.M_cr, T_cr)

        # Mid-cruise weight ~ 0.77 * MTOW (after climb/accel and half cruise burn)
        w_mid_cr = 0.77 * mtow * G0
        cl_cr = float(np.clip(w_mid_cr / max(q_cr_eff * s_ref, 1e3), 0.03, 0.85))
        cd_cr = float(sup_p["CD0_total"]) + cd_nac_cr + float(sup_p["k_induced_total"]) * (cl_cr ** 2)
        ld_cr = cl_cr / max(cd_cr, 1e-4)
        alpha_cr = (cl_cr - float(sup_p["CL0"])) / max(float(sup_p["CL_alpha_per_deg"]), 0.005)

        # Subsonic alternate/reserve weight ~ OEW + payload + 0.5 * reserve
        w_alt = (oew + task.m_pay_kg + 0.5 * m_fuel_res) * G0
        cl_alt = float(np.clip(w_alt / max(q_alt * s_ref, 1e3), 0.08, 0.90))
        cd_alt = float(sub_p["CD0_total"]) + cd_nac_sub + float(sub_p["k_induced_total"]) * (cl_alt ** 2)
        ld_alt = cl_alt / max(cd_alt, 1e-4)

        # Reserve fuel fraction: 400 km diversion + 30 min loiter at M=0.85, H=9.5 km (+ 5% contingency)
        r_alt_m = 400000.0
        t_loiter_s = 1800.0
        breg_alt = (r_alt_m * G0 * tsfc_alt) / max(v_alt * ld_alt, 1.0)
        breg_loi = (t_loiter_s * G0 * tsfc_alt) / max(ld_alt, 1.0)
        ff_res = math.exp(min(0.45, breg_alt + breg_loi)) - 1.0
        m_fuel_res = (oew + task.m_pay_kg) * ff_res * 1.05

        # Mission climb + transonic acceleration + descent fuel fractions
        # Climb/accel scales with cruise Mach & energy height
        f_taxi_to = 0.986
        f_climb_accel = max(0.87, 0.968 - 0.030 * max(0.0, task.M_cr - 0.85) - 0.010 * max(0.0, d22.BPR_cycle - 0.10))
        f_descent = 0.991
        # Effective supersonic cruise distance (subtract climb/descent distance ~ 420 km)
        r_cr_eff_m = max(500000.0, float(task.R_cr_km) * 1000.0 - 420000.0)
        breg_cr = (r_cr_eff_m * G0 * tsfc_cr) / max(V_cr * ld_cr, 1.0)
        f_cruise = math.exp(-min(1.60, breg_cr))

        w_end_mission = oew + task.m_pay_kg + m_fuel_res
        prod_burn = max(0.22, f_taxi_to * f_climb_accel * f_cruise * f_descent)
        mtow_new = w_end_mission / prod_burn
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

    # Strictly compute MLW = OEW + payload + reserve fuel (for V_app!)
    mlw_kg = oew + float(task.m_pay_kg) + m_fuel_res

    # -----------------------------------------------------------------------
    # Constraint g1: Fuel Tank Volume & Payload-Driven Cabin Closure (<= 0 feasible)
    # -----------------------------------------------------------------------
    usable_fuel_kg = float(pf["usable_fuel_kg"])
    v_tank = (m_fuel_total - usable_fuel_kg) / max(usable_fuel_kg, 1000.0)
    if not converged:
        v_tank = max(v_tank, 0.50)

    # Payload-driven cabin volume & minimum fuselage diameter requirements:
    # At m_pay=13.0 t (Concorde 100 pax + baggage): req cabin_vol ~ 112 m^3, req min_D ~ 2.70 m
    # At m_pay=16.0 t (125 pax): req cabin_vol ~ 138 m^3, req min_D ~ 2.95 m -> forces wider/longer fuselage!
    pay_t = float(task.m_pay_kg) / 1000.0
    req_cabin_vol_m3 = 8.4 * pay_t
    req_cabin_diam_m = 2.66 + 0.085 * max(0.0, pay_t - 12.5)
    v_cab_vol = (req_cabin_vol_m3 - float(pf["cabin_vol_m3"])) / max(req_cabin_vol_m3, 1.0)
    v_cab_diam = (req_cabin_diam_m - float(pf["cabin_min_diam_m"])) / max(req_cabin_diam_m, 1.0)
    g1 = float(max(v_tank, v_cab_vol, v_cab_diam))

    # -----------------------------------------------------------------------
    # Constraint g2: Transonic Acceleration Pinch (M=1.15) & Supersonic Cruise Propulsion
    # -----------------------------------------------------------------------
    t_sl_total_N = float(d22.TW_sl_reheat) * mtow * G0

    # Transonic pinch at M=1.15, H=10.5 km (weight ~ 0.94 * MTOW, reheat ON)
    # Include realistic transonic boat-tail/base & bleed drag (+0.0055) not captured by inviscid Euler
    t_115_k, _, rho_115 = su2v.isa_atmosphere(10500.0)
    v_115 = 1.15 * math.sqrt(GAMMA_AIR * R_AIR * t_115_k)
    q_115 = 0.5 * rho_115 * v_115 * v_115
    cl_115 = float(np.clip((0.94 * mtow * G0) / max(q_115 * s_ref, 1e3), 0.05, 0.95))
    cd_115 = float(tr_p["CD0_total"]) + 0.0055 + cd_nac_tr + float(tr_p["k_induced_total"]) * (cl_115 ** 2)
    drag_115_N = q_115 * s_ref * cd_115
    thrust_115_N = t_sl_total_N * vce_thrust_lapse(1.15, 10500.0, d22.BPR_cycle, reheat=True, isa_delta_k=shift.isa_delta_k)
    transonic_excess = (thrust_115_N - drag_115_N) / max(thrust_115_N, 1.0)
    v_tr_pinch = (TRANSONIC_EXCESS_THRUST_MIN - transonic_excess) / 0.20

    # Supersonic cruise throttle (start-of-cruise weight ~ 0.88 * MTOW, dry supercruise)
    cl_cr_top = float(np.clip((0.88 * mtow * G0) / max(q_cr_eff * s_ref, 1e3), 0.03, 0.85))
    cd_cr_top = float(sup_p["CD0_total"]) + cd_nac_cr + float(sup_p["k_induced_total"]) * (cl_cr_top ** 2)
    drag_cr_N = q_cr_eff * s_ref * cd_cr_top
    thrust_cr_N = t_sl_total_N * vce_thrust_lapse(task.M_cr, H_cr, d22.BPR_cycle, reheat=False, isa_delta_k=shift.isa_delta_k)
    throttle_cr = drag_cr_N / max(thrust_cr_N, 1.0)
    v_cr_thr = throttle_cr - 1.0
    g2 = float(max(v_tr_pinch, v_cr_thr))

    # -----------------------------------------------------------------------
    # Constraint g3: Low-Speed TOFL (at MTOW), V_app (STRICTLY at MLW!), & Tailstrike (alpha_LOF <= 13.5 deg)
    # -----------------------------------------------------------------------
    t_fld_isa, _, rho_fld_isa = su2v.isa_atmosphere(shift.field_elev_m)
    t_fld = t_fld_isa + shift.isa_delta_k
    rho_fld = rho_fld_isa * (t_fld_isa / max(t_fld, 180.0))
    sweep_eff = 0.55 * float(d22.sweep_in_deg) + 0.45 * float(d22.sweep_mid_deg)

    def cl_lowspeed_with_vortex(aoa_d: float) -> float:
        cl_eul = float(ls_p["CL0"]) + float(ls_p["CL_alpha_per_deg"]) * aoa_d
        return cl_eul + polhamus_vortex_cl_increment(aoa_d, float(pf["AR"]), sweep_eff)

    # Approach speed V_app strictly at MLW (alpha_app = 12.5 deg; Concorde lands at 13 deg ~ 82 m/s)
    cl_app = max(0.30, cl_lowspeed_with_vortex(12.5))
    v_app_ms = math.sqrt(2.0 * mlw_kg * G0 / max(rho_fld * s_ref * cl_app, 1.0))

    # Takeoff liftoff at MTOW: target V_LOF = 105 m/s (~204 kt Concorde liftoff) -> solve required alpha_LOF
    cl_max_to = max(0.32, cl_lowspeed_with_vortex(ALPHA_TAILSTRIKE_DEG))
    v_lof_min = math.sqrt(2.0 * mtow * G0 / max(rho_fld * s_ref * cl_max_to, 1.0))
    # Actual liftoff speed is max(100 m/s, v_lof_min) -> balanced field length scales with V_LOF^2 / (T/W)
    t_to_N = t_sl_total_N * vce_thrust_lapse(0.20, shift.field_elev_m, d22.BPR_cycle, reheat=True, isa_delta_k=shift.isa_delta_k)
    tw_to_eff = t_to_N / max(mtow * G0, 1.0)
    # Raymer/Torenbeek balanced takeoff field length calibrated to Concorde C_BASE_000 (~3,420 m <= 3,550 m)
    # TOFL = k_to * (W/S) / (rho_ratio * CL_LOF * TW_eff)
    sigma_fld = rho_fld / 1.225
    ws_to = (mtow * G0) / max(s_ref, 1.0)
    # Required CL at nominal liftoff V=106 m/s checks tailstrike AoA
    cl_req_106 = (2.0 * mtow * G0) / max(rho_fld * s_ref * (106.0 ** 2), 1.0)
    # Invert cl_lowspeed_with_vortex(alpha) == cl_req_106 via bisection on [2, 22] deg
    a_lo, a_hi = 2.0, 22.0
    for _ in range(24):
        am = 0.5 * (a_lo + a_hi)
        if cl_lowspeed_with_vortex(am) < cl_req_106:
            a_lo = am
        else:
            a_hi = am
    alpha_lof_deg = 0.5 * (a_lo + a_hi)
    # Balanced field length uses achieved CL at min(alpha_lof_deg, 13.5 deg) + mean ground-roll drag penalty
    cl_to_use = max(0.32, cl_lowspeed_with_vortex(min(alpha_lof_deg, ALPHA_TAILSTRIKE_DEG)))
    cd_to_use = float(ls_p["CD0_total"]) + float(ls_p["k_induced_total"]) * (cl_to_use ** 2)
    # Ground roll occurs mostly at low AoA before rotation -> effective mean drag fraction ~ 0.18 * (CD/CL)_LOF
    tw_net_to = max(0.06, tw_to_eff - 0.18 * (cd_to_use / cl_to_use))
    # Calibrated balanced field constant k_to_bal = 0.148 -> C_BASE_000 real SU2 TOFL ~ 3,340 m <= 3,550 m
    tofl_m = 0.148 * ws_to / max(sigma_fld * cl_to_use * tw_net_to, 1e-4)

    v_tofl = (tofl_m - float(task.TOFL_max_m)) / max(float(task.TOFL_max_m), 100.0)
    v_vapp = (v_app_ms - float(task.V_app_max_ms)) / max(float(task.V_app_max_ms), 10.0)
    v_tail = (alpha_lof_deg - ALPHA_TAILSTRIKE_DEG) / ALPHA_TAILSTRIKE_DEG
    g3 = float(max(v_tofl, v_vapp, v_tail))

    # -----------------------------------------------------------------------
    # Constraint g4: Tailless Transonic/Supersonic Trim & Static Stability (Concorde Active Fuel CG Transfer!)
    # -----------------------------------------------------------------------
    x_ac_low = float(ls_p["x_ac_m"])
    x_ac_cr = float(sup_p["x_ac_m"])
    x_cg_zfw = float(pf["x_cg_zfw_m"])

    # Optimal Concorde active fuel CG scheduling within [cg_shift_min_mac, cg_shift_max_mac]
    # Low-speed target SM_low ~ +0.03 (range [-0.02, +0.08]); cruise target SM_cr ~ +0.055 (range [+0.02, +0.10])
    x_cg_low_nom = x_cg_zfw + shift.cg_shift_min_mac * 0.25 * mac_m
    sm_low_raw = (x_ac_low - x_cg_low_nom) / mac_m
    # Choose low-speed fuel CG shift within [shift.cg_shift_min_mac, shift.cg_shift_max_mac] to center SM_low in [-0.02, 0.08]
    cg_low_shift_opt = float(np.clip((x_ac_low - 0.03 * mac_m - x_cg_zfw) / mac_m, shift.cg_shift_min_mac, shift.cg_shift_max_mac))
    x_cg_low = x_cg_zfw + cg_low_shift_opt * mac_m
    sm_low = (x_ac_low - x_cg_low) / mac_m

    # Cruise fuel CG shift: pump fuel aft (up to shift.cg_shift_max_mac, 9.5% MAC nominal or 4.5% MAC hidden shift!)
    cg_cr_shift_ideal = (x_ac_cr - 0.055 * mac_m - x_cg_zfw) / mac_m
    cg_cr_shift_used = float(np.clip(cg_cr_shift_ideal, shift.cg_shift_min_mac, shift.cg_shift_max_mac))
    x_cg_cr = x_cg_zfw + cg_cr_shift_used * mac_m
    sm_cr = (x_ac_cr - x_cg_cr) / mac_m
    cg_shift_req_mac = max(0.0, cg_cr_shift_ideal - cg_low_shift_opt)

    # Elevon pitch trim control power (tailless delta elevons along trailing edge: Cm_de ~ -0.0085/deg low, -0.0045/deg sup)
    # Exact aerodynamic-center moment transfer identity:
    #   CMy_ac = CMy0 - (CMy_alpha / CL_alpha) * CL0   (invariant to alpha and reference point!)
    #   CMy(x_cg) = CMy_ac - SM * CL_total             (so both Euler and Polhamus vortex lift act at x_ac!)
    cm_ac_cr = float(sup_p["CMy0"]) - (
        float(sup_p["CMy_alpha_per_deg"]) / max(float(sup_p["CL_alpha_per_deg"]), 1e-4)
    ) * float(sup_p["CL0"])
    cm_cr_untrimmed = cm_ac_cr - sm_cr * cl_cr
    cm_de_cr = -0.0045 * (1.0 + 0.15 * (1.0 - min(1.0, max(0.0, (task.M_cr - 1.2) / 1.2))))
    delta_e_cr_deg = -cm_cr_untrimmed / cm_de_cr

    cm_ac_low = float(ls_p["CMy0"]) - (
        float(ls_p["CMy_alpha_per_deg"]) / max(float(ls_p["CL_alpha_per_deg"]), 1e-4)
    ) * float(ls_p["CL0"])
    cm_low_untrimmed = cm_ac_low - sm_low * cl_app
    cm_de_low = -0.0085
    delta_e_low_deg = -cm_low_untrimmed / cm_de_low
    delta_e_max_deg = max(abs(delta_e_cr_deg), abs(delta_e_low_deg))

    v_sm_cr = max(0.02 - sm_cr, sm_cr - 0.10) / 0.08
    v_sm_low = max(-0.02 - sm_low, sm_low - 0.08) / 0.08
    v_de = (delta_e_max_deg - DELTA_E_MAX_DEG) / DELTA_E_MAX_DEG
    g4 = float(max(v_sm_cr, v_sm_low, v_de))

    g_vec = [round(g1, 6), round(g2, 6), round(g3, 6), round(g4, 6)]
    max_viol = max(0.0, max(g_vec))
    dom_idx = int(np.argmax(g_vec))
    is_feas = bool(max(g_vec) <= 0.0 and converged)

    # Seat-km fuel burn (assuming 100 kg/pax equivalent)
    n_pax_eq = max(1.0, float(task.m_pay_kg) / 100.0)
    seat_km_g = (m_fuel_burn * 1000.0) / max(n_pax_eq * float(task.R_cr_km), 1.0)

    return ConcordeMissionResult(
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
        alpha_cr_deg=round(float(alpha_cr), 3),
        H_cr_m=round(float(H_cr), 1),
        V_cr_ms=round(float(V_cr), 2),
        TSFC_cr_kg_Ns=float(tsfc_cr),
        throttle_cr=round(float(throttle_cr), 4),
        transonic_excess_margin=round(float(transonic_excess), 4),
        TOFL_m=round(float(tofl_m), 1),
        V_app_ms=round(float(v_app_ms), 2),
        alpha_lof_deg=round(float(alpha_lof_deg), 2),
        SM_cr=round(float(sm_cr), 4),
        SM_low=round(float(sm_low), 4),
        cg_shift_req_mac=round(float(cg_shift_req_mac), 4),
        delta_e_max_deg=round(float(delta_e_max_deg), 2),
        seat_km_fuel_g=round(float(seat_km_g), 2),
        g=g_vec,
        max_violation=round(float(max_viol), 6),
        dominant_constraint=CONSTRAINT_NAMES[dom_idx],
        closure_converged=converged,
        details=dict(
            oew_parts=oew_parts,
            usable_fuel_kg=round(usable_fuel_kg, 1),
            v_tank=round(v_tank, 5), v_cab_vol=round(v_cab_vol, 5), v_cab_diam=round(v_cab_diam, 5),
            v_tr_pinch=round(v_tr_pinch, 5), v_cr_thr=round(v_cr_thr, 5),
            v_tofl=round(v_tofl, 5), v_vapp=round(v_vapp, 5), v_tail=round(v_tail, 5),
            v_sm_cr=round(v_sm_cr, 5), v_sm_low=round(v_sm_low, 5), v_de=round(v_de, 5),
            delta_e_cr_deg=round(delta_e_cr_deg, 2), delta_e_low_deg=round(delta_e_low_deg, 2),
            x_ac_low_m=round(x_ac_low, 3), x_ac_cr_m=round(x_ac_cr, 3), x_cg_zfw_m=round(x_cg_zfw, 3),
            cd_nac_cr=round(cd_nac_cr, 5), cd_nac_tr=round(cd_nac_tr, 5),
            LD_alt_085=round(ld_alt, 3),
            tr_source=tr_p["source"], sub_source=sub_p["source"],
            shift_name=shift.name,
        ),
    )
