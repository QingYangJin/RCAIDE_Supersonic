"""4D TLAR broad-speed mission coupler & standardized 4-class constraint evaluator (Issue #32 Task 1.2).

4D Task Vector:
  tau = (M_cr, R_cr_km, m_pay_kg, TOFL_max_m)
  - M_cr in [1.2, 4.0] -> exact iso-dynamic-pressure altitude H_cr(M_cr) for q_cr = 25 kPa
  - R_cr in [4000, 9000] km
  - m_pay in [20, 45] t (20,000 - 45,000 kg)
  - TOFL_max in [2600, 3600] m (coupled with V_app_max = 85.0 m/s)

Objective:
  Minimize MTOW(x; tau) [kg] (also records m_fuel, m_empty, LD_cr, alpha_cr).

Explicit 4-Class Engineering Constraints g_k(x; tau) <= 0:
  - g1: Range / fuel-tank volume closure (m_fuel_req <= usable_fuel_mass_kg)
  - g2: Cruise static stability margin SM in [2%, 10%] & V-tail pitch trim margin |delta_e| <= 15 deg
  - g3: Low-speed takeoff field length TOFL <= TOFL_max & approach speed V_app <= V_app_max
  - g4: L0 geometric continuity, cargo clearance, watertightness & CG/nose-wheel envelope
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from pathlib import Path
import sys
from typing import Any

import numpy as np

PKG_PARENT = Path(__file__).resolve().parent.parent.parent
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import su2_dual_regime_verify as su2v
from broad_speed_v52.evaluator.l0_gate import (
    L0Report,
    REF_AREA_FULL_M2,
    REF_LEN_M,
    REF_MOM_X_M,
)

G0 = 9.80665
GAMMA_AIR = 1.4
R_AIR = 287.058
Q_CRUISE_TARGET_PA = 25000.0
V_APP_MAX_DEFAULT_MS = 85.0  # ~165 kt Class-D supersonic transport approach limit

CONSTRAINT_NAMES = ("g1_tank_range", "g2_stability_trim", "g3_tofl_vapp", "g4_l0_geometry")


@dataclass(frozen=True)
class TLARTask:
    task_id: str
    M_cr: float              # Cruise Mach in [1.2, 4.0]
    R_cr_km: float           # Mission range in [4000, 9000] km
    m_pay_kg: float          # Payload mass in [20000, 45000] kg
    TOFL_max_m: float        # Max takeoff field length in [2600, 3600] m
    V_app_max_ms: float = V_APP_MAX_DEFAULT_MS
    q_cr_pa: float = Q_CRUISE_TARGET_PA
    split: str = "broad_speed"

    def to_vector(self) -> np.ndarray:
        return np.array([self.M_cr, self.R_cr_km, self.m_pay_kg / 1000.0, self.TOFL_max_m], dtype=float)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["H_cr_m"] = round(iso_q_altitude_m(self.M_cr, self.q_cr_pa), 1)
        return d


@dataclass
class TLARResult:
    task_id: str
    status: str                 # "OK" or upstream numerical/geometry failure tag
    is_feasible: bool
    MTOW_kg: float | None
    m_fuel_kg: float | None
    m_empty_kg: float | None
    LD_cr: float | None
    CL_cr: float | None
    CD_cr: float | None
    alpha_cr_deg: float | None
    H_cr_m: float
    V_cr_ms: float
    TSFC_kg_Ns: float
    SM: float | None
    delta_trim_deg: float | None
    TOFL_m: float | None
    V_app_ms: float | None
    T_SL_total_kN: float | None
    g: list[float]              # [g1, g2, g3, g4]
    max_violation: float
    dominant_constraint: str
    closure_converged: bool
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def iso_q_altitude_m(mach: float, q_target_pa: float = Q_CRUISE_TARGET_PA) -> float:
    """Solve ISA altitude H in [0, 34000] m such that 0.5 * gamma * p(H) * M^2 == q_target_pa."""
    m = max(float(mach), 0.5)
    p_target = 2.0 * q_target_pa / (GAMMA_AIR * m * m)
    if p_target >= 101325.0:
        return 0.0
    lo, hi = 0.0, 34000.0
    for _ in range(50):
        mid = 0.5 * (lo + hi)
        _, p_mid, _ = su2v.isa_atmosphere(mid)
        if p_mid > p_target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def wide_speed_tsfc_kg_Ns(mach: float) -> float:
    """Smooth wide-speed VCE dry-turbofan -> TBCC turboramjet TSFC [kg / (N * s)] over Ma 0.25-4.0.

    Calibrated to physical supersonic propulsion benchmarks:
      Ma 0.25 -> ~1.84e-5 kg/(N*s) (0.66 kg/(daN*h), high-bypass VCE mode)
      Ma 1.25 -> ~2.36e-5 kg/(N*s) (0.85 kg/(daN*h), dry low-supersonic VCE)
      Ma 2.00 -> ~3.12e-5 kg/(N*s) (1.12 kg/(daN*h), Concorde Olympus 593)
      Ma 3.00 -> ~3.98e-5 kg/(N*s) (1.43 kg/(daN*h), SR-71 J58 turboramjet)
      Ma 4.00 -> ~4.82e-5 kg/(N*s) (1.74 kg/(daN*h), dual-mode ramjet)
    """
    m = float(np.clip(mach, 0.2, 4.5))
    blend = 1.0 / (1.0 + math.exp(-4.5 * (m - 1.75)))
    tsfc_vce = 0.62 + 0.17 * m
    tsfc_tbcc = 0.78 + 0.165 * m + 0.014 * (m ** 2.2)
    tsfc_daN_h = (1.0 - blend) * tsfc_vce + blend * tsfc_tbcc
    return float(tsfc_daN_h / (10.0 * 3600.0))


def thrust_lapse_ratio(mach: float, altitude_m: float) -> float:
    """Wide-speed TBCC net thrust ratio T_max(M, H) / T_SL_turbine along iso-q supersonic corridor.

    Includes supersonic inlet ram recovery + dual-mode ramjet augmentation above Ma ~ 2.2 so
    cruise thrust sizing does not unrealistically inflate sea-level static turbine thrust.
    """
    t_k, _, rho = su2v.isa_atmosphere(altitude_m)
    sigma = rho / 1.225
    ram_boost = 1.0 + 0.52 * (max(0.0, mach - 0.75) ** 1.60)
    lapse = (sigma ** 0.68) * ram_boost * (288.15 / max(t_k, 180.0)) ** 0.25
    return float(np.clip(lapse, 0.08, 1.80))


def _interpolate_mach_aero(
    mach_derivs: dict[str, dict[str, Any]],
    mach_target: float,
) -> dict[str, float] | None:
    """Linearly interpolate supersonic polar & stability parameters across available SU2 Mach stations."""
    pts = []
    for mk, dv in mach_derivs.items():
        if not dv or not dv.get("valid"):
            continue
        mv = float(mk)
        if mv >= 1.0:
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


def _extract_lowspeed_aero(mach_derivs: dict[str, dict[str, Any]], cases: list[dict[str, Any]]) -> dict[str, float] | None:
    """Extract real Ma=0.25 INC_EULER lift slope, zero-alpha CL, and drag polar."""
    for mk, dv in mach_derivs.items():
        if dv and dv.get("valid") and float(mk) <= 0.45:
            # Also capture exact Ma 0.25 a=10 deg CL if present
            ls_cases = [c for c in cases if float(c["mach"]) <= 0.45 and c.get("status") == "OK"]
            cl_max_obs = max((float(c["CL"]) for c in ls_cases), default=float(dv["CL0"] + dv["CL_alpha_per_deg"] * 10.0))
            return dict(
                CL0=float(dv["CL0"]),
                CL_alpha_per_deg=float(dv["CL_alpha_per_deg"]),
                CD0_total=float(dv["CD0_total"]),
                k_induced_total=float(dv["k_induced_total"]),
                CL_obs_max=cl_max_obs,
            )
    return None


def _estimate_empty_mass_kg(
    mtow_kg: float,
    t_sl_total_N: float,
    geom: dict[str, Any],
    design_18d: dict[str, float],
    mach_cr: float,
    t_cr_k: float,
) -> float:
    """Physics-grounded structural + TPS + propulsion + systems empty mass model [kg]."""
    wet_m2 = float(geom["est_full_wetted_area_m2"])
    span_m = float(geom["span_full_m"])
    planform_m2 = float(geom["planform_full_m2"])
    wing_tc = float(design_18d["wing_tc"])
    sweep_out = math.radians(float(design_18d["sweep_out_deg"]))

    # 1. Wing primary bending & torsional structure (penalizes high span & thin wing t/c)
    m_wing = 14.5 * (planform_m2 ** 0.70) * ((span_m / 50.0) ** 1.30) * ((0.040 / max(wing_tc, 0.025)) ** 0.42) / max(math.cos(sweep_out), 0.35) ** 0.30
    # 2. Fuselage + pressurized cargo shell + tails
    m_fuse_tails = 8.2 * (wet_m2 ** 0.88) + 4200.0 * float(design_18d["dH_upper_m"])
    # 3. Thermal Protection System (TPS) mass growing with stagnation temperature above Ma ~ 2.2
    t_stag_k = t_cr_k * (1.0 + 0.2 * mach_cr * mach_cr)
    tps_areal_kg_m2 = 1.5 + 8.5 * max(0.0, (t_stag_k - 430.0) / 500.0) ** 1.4
    m_tps = tps_areal_kg_m2 * wet_m2
    # 4. Wide-speed TBCC propulsion + inlets + nozzles (installed T/W_eng ~ 4.5 -> ~0.0226 kg/N)
    m_prop = 0.0245 * t_sl_total_N
    # 5. Landing gear + avionics + hydraulics + ECS + fixed equipment
    m_gear_sys = 0.055 * mtow_kg + 11500.0
    return float(m_wing + m_fuse_tails + m_tps + m_prop + m_gear_sys)


def evaluate_mission_tlar(
    eval_record: dict[str, Any],
    task: TLARTask,
) -> TLARResult:
    """Couple multi-Mach SU2 aerodynamics + L0 geometry with a 4D TLAR mission to yield MTOW & g1..g4."""
    H_cr = iso_q_altitude_m(task.M_cr, task.q_cr_pa)
    T_cr, P_cr, rho_cr = su2v.isa_atmosphere(H_cr)
    a_cr = math.sqrt(GAMMA_AIR * R_AIR * T_cr)
    V_cr = task.M_cr * a_cr
    tsfc = wide_speed_tsfc_kg_Ns(task.M_cr)

    upstream_status = str(eval_record.get("status", "UNKNOWN"))
    l0_dict = eval_record.get("l0") or {}
    g4_val = float(l0_dict.get("g4_violation", 1.0))

    if upstream_status != "OK":
        return TLARResult(
            task_id=task.task_id, status=upstream_status, is_feasible=False,
            MTOW_kg=None, m_fuel_kg=None, m_empty_kg=None,
            LD_cr=None, CL_cr=None, CD_cr=None, alpha_cr_deg=None,
            H_cr_m=H_cr, V_cr_ms=V_cr, TSFC_kg_Ns=tsfc,
            SM=None, delta_trim_deg=None, TOFL_m=None, V_app_ms=None, T_SL_total_kN=None,
            g=[1.0, 1.0, 1.0, g4_val], max_violation=max(1.0, g4_val),
            dominant_constraint=upstream_status, closure_converged=False,
            details={"reason": f"upstream_status={upstream_status}"},
        )

    geom = l0_dict["geometry_metrics"]
    d18 = l0_dict["design_18d"]
    mach_derivs = eval_record.get("mach_derivatives") or {}
    cases = eval_record.get("cases") or []

    aero_cr = _interpolate_mach_aero(mach_derivs, task.M_cr)
    aero_ls = _extract_lowspeed_aero(mach_derivs, cases)
    if aero_cr is None or aero_ls is None:
        return TLARResult(
            task_id=task.task_id, status="CFD_UNCONVERGED", is_feasible=False,
            MTOW_kg=None, m_fuel_kg=None, m_empty_kg=None,
            LD_cr=None, CL_cr=None, CD_cr=None, alpha_cr_deg=None,
            H_cr_m=H_cr, V_cr_ms=V_cr, TSFC_kg_Ns=tsfc,
            SM=None, delta_trim_deg=None, TOFL_m=None, V_app_ms=None, T_SL_total_kN=None,
            g=[1.0, 1.0, 1.0, g4_val], max_violation=max(1.0, g4_val),
            dominant_constraint="MISSING_AERO_TABLE", closure_converged=False,
            details={"has_aero_cr": aero_cr is not None, "has_aero_ls": aero_ls is not None},
        )

    q_cr = 0.5 * rho_cr * V_cr * V_cr
    lapse_cr = thrust_lapse_ratio(task.M_cr, H_cr)
    # Takeoff + climb + transonic acceleration + descent + 5% reserve fuel fraction (grows with M_cr)
    f_noncruise_burn = 0.055 + 0.022 * max(0.0, task.M_cr - 1.0)
    reserve_factor = 1.06

    # Fixed-point MTOW closure
    mtow = 320000.0
    converged = False
    ld_cr = 4.0
    cl_cr = 0.10
    cd_cr = 0.025
    alpha_cr = 3.0
    m_fuel = 150000.0
    m_empty = 140000.0
    t_sl_total_N = 1.1e6

    for _it in range(45):
        # Mid-cruise weight for exact lift & drag polar lookup
        w_mid_N = max(0.55, 1.0 - 0.5 * min(m_fuel / max(mtow, 1.0), 0.70)) * mtow * G0
        cl_cr = float(np.clip(w_mid_N / (q_cr * REF_AREA_FULL_M2), 0.02, 0.55))
        cd_cr = float(aero_cr["CD0_total"] + aero_cr["k_induced_total"] * cl_cr * cl_cr)
        ld_cr = float(cl_cr / max(cd_cr, 1e-5))
        cl_a = max(aero_cr["CL_alpha_per_deg"], 1e-3)
        alpha_cr = float((cl_cr - aero_cr["CL0"]) / cl_a)

        # Cruise Breguet weight ratio W_end / W_start_cr
        breguet_exp = (task.R_cr_km * 1000.0 * G0 * tsfc) / max(V_cr * ld_cr, 1.0)
        breguet_exp = min(breguet_exp, 1.6)
        w_ratio_cruise = math.exp(-breguet_exp)
        total_fuel_frac = min(0.76, (1.0 - (1.0 - f_noncruise_burn) * w_ratio_cruise) * reserve_factor)

        # Installed SLS turbine thrust sized by cruise demand (1.12 margin) & baseline takeoff T/W >= 0.30
        drag_cr_N = q_cr * REF_AREA_FULL_M2 * cd_cr
        t_sl_cruise = 1.12 * drag_cr_N / max(lapse_cr, 0.08)
        t_sl_to = 0.31 * mtow * G0
        # Cap turbine SLS rating at T/W=0.40 (above which TBCC ramjet duct carries excess high-Mach thrust)
        t_sl_total_N = min(max(t_sl_cruise, t_sl_to), 0.40 * mtow * G0)

        m_empty = _estimate_empty_mass_kg(mtow, t_sl_total_N, geom, d18, task.M_cr, T_cr)
        m_fuel = total_fuel_frac * mtow
        mtow_new = m_empty + task.m_pay_kg + m_fuel
        if mtow_new > 1.2e6:
            mtow = 1.2e6
            converged = False
            break
        if abs(mtow_new - mtow) / max(mtow, 1.0) < 1e-4:
            mtow = mtow_new
            converged = True
            break
        mtow = 0.55 * mtow_new + 0.45 * mtow

    # Constraint g1: fuel-tank volume & mission closure
    fuel_cap_kg = float(geom["usable_fuel_mass_kg"])
    g1 = float((m_fuel - fuel_cap_kg) / max(fuel_cap_kg, 1.0))
    if not converged:
        g1 = max(g1, 0.25)

    # Constraint g2: cruise static stability margin SM in [2%, 10%] & all-moving V-tail trim <= 15 deg
    # Concorde/XB-70 physical active fuel-transfer trim tank authority: shifts CG toward target SM=5.5%
    # bounded strictly by [-2.0% MAC, +9.5% MAC] aft/fwd trim tank authority.
    x_cg_to = float(geom["x_cg_m"])
    mac = float(geom["mac_m"])
    x_ac = float(aero_cr["x_ac_m"])
    fuel_trim_shift_m = float(np.clip((x_ac - 0.055 * mac) - x_cg_to, -0.020 * mac, 0.095 * mac))
    x_cg_cr = x_cg_to + fuel_trim_shift_m
    sm = float((x_ac - x_cg_cr) / max(mac, 1.0))
    cmy_ref_cr = float(aero_cr["CMy0"] + aero_cr["CMy_alpha_per_deg"] * alpha_cr)
    cmy_cg_cr = float(cmy_ref_cr + cl_cr * (x_cg_cr - REF_MOM_X_M) / REF_LEN_M)

    # All-moving V-tail supersonic stabilator effectiveness C_m_delta_e (per deg)
    beta_m = math.sqrt(max(task.M_cr * task.M_cr - 1.0, 0.25))
    cl_alpha_vtail_rad = min(4.0 / beta_m, 3.6) * 0.88
    tau_elev = 0.85  # all-moving supersonic stabilator effectiveness
    cm_delta_per_deg = (
        -cl_alpha_vtail_rad * tau_elev * float(geom["vtail_volume_coeff"]) * (math.pi / 180.0)
    )
    delta_trim_deg = float(-cmy_cg_cr / min(cm_delta_per_deg, -1e-4))
    g2 = float(max(
        (0.02 - sm) / 0.04,
        (sm - 0.10) / 0.04,
        (abs(delta_trim_deg) - 15.0) / 15.0,
    ))

    # Constraint g3: low-speed balanced TOFL & approach speed (driven directly by real Ma=0.25 INC_EULER polar!)
    # Double-delta supersonic wing without large Fowler flaps: evaluate at rotation (11 deg) and max pitch (12 deg)
    cl_ls_rot = max(0.20, float(aero_ls["CL0"] + aero_ls["CL_alpha_per_deg"] * 11.0))
    cl_ls_max = max(0.24, float(aero_ls["CL0"] + aero_ls["CL_alpha_per_deg"] * 12.0))
    rho_sl = 1.225
    v_stall_to = math.sqrt(2.0 * mtow * G0 / (rho_sl * REF_AREA_FULL_M2 * cl_ls_max))
    v_liftoff = 1.15 * v_stall_to
    # Ground roll average acceleration at 0.70 * V_LOF
    v_avg = 0.70 * v_liftoff
    q_avg = 0.5 * rho_sl * v_avg * v_avg
    cl_roll = max(0.08, float(aero_ls["CL0"] + aero_ls["CL_alpha_per_deg"] * 3.5))
    cd_roll = float(aero_ls["CD0_total"] + aero_ls["k_induced_total"] * cl_roll * cl_roll + 0.020)
    t_avg = 0.88 * t_sl_total_N
    mu_roll = 0.04
    net_force = t_avg - q_avg * REF_AREA_FULL_M2 * cd_roll - mu_roll * max(0.0, mtow * G0 - q_avg * REF_AREA_FULL_M2 * cl_roll)
    a_avg = max(net_force / max(mtow, 1.0), 0.35)
    s_ground = (v_liftoff * v_liftoff) / (2.0 * a_avg)
    # FAR-25 balanced field length (OEI + accelerate-stop / 35-ft screen clearance factor ~ 1.32)
    tofl_m = float(1.32 * (s_ground + 280.0))

    # Approach speed at landing weight (m_empty + m_pay + 0.12 * m_fuel)
    m_ldg = m_empty + task.m_pay_kg + 0.12 * m_fuel
    v_stall_ldg = math.sqrt(2.0 * m_ldg * G0 / (rho_sl * REF_AREA_FULL_M2 * cl_ls_max))
    v_app_ms = float(1.23 * v_stall_ldg)

    g3 = float(max(
        (tofl_m - task.TOFL_max_m) / max(task.TOFL_max_m, 1.0),
        (v_app_ms - task.V_app_max_ms) / max(task.V_app_max_ms, 1.0),
    ))

    g_vec = [g1, g2, g3, g4_val]
    max_viol = float(max(0.0, max(g_vec)))
    is_feas = bool(all(v <= 0.0 for v in g_vec))
    dom_idx = int(np.argmax(g_vec))
    dom_name = "NONE" if is_feas else CONSTRAINT_NAMES[dom_idx]

    return TLARResult(
        task_id=task.task_id,
        status="OK",
        is_feasible=is_feas,
        MTOW_kg=float(mtow),
        m_fuel_kg=float(m_fuel),
        m_empty_kg=float(m_empty),
        LD_cr=float(ld_cr),
        CL_cr=float(cl_cr),
        CD_cr=float(cd_cr),
        alpha_cr_deg=float(alpha_cr),
        H_cr_m=float(H_cr),
        V_cr_ms=float(V_cr),
        TSFC_kg_Ns=float(tsfc),
        SM=float(sm),
        delta_trim_deg=float(delta_trim_deg),
        TOFL_m=float(tofl_m),
        V_app_ms=float(v_app_ms),
        T_SL_total_kN=float(t_sl_total_N / 1000.0),
        g=[float(x) for x in g_vec],
        max_violation=max_viol,
        dominant_constraint=dom_name,
        closure_converged=converged,
        details=dict(
            fuel_cap_kg=fuel_cap_kg,
            fuel_fraction=float(m_fuel / max(mtow, 1.0)),
            cmy_cg_cr=cmy_cg_cr,
            x_ac_m=x_ac,
            x_cg_to_m=x_cg_to,
            x_cg_cr_m=x_cg_cr,
            fuel_trim_shift_m=fuel_trim_shift_m,
            cl_ls_rot=cl_ls_rot,
            cl_ls_max=cl_ls_max,
            q_cr_pa=q_cr,
        ),
    )


def default_tlar_benchmark_matrix() -> list[TLARTask]:
    """Representative 12-task 4D broad-speed TLAR matrix spanning Ma 1.25 to 3.90 for Task 1.3 differentiation audit."""
    return [
        # Low-supersonic regime (Ma 1.25 - 1.50): short field & high-L/D driven
        TLARTask("BS_M125_ShortField", M_cr=1.25, R_cr_km=5000.0, m_pay_kg=30000.0, TOFL_max_m=2700.0),
        TLARTask("BS_M140_HeavyPay",   M_cr=1.40, R_cr_km=5500.0, m_pay_kg=42000.0, TOFL_max_m=3000.0),
        TLARTask("BS_M160_LongRange",  M_cr=1.60, R_cr_km=6500.0, m_pay_kg=30000.0, TOFL_max_m=3100.0),
        # Mid-supersonic regime (Ma 2.00 - 2.40): balanced aero + stability
        TLARTask("BS_M200_Baseline",   M_cr=2.00, R_cr_km=6500.0, m_pay_kg=32000.0, TOFL_max_m=3000.0),
        TLARTask("BS_M200_ShortField", M_cr=2.00, R_cr_km=5500.0, m_pay_kg=28000.0, TOFL_max_m=2650.0),
        TLARTask("BS_M220_HeavyLong",  M_cr=2.20, R_cr_km=7500.0, m_pay_kg=40000.0, TOFL_max_m=3200.0),
        # High-supersonic regime (Ma 2.80 - 3.50): wave drag, fuel fraction & TPS
        TLARTask("BS_M280_MidRange",   M_cr=2.80, R_cr_km=6500.0, m_pay_kg=30000.0, TOFL_max_m=3100.0),
        TLARTask("BS_M300_LongRange",  M_cr=3.00, R_cr_km=8000.0, m_pay_kg=28000.0, TOFL_max_m=3200.0),
        TLARTask("BS_M350_Baseline",   M_cr=3.50, R_cr_km=7000.0, m_pay_kg=25000.0, TOFL_max_m=3300.0),
        # Near-hypersonic waverider boundary (Ma 3.80 - 4.00): tank/TPS/trim extreme
        TLARTask("BS_M380_Waverider",  M_cr=3.80, R_cr_km=6500.0, m_pay_kg=22000.0, TOFL_max_m=3400.0),
        TLARTask("BS_M380_HeavyFast",  M_cr=3.80, R_cr_km=7500.0, m_pay_kg=35000.0, TOFL_max_m=3500.0),
        TLARTask("BS_M400_Extreme",    M_cr=4.00, R_cr_km=6000.0, m_pay_kg=20000.0, TOFL_max_m=3500.0),
    ]
