# -*- coding: utf-8 -*-
"""Stage 1.3 & 3.2: RCAIDE 1.5.0 Full 9-Segment Mission Verification for Concorde 22D Designs (Issue #36 v1.1).

Injects any ConcordeDesign22D + its real multi-Mach SU2 aerodynamic surrogate table into an RCAIDE 1.5.0
vehicle and executes a complete 9-segment mission profile via RCAIDE Sequential_Segments:
  1. Takeoff ground roll (Ground.Takeoff, with hot-high shift if present)
  2. Subsonic climb (field_elev -> 10.0 km, -> Ma 0.90)
  3. Transonic acceleration pinch (10.0 -> 11.2 km, Ma 0.90 -> min(1.20, M_cr), reheat ON)
  4. Supersonic climb to iso-q corridor (11.2 km -> H_cr, -> M_cr, dry supercruise)
  5. Supersonic iso-q cruise (Constant_Mach_Constant_Altitude, q_cr = 24.0 kPa)
  6. Supersonic/subsonic descent (H_cr -> 9.5 km, M_cr -> Ma 0.85)
  7. Subsonic alternate/reserve (9.5 km, Ma 0.85: 400 km diversion + 30 min loiter equivalent)
  8. Approach descent (9.5 km -> field_elev, Ma 0.85 -> V_app at MLW)
  9. Landing ground roll (Ground.Landing, V_app -> 1.0 m/s)

Outputs full trajectory (altitude, Mach, mass, thrust/drag, throttle, L/D, Concorde active fuel CG shift),
MTOW closure residual, and quantitative deviation vs fast mission_concorde_4d.py.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"

import argparse
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
import RCAIDE
from RCAIDE.Framework.Core import Data

HERE = Path(__file__).resolve().parent
PKG_PARENT = HERE.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from broad_speed_v52 import su2_dual_regime_verify as su2v
from concorde_airframe_22d import ConcordeDesign22D, compute_concorde_planform
from mission_concorde_4d import (
    ConcordeTLARTask,
    G0,
    SHIFT_NOMINAL,
    evaluate_concorde_mission,
    polhamus_vortex_cl_increment,
    vce_nacelle_wave_cd,
    vce_thrust_lapse,
    vce_tsfc_kg_Ns,
)
from su2_concorde_runner import now_iso


class ConcordeSU2Aerodynamics(RCAIDE.Framework.Analyses.Aerodynamics.Aerodynamics):
    """RCAIDE Aerodynamics analysis backed directly by Concorde multi-Mach SU2 table + VCE nacelle drag + Polhamus vortex lift."""

    def __defaults__(self):
        super().__defaults__()
        self.tag = "aerodynamics"
        self.process = RCAIDE.Framework.Analyses.Process()
        self.mach_points = np.array([0.25, 0.85, 1.15, 1.50, 1.95, 2.40], dtype=float)
        self.cl0_pts = np.zeros_like(self.mach_points)
        self.cl_a_pts = np.ones_like(self.mach_points) * 0.04
        self.cd0_pts = np.ones_like(self.mach_points) * 0.015
        self.k_pts = np.ones_like(self.mach_points) * 0.25
        self.cmy0_pts = np.zeros_like(self.mach_points)
        self.cmy_a_pts = np.zeros_like(self.mach_points)
        self.s_ref_full_m2 = 358.25
        self.mac_m = 17.39
        self.ar = 1.82
        self.sweep_eff_deg = 65.0
        self.bpr_cycle = 0.10
        self.tw_sl = 0.373
        self.x_ref_mom_m = 36.0
        self.x_cg_zfw_m = 33.5
        self.settings.maximum_lift_coefficient = 1.15

    def load_from_eval_record(self, eval_record: dict[str, Any], d22: ConcordeDesign22D, pf: dict[str, Any]) -> None:
        self.s_ref_full_m2 = float(pf["S_ref_full_m2"])
        self.mac_m = float(pf["mac_m"])
        self.ar = float(pf["AR"])
        self.sweep_eff_deg = 0.55 * float(d22.sweep_in_deg) + 0.45 * float(d22.sweep_mid_deg)
        self.bpr_cycle = float(d22.BPR_cycle)
        self.tw_sl = float(d22.TW_sl_reheat)
        self.x_ref_mom_m = float(pf["x_ref_mom_m"])
        self.x_cg_zfw_m = float(pf["x_cg_zfw_m"])

        derivs = eval_record.get("mach_derivatives") or {}
        cases = eval_record.get("cases") or []
        pts = []
        for mk, dv in derivs.items():
            if dv and dv.get("valid") and not dv.get("single_point"):
                pts.append((float(mk), dv))
        pts.sort(key=lambda x: x[0])
        if len(pts) < 2:
            raise ValueError("Need at least 2 multi-AoA Mach stations for ConcordeSU2Aerodynamics")

        # Include single-point M=0.85 or M=1.15 anchor if present
        ms_existing = [p[0] for p in pts]
        for mk_str in ("0.85", "1.15"):
            mv = float(mk_str)
            if any(abs(m - mv) < 0.03 for m in ms_existing):
                continue
            c_pt = next((c for c in cases if abs(float(c["mach"]) - mv) < 0.03 and c.get("status") == "OK"), None)
            if c_pt is not None:
                # Anchor CD0 cleanly using interpolated slope/induced factor
                ms_arr = np.array([p[0] for p in pts])
                cla = float(np.interp(mv, ms_arr, [float(p[1]["CL_alpha_per_deg"]) for p in pts]))
                kv = float(np.interp(mv, ms_arr, [float(p[1]["k_induced_total"]) for p in pts]))
                cma = float(np.interp(mv, ms_arr, [float(p[1]["CMy_alpha_per_deg"]) for p in pts]))
                cl_c = float(c_pt["CL"])
                cd_c = float(c_pt["CD_total"])
                cm_c = float(c_pt["CMy"])
                aoa_c = float(c_pt["aoa_deg"])
                pts.append((mv, dict(
                    CL0=cl_c - cla * aoa_c,
                    CL_alpha_per_deg=cla,
                    CD0_total=max(0.006, cd_c - kv * cl_c * cl_c),
                    k_induced_total=kv,
                    CMy0=cm_c - cma * aoa_c,
                    CMy_alpha_per_deg=cma,
                )))
        pts.sort(key=lambda x: x[0])

        self.mach_points = np.array([p[0] for p in pts], dtype=float)
        self.cl0_pts = np.array([float(p[1]["CL0"]) for p in pts], dtype=float)
        self.cl_a_pts = np.array([float(p[1]["CL_alpha_per_deg"]) for p in pts], dtype=float)
        self.cd0_pts = np.array([float(p[1]["CD0_total"]) for p in pts], dtype=float)
        self.k_pts = np.array([float(p[1]["k_induced_total"]) for p in pts], dtype=float)
        self.cmy0_pts = np.array([float(p[1]["CMy0"]) for p in pts], dtype=float)
        self.cmy_a_pts = np.array([float(p[1]["CMy_alpha_per_deg"]) for p in pts], dtype=float)

    def evaluate(self, state, vehicle):
        cond = state.state.conditions if hasattr(state, "state") else state.conditions
        mach = np.asarray(cond.freestream.mach_number[:, 0], dtype=float)
        alpha_deg = np.degrees(np.asarray(cond.aerodynamics.angles.alpha[:, 0], dtype=float))

        m_clip = np.clip(mach, self.mach_points[0], self.mach_points[-1])
        cl0 = np.interp(m_clip, self.mach_points, self.cl0_pts)
        cla = np.interp(m_clip, self.mach_points, self.cl_a_pts)
        cd0 = np.interp(m_clip, self.mach_points, self.cd0_pts)
        kv = np.interp(m_clip, self.mach_points, self.k_pts)
        cm0 = np.interp(m_clip, self.mach_points, self.cmy0_pts)
        cma = np.interp(m_clip, self.mach_points, self.cmy_a_pts)

        n = len(mach)
        cl = np.empty(n, dtype=float)
        cd = np.empty(n, dtype=float)
        cmy_cg = np.empty(n, dtype=float)
        for i in range(n):
            mi = float(mach[i])
            ai = float(alpha_deg[i])
            # Smooth subsonic Polhamus vortex lift blend (active M < 0.65, fades smoothly to 0 by M = 0.85)
            v_blend = float(np.clip((0.85 - mi) / 0.35, 0.0, 1.0))
            dcl_v = v_blend * polhamus_vortex_cl_increment(max(0.0, ai), self.ar, self.sweep_eff_deg)
            cl_i = float(np.clip(cl0[i] + cla[i] * ai + dcl_v, -1.15, 1.15))
            cd_nac = vce_nacelle_wave_cd(mi, self.bpr_cycle, self.tw_sl, self.s_ref_full_m2)
            cd_i = max(1e-4, float(cd0[i]) + cd_nac + float(kv[i]) * cl_i * cl_i)
            cmy_ref = float(cm0[i] + cma[i] * ai)
            cmy_cg[i] = cmy_ref + cl_i * (self.x_cg_zfw_m - self.x_ref_mom_m) / max(self.mac_m, 1.0)
            cl[i] = cl_i
            cd[i] = cd_i

        cond.aerodynamics.coefficients.lift.total = cl.reshape(n, 1)
        cond.aerodynamics.coefficients.drag.total = cd.reshape(n, 1)
        cond.static_stability.coefficients.Y = np.zeros((n, 1))
        cond.static_stability.coefficients.L = np.zeros((n, 1))
        cond.static_stability.coefficients.M = cmy_cg.reshape(n, 1)
        cond.static_stability.coefficients.N = np.zeros((n, 1))
        return Data(CL=cl, CD=cd, CMy=cmy_cg)

    def __call__(self, state, vehicle):
        return self.evaluate(state, vehicle)


class ConcordeVCEEnergy(RCAIDE.Framework.Analyses.Energy.Energy):
    """RCAIDE Energy analysis implementing Concorde variable-cycle thrust lapse & TSFC (with hidden shifts)."""

    def __defaults__(self):
        super().__defaults__()
        self.tag = "energy"
        self.t_sl_total_N = 6.77e5
        self.bpr_cycle = 0.10
        self.isa_delta_k = 0.0
        self.tsfc_mult = 1.0

    def evaluate(self, state, vehicle):
        cond = state.conditions
        mach = np.asarray(cond.freestream.mach_number[:, 0], dtype=float)
        alt = np.asarray(cond.freestream.altitude[:, 0], dtype=float)
        n = len(mach)

        eta = None
        if hasattr(cond.energy, "propulsors") and "vce_propulsor" in cond.energy.propulsors:
            p_cond = cond.energy.propulsors["vce_propulsor"]
            if hasattr(p_cond, "throttle") and p_cond.throttle is not None:
                eta = np.asarray(p_cond.throttle[:, 0], dtype=float)
        if eta is None and hasattr(state, "unknowns") and hasattr(state.unknowns, "throttle"):
            eta = np.asarray(state.unknowns.throttle[:, 0], dtype=float)
        if eta is None and hasattr(cond.energy, "throttle"):
            eta = np.asarray(cond.energy.throttle[:, 0], dtype=float)
        if eta is None:
            eta = np.ones(n, dtype=float)

        thrust = np.zeros(n, dtype=float)
        mdot = np.zeros(n, dtype=float)
        for i in range(n):
            mi = float(mach[i])
            ai = float(max(alt[i], 0.0))
            th_i = float(eta[i])
            # Reheat engages at takeoff (M < 0.35, alt < 1500m) and transonic acceleration (0.90 <= M <= 1.25)
            reheat = bool((mi < 0.35 and ai < 1500.0 and th_i > 0.75) or (0.90 <= mi <= 1.25 and th_i > 0.75))
            lapse = vce_thrust_lapse(mi, ai, self.bpr_cycle, reheat=reheat, isa_delta_k=self.isa_delta_k)
            t_avail = self.t_sl_total_N * lapse
            thrust[i] = th_i * t_avail
            tsfc = vce_tsfc_kg_Ns(max(mi, 0.20), self.bpr_cycle, reheat=reheat, tsfc_mult=self.tsfc_mult)
            mdot[i] = max(abs(th_i), 0.03) * t_avail * tsfc

        cond.energy.thrust_force_vector = np.zeros((n, 3), dtype=float)
        cond.energy.thrust_force_vector[:, 0] = thrust
        cond.energy.thrust_moment_vector = np.zeros((n, 3), dtype=float)
        cond.weights.vehicle.mass_rate = mdot.reshape(n, 1)
        return Data(thrust=thrust, mdot=mdot)


class ConcordePrescribedWeights(RCAIDE.Framework.Analyses.Weights.Weights):
    def __defaults__(self):
        super().__defaults__()
        self.tag = "weights"
        self.settings.run_center_of_gravity_analysis = False
        self.settings.run_moments_of_inertia_analysis = False

    def evaluate(self, vehicle):
        return Data(
            empty=float(vehicle.mass_properties.operating_empty),
            max_takeoff=float(vehicle.mass_properties.max_takeoff),
            payload=float(vehicle.mass_properties.payload),
            fuel=float(vehicle.mass_properties.max_fuel),
        )


def _build_rcaide_concorde_vehicle(
    d22: ConcordeDesign22D,
    pf: dict[str, Any],
    design_id: str,
    mtow_kg: float,
    oew_kg: float,
    m_pay_kg: float,
) -> RCAIDE.Vehicle:
    vehicle = RCAIDE.Vehicle()
    vehicle.tag = f"Concorde22D_{design_id}"
    vehicle.mass_properties.max_takeoff = float(mtow_kg)
    vehicle.mass_properties.takeoff = float(mtow_kg)
    vehicle.mass_properties.operating_empty = float(oew_kg)
    vehicle.mass_properties.max_fuel = float(pf["usable_fuel_kg"])
    vehicle.mass_properties.cargo = float(m_pay_kg)
    vehicle.mass_properties.payload = float(m_pay_kg)
    vehicle.mass_properties.max_payload = float(m_pay_kg)
    vehicle.mass_properties.max_zero_fuel = float(oew_kg + m_pay_kg)
    vehicle.mass_properties.center_of_gravity = [[float(pf["x_cg_zfw_m"]), 0.0, 0.0]]
    vehicle.flight_envelope.design_mach_number = 2.02
    vehicle.reference_area = float(pf["S_ref_full_m2"])

    wing = RCAIDE.Library.Components.Wings.Main_Wing()
    wing.tag = "main_wing"
    wing.areas.reference = float(pf["S_ref_full_m2"])
    wing.areas.wetted = float(pf.get("manifold_full_surface_area_m2", pf["est_full_wetted_area_m2"]))
    wing.spans.projected = float(pf["span_full_m"])
    wing.chords.mean_aerodynamic = float(pf["mac_m"])
    wing.chords.root = float(pf["c_root_m"])
    wing.chords.tip = float(pf["c_tip_m"])
    wing.taper = float(pf["c_tip_m"]) / max(float(pf["c_root_m"]), 1.0)
    wing.sweeps.leading_edge = math.radians(float(d22.sweep_in_deg))
    wing.sweeps.quarter_chord = math.radians(float(d22.sweep_mid_deg))
    wing.dihedral = math.radians(1.5)
    wing.twists.root = math.radians(1.0)
    wing.twists.tip = math.radians(1.0 + float(d22.twist_washout_deg))
    wing.aspect_ratio = float(pf["AR"])
    wing.thickness_to_chord = float(d22.tc_root)
    wing.origin = [[float(pf["x_root_m"]), 0.0, -0.34 * float(pf["R_fuse_m"])]]
    wing.aerodynamic_center = [float(pf["x_le_mac_m"] + 0.52 * pf["mac_m"]), 0.0, 0.0]
    wing.symmetric = True
    wing.vertical = False
    wing.high_mach = True
    vehicle.append_component(wing)

    net = RCAIDE.Framework.Networks.Fuel()
    net.tag = "fuel"
    prop = RCAIDE.Library.Components.Powertrain.Propulsors.Turbojet()
    prop.tag = "vce_propulsor"
    net.propulsors.append(prop)
    vehicle.append_energy_network(net)
    return vehicle


def _make_concorde_analyses(
    vehicle: RCAIDE.Vehicle,
    eval_record: dict[str, Any],
    d22: ConcordeDesign22D,
    pf: dict[str, Any],
    t_sl_total_N: float,
    task: ConcordeTLARTask,
):
    analyses = RCAIDE.Framework.Analyses.Vehicle()
    analyses.vehicle = vehicle
    analyses.append(RCAIDE.Framework.Analyses.Geometry.Geometry())
    analyses.append(ConcordePrescribedWeights())

    aero = ConcordeSU2Aerodynamics()
    aero.load_from_eval_record(eval_record, d22, pf)
    analyses.append(aero)

    energy = ConcordeVCEEnergy()
    energy.t_sl_total_N = float(t_sl_total_N)
    energy.bpr_cycle = float(d22.BPR_cycle)
    energy.isa_delta_k = float(task.shift.isa_delta_k)
    energy.tsfc_mult = float(task.shift.tsfc_mult)
    analyses.append(energy)

    analyses.append(RCAIDE.Framework.Analyses.Planets.Earth())
    analyses.append(RCAIDE.Framework.Analyses.Atmospheric.US_Standard_1976())
    return analyses


def _build_concorde_9seg_mission(analyses, task: ConcordeTLARTask, fast_res: dict[str, Any]):
    mission = RCAIDE.Framework.Mission.Sequential_Segments()
    mission.tag = f"concorde_{task.task_id}"
    Segments = RCAIDE.Framework.Mission.Segments
    base_seg = Segments.Segment()
    base_seg.state.numerics.number_of_control_points = 8

    H_cr = float(fast_res["H_cr_m"])
    M_cr = float(task.M_cr)
    R_total_m = float(task.R_cr_km) * 1000.0
    v_app = float(fast_res["V_app_ms"])
    h_fld = float(task.shift.field_elev_m)
    t_fld, _, _ = su2v.isa_atmosphere(h_fld)
    a_fld = math.sqrt(1.4 * 287.058 * t_fld)
    v_lof = 106.0

    def _wire(seg):
        seg.analyses.extend(analyses)
        seg.flight_dynamics.force_x = True
        seg.flight_dynamics.force_z = True
        seg.assigned_control_variables.throttle.active = True
        seg.assigned_control_variables.throttle.assigned_propulsors = [["vce_propulsor"]]
        seg.assigned_control_variables.pitch_angle.active = True
        return seg

    # 1. Takeoff Ground Roll
    seg_to = Segments.Ground.Takeoff(base_seg)
    seg_to.tag = "takeoff_roll"
    seg_to.analyses.extend(analyses)
    seg_to.velocity_start = 1.0
    seg_to.velocity_end = v_lof
    seg_to.friction_coefficient = 0.035
    seg_to.throttle = 1.0
    seg_to.altitude = h_fld
    seg_to.assigned_control_variables.throttle.assigned_propulsors = [["vce_propulsor"]]
    mission.append_segment(seg_to)

    # 2. Subsonic Climb (h_fld -> 10.0 km, -> Ma 0.90)
    m_lof = max(0.28, v_lof / a_fld)
    h_sub_top = min(10000.0, H_cr - 1000.0)
    seg_c1 = Segments.Climb.Linear_Mach_Constant_Rate(base_seg)
    seg_c1.tag = "climb_subsonic"
    _wire(seg_c1)
    seg_c1.altitude_start = h_fld
    seg_c1.altitude_end = h_sub_top
    seg_c1.mach_number_start = m_lof
    seg_c1.mach_number_end = 0.90
    seg_c1.climb_rate = 16.0
    mission.append_segment(seg_c1)

    # 3. Transonic Acceleration Pinch (10.0 -> 11.0 km, Ma 0.90 -> min(1.20, M_cr))
    h_tr_top = min(11000.0, max(h_sub_top + 400.0, H_cr - 500.0))
    m_tr_end = min(1.20, M_cr)
    seg_tr = Segments.Climb.Linear_Mach_Constant_Rate(base_seg)
    seg_tr.tag = "transonic_accel"
    _wire(seg_tr)
    seg_tr.altitude_start = h_sub_top
    seg_tr.altitude_end = h_tr_top
    seg_tr.mach_number_start = 0.90
    seg_tr.mach_number_end = m_tr_end
    seg_tr.climb_rate = 7.5
    mission.append_segment(seg_tr)

    # 4. Supersonic Climb to Iso-q Corridor
    if H_cr > h_tr_top + 100.0 and M_cr > m_tr_end + 0.02:
        seg_c2 = Segments.Climb.Linear_Mach_Constant_Rate(base_seg)
        seg_c2.tag = "supersonic_climb"
        _wire(seg_c2)
        seg_c2.altitude_start = h_tr_top
        seg_c2.altitude_end = H_cr
        seg_c2.mach_number_start = m_tr_end
        seg_c2.mach_number_end = M_cr
        seg_c2.climb_rate = 11.0
        mission.append_segment(seg_c2)

    # Compute cruise distance so climb + cruise + descent hits R_total_m cleanly
    climb_t = (h_sub_top - h_fld) / 16.0 + (h_tr_top - h_sub_top) / 7.5 + max(0.0, H_cr - h_tr_top) / 11.0
    climb_d = climb_t * (0.55 * M_cr * 295.0)
    desc_t = max(0.0, H_cr - 9500.0) / 10.0 + max(0.0, 9500.0 - h_fld) / 7.5
    desc_d = desc_t * (0.50 * M_cr * 295.0)
    cruise_dist_m = max(0.35 * R_total_m, R_total_m - climb_d - desc_d)

    # 5. Supersonic Iso-q Cruise (q_cr = 24.0 kPa)
    seg_cr = Segments.Cruise.Constant_Mach_Constant_Altitude(base_seg)
    seg_cr.tag = "supersonic_cruise"
    _wire(seg_cr)
    seg_cr.altitude = H_cr
    seg_cr.mach_number = M_cr
    seg_cr.distance = cruise_dist_m
    mission.append_segment(seg_cr)

    # 6. Supersonic Descent to Alternate Altitude (H_cr -> 9.5 km, M_cr -> 0.85)
    t_hcr, _, _ = su2v.isa_atmosphere(H_cr)
    t_95, _, _ = su2v.isa_atmosphere(9500.0)
    a_hcr = math.sqrt(1.4 * 287.058 * t_hcr)
    a_95 = math.sqrt(1.4 * 287.058 * t_95)
    seg_d1 = Segments.Descent.Linear_Speed_Constant_Rate(base_seg)
    seg_d1.tag = "supersonic_descent"
    _wire(seg_d1)
    seg_d1.altitude_start = H_cr
    seg_d1.altitude_end = 9500.0
    seg_d1.air_speed_start = M_cr * a_hcr
    seg_d1.air_speed_end = 0.85 * a_95
    seg_d1.descent_rate = 10.0
    mission.append_segment(seg_d1)

    # 7. Subsonic Alternate + 30 min Loiter at M=0.85, H=9.5 km (400 km + 1800 s * V_alt)
    v_alt = 0.85 * a_95
    alt_total_dist_m = 400000.0 + 1800.0 * v_alt
    seg_res = Segments.Cruise.Constant_Mach_Constant_Altitude(base_seg)
    seg_res.tag = "subsonic_alternate_reserve"
    _wire(seg_res)
    seg_res.altitude = 9500.0
    seg_res.mach_number = 0.85
    seg_res.distance = alt_total_dist_m
    mission.append_segment(seg_res)

    # 8. Final Approach Descent (9.5 km -> h_fld, M=0.85 -> V_app at MLW)
    seg_app = Segments.Descent.Linear_Speed_Constant_Rate(base_seg)
    seg_app.tag = "approach_descent"
    _wire(seg_app)
    seg_app.altitude_start = 9500.0
    seg_app.altitude_end = h_fld
    seg_app.air_speed_start = v_alt
    seg_app.air_speed_end = max(65.0, v_app)
    seg_app.descent_rate = 7.5
    mission.append_segment(seg_app)

    # 9. Landing Ground Roll (V_app -> 1.0 m/s)
    seg_ldg = Segments.Ground.Landing(base_seg)
    seg_ldg.tag = "landing_roll"
    seg_ldg.analyses.extend(analyses)
    seg_ldg.velocity_start = max(65.0, v_app)
    seg_ldg.velocity_end = 1.0
    seg_ldg.friction_coefficient = 0.36
    seg_ldg.throttle = 0.0
    seg_ldg.altitude = h_fld
    seg_ldg.assigned_control_variables.throttle.assigned_propulsors = [["vce_propulsor"]]
    mission.append_segment(seg_ldg)

    return mission


def verify_concorde_mission_rcaide(
    eval_record: dict[str, Any],
    task: ConcordeTLARTask,
    design_override: ConcordeDesign22D | None = None,
    close_mtow: bool = True,
) -> dict[str, Any]:
    """Run full 9-segment RCAIDE 1.5.0 verification & compare against mission_concorde_4d.py."""
    t0 = time.perf_counter()
    fast_obj = evaluate_concorde_mission(eval_record, task, design_override=design_override)
    fast_res = fast_obj.to_dict()
    if fast_res["status"] != "OK" or fast_res["MTOW_kg"] is None:
        return dict(
            schema="concorde_22d_rcaide_verify_v1",
            generated_at=now_iso(),
            design_id=eval_record.get("design_id", "unknown"),
            task=task.to_dict(),
            status=fast_res["status"],
            fast_model=fast_res,
            rcaide_mission=None,
            comparison=None,
        )

    l0_dict = eval_record.get("l0") or {}
    d22 = design_override if design_override is not None else ConcordeDesign22D(**l0_dict["design_22d"])
    pf = compute_concorde_planform(d22)
    gm = l0_dict.get("geometry_metrics") or {}
    if "manifold_full_surface_area_m2" in gm:
        pf["manifold_full_surface_area_m2"] = float(gm["manifold_full_surface_area_m2"])

    oew_kg = float(fast_res["OEW_kg"])
    m_pay_kg = float(task.m_pay_kg)
    zfw_kg = oew_kg + m_pay_kg
    m_to_cur = float(fast_res["MTOW_kg"])
    t_sl_N = float(d22.TW_sl_reheat) * m_to_cur * G0

    open_loop_total_fuel = None
    open_loop_resid = None
    results = None
    n_passes = 4 if close_mtow else 1
    for p_idx in range(n_passes):
        vehicle = _build_rcaide_concorde_vehicle(d22, pf, str(eval_record.get("design_id", "base")), m_to_cur, oew_kg, m_pay_kg)
        analyses = _make_concorde_analyses(vehicle, eval_record, d22, pf, t_sl_total_N=t_sl_N, task=task)
        mission = _build_concorde_9seg_mission(analyses, task, fast_res)
        results = mission.evaluate()
        m_start = float(results.segments[0].conditions.weights.vehicle.mass[0, 0])
        m_end = float(results.segments[-1].conditions.weights.vehicle.mass[-1, 0])
        burned_tot = m_start - m_end
        if p_idx == 0:
            open_loop_total_fuel = burned_tot
            open_loop_resid = (zfw_kg + burned_tot) - float(fast_res["MTOW_kg"])
        m_to_next = zfw_kg + burned_tot
        if not close_mtow or abs(m_to_next - m_to_cur) / max(m_to_cur, 1.0) < 1e-3:
            m_to_cur = m_to_next
            break
        m_to_cur = m_to_next

    mac = float(pf["mac_m"])
    x_cg_zfw = float(pf["x_cg_zfw_m"])
    m_to = float(results.segments[0].conditions.weights.vehicle.mass[0, 0])
    cg_shift_max_m = float(task.shift.cg_shift_max_mac) * mac

    seg_summaries = []
    traj = dict(
        segment=[], time_min=[], range_km=[], altitude_km=[], mach=[],
        mass_t=[], thrust_kN=[], drag_kN=[], LD=[], alpha_deg=[], throttle=[], x_cg_mac_pct=[],
    )
    takeoff_roll_m = None
    landing_roll_m = None
    fuel_primary_burn_kg = 0.0
    fuel_reserve_burn_kg = 0.0

    for seg in results.segments:
        cond = seg.conditions
        t_s = np.asarray(cond.frames.inertial.time[:, 0], dtype=float)
        r_m = np.asarray(cond.frames.inertial.aircraft_range[:, 0], dtype=float)
        alt_m = np.asarray(cond.freestream.altitude[:, 0], dtype=float)
        mach_v = np.asarray(cond.freestream.mach_number[:, 0], dtype=float)
        mass_kg = np.asarray(cond.weights.vehicle.mass[:, 0], dtype=float)
        th_N = np.asarray(cond.frames.body.thrust_force_vector[:, 0], dtype=float)
        drag_N = -np.asarray(cond.frames.wind.force_vector[:, 0], dtype=float)
        lift_N = -np.asarray(cond.frames.wind.force_vector[:, 2], dtype=float)
        alpha_d = np.degrees(np.asarray(cond.aerodynamics.angles.alpha[:, 0], dtype=float))
        if hasattr(cond.energy, "propulsors") and "vce_propulsor" in cond.energy.propulsors:
            thr_v = np.asarray(cond.energy.propulsors["vce_propulsor"].throttle[:, 0], dtype=float)
        else:
            thr_v = np.zeros_like(t_s)

        seg_fuel = float(mass_kg[0] - mass_kg[-1])
        if seg.tag == "subsonic_alternate_reserve":
            fuel_reserve_burn_kg += seg_fuel
        else:
            fuel_primary_burn_kg += seg_fuel
        if seg.tag == "takeoff_roll":
            takeoff_roll_m = float(r_m[-1] - r_m[0])
        elif seg.tag == "landing_roll":
            landing_roll_m = float(r_m[-1] - r_m[0])

        for i in range(len(t_s)):
            sup_frac = float(np.clip((mach_v[i] - 0.95) / max(task.M_cr - 0.95, 0.25), 0.0, 1.0))
            x_cg_i = x_cg_zfw + cg_shift_max_m * sup_frac
            x_cg_pct = (x_cg_i - float(pf["x_le_mac_m"])) / max(mac, 1.0) * 100.0
            ld_i = float(lift_N[i] / max(drag_N[i], 1.0)) if drag_N[i] > 10.0 else 0.0

            traj["segment"].append(str(seg.tag))
            traj["time_min"].append(round(float(t_s[i] / 60.0), 3))
            traj["range_km"].append(round(float(r_m[i] / 1000.0), 3))
            traj["altitude_km"].append(round(float(alt_m[i] / 1000.0), 4))
            traj["mach"].append(round(float(mach_v[i]), 4))
            traj["mass_t"].append(round(float(mass_kg[i] / 1000.0), 3))
            traj["thrust_kN"].append(round(float(th_N[i] / 1000.0), 2))
            traj["drag_kN"].append(round(float(drag_N[i] / 1000.0), 2))
            traj["LD"].append(round(ld_i, 3))
            traj["alpha_deg"].append(round(float(alpha_d[i]), 3))
            traj["throttle"].append(round(float(thr_v[i]), 4))
            traj["x_cg_mac_pct"].append(round(float(x_cg_pct), 2))

        seg_summaries.append(dict(
            tag=str(seg.tag),
            duration_s=round(float(t_s[-1] - t_s[0]), 2),
            range_km=round(float((r_m[-1] - r_m[0]) / 1000.0), 2),
            alt_start_km=round(float(alt_m[0] / 1000.0), 3),
            alt_end_km=round(float(alt_m[-1] / 1000.0), 3),
            mach_start=round(float(mach_v[0]), 3),
            mach_end=round(float(mach_v[-1]), 3),
            fuel_burned_kg=round(seg_fuel, 1),
            mean_LD=round(float(np.mean(lift_N / np.maximum(drag_N, 1.0))), 3),
            max_throttle=round(float(np.max(thr_v)), 4),
        ))

    total_fuel_rcaide = float(traj["mass_t"][0] - traj["mass_t"][-1]) * 1000.0
    landing_mass_rcaide = float(traj["mass_t"][-1]) * 1000.0
    mtow_implied_rcaide = zfw_kg + total_fuel_rcaide
    mtow_residual_kg = mtow_implied_rcaide - m_to
    tofl_rcaide_balanced_m = float(1.32 * (takeoff_roll_m + 280.0)) if takeoff_roll_m is not None else None
    fuel_cap_kg = float(pf["usable_fuel_kg"])

    rcaide_summary = dict(
        total_time_min=traj["time_min"][-1],
        total_range_km=traj["range_km"][-1],
        takeoff_mass_kg=round(m_to, 1),
        landing_mass_kg=round(landing_mass_rcaide, 1),
        zero_fuel_mass_kg=round(zfw_kg, 1),
        primary_fuel_burn_kg=round(fuel_primary_burn_kg, 1),
        reserve_fuel_burn_kg=round(fuel_reserve_burn_kg, 1),
        total_fuel_burned_kg=round(total_fuel_rcaide, 1),
        usable_fuel_cap_kg=round(fuel_cap_kg, 1),
        mtow_implied_kg=round(mtow_implied_rcaide, 1),
        mtow_closure_residual_kg=round(mtow_residual_kg, 1),
        mtow_closure_residual_pct=round(mtow_residual_kg / max(m_to, 1.0) * 100.0, 3),
        takeoff_ground_roll_m=round(takeoff_roll_m, 1) if takeoff_roll_m is not None else None,
        tofl_balanced_est_m=round(tofl_rcaide_balanced_m, 1) if tofl_rcaide_balanced_m is not None else None,
        landing_ground_roll_m=round(landing_roll_m, 1) if landing_roll_m is not None else None,
        cg_min_mac_pct=min(traj["x_cg_mac_pct"]),
        cg_max_mac_pct=max(traj["x_cg_mac_pct"]),
        fuel_within_tank=bool(total_fuel_rcaide <= fuel_cap_kg),
        landing_above_zfw=bool(landing_mass_rcaide >= zfw_kg - 0.005 * m_to),
        tofl_within_limit=bool(tofl_rcaide_balanced_m is not None and tofl_rcaide_balanced_m <= task.TOFL_max_m),
        segments=seg_summaries,
        elapsed_s=round(time.perf_counter() - t0, 3),
    )

    f_fast_burn = float(fast_res["fuel_burn_kg"])
    f_fast_tot = float(fast_res["fuel_total_kg"])
    m_fast_mtow = float(fast_res["MTOW_kg"])
    comparison = dict(
        primary_fuel_fast_kg=round(f_fast_burn, 1),
        primary_fuel_rcaide_kg=round(fuel_primary_burn_kg, 1),
        primary_fuel_diff_pct=round((fuel_primary_burn_kg - f_fast_burn) / max(f_fast_burn, 1.0) * 100.0, 3),
        total_fuel_fast_kg=round(f_fast_tot, 1),
        total_fuel_rcaide_open_loop_kg=round(float(open_loop_total_fuel), 1) if open_loop_total_fuel is not None else None,
        total_fuel_rcaide_kg=round(total_fuel_rcaide, 1),
        total_fuel_diff_pct=round((total_fuel_rcaide - f_fast_tot) / max(f_fast_tot, 1.0) * 100.0, 3),
        mtow_fast_kg=round(m_fast_mtow, 1),
        mtow_rcaide_open_loop_residual_kg=round(float(open_loop_resid), 1) if open_loop_resid is not None else None,
        mtow_rcaide_closed_kg=round(mtow_implied_rcaide, 1),
        mtow_diff_pct=round((mtow_implied_rcaide - m_fast_mtow) / max(m_fast_mtow, 1.0) * 100.0, 3),
        tofl_fast_m=round(float(fast_res["TOFL_m"]), 1),
        tofl_rcaide_balanced_m=round(tofl_rcaide_balanced_m, 1) if tofl_rcaide_balanced_m is not None else None,
    )

    return dict(
        schema="concorde_22d_rcaide_verify_v1",
        generated_at=now_iso(),
        design_id=eval_record.get("design_id", "unknown"),
        task=task.to_dict(),
        status="OK",
        fast_model=fast_res,
        rcaide_mission=rcaide_summary,
        comparison=comparison,
        trajectory=traj,
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Concorde 22D RCAIDE 1.5.0 9-segment mission verification")
    ap.add_argument("--eval-json", type=Path, required=True, help="Path to Concorde SU2 eval JSON (or stage0 JSON with raw_prod_eval)")
    ap.add_argument("--out-json", type=Path, default=HERE / "validation" / "stage1_rcaide_cbase000.json")
    args = ap.parse_args()

    raw = json.loads(args.eval_json.read_text(encoding="utf-8"))
    ev = raw["raw_prod_eval"] if "raw_prod_eval" in raw else raw
    tasks = [
        ConcordeTLARTask("C_BASE_Nom_M202", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=13000.0, TOFL_max_m=3550.0, shift=SHIFT_NOMINAL),
        ConcordeTLARTask("C_BASE_LowSup_M145", M_cr=1.45, R_cr_km=5200.0, m_pay_kg=13000.0, TOFL_max_m=3200.0, shift=SHIFT_NOMINAL),
        ConcordeTLARTask("C_BASE_HighMach_M235", M_cr=2.35, R_cr_km=6000.0, m_pay_kg=10000.0, TOFL_max_m=3600.0, shift=SHIFT_NOMINAL),
    ]
    reports = []
    for tk in tasks:
        rep = verify_concorde_mission_rcaide(ev, tk)
        reports.append(rep)
        c = rep.get("comparison") or {}
        rm = rep.get("rcaide_mission") or {}
        print(
            f"[RCAIDE CONCORDE] {tk.task_id:22s}: status={rep['status']} | "
            f"burn_fast={c.get('primary_fuel_fast_kg')} vs rcaide={c.get('primary_fuel_rcaide_kg')} kg "
            f"({c.get('primary_fuel_diff_pct')}%) | total_fuel_rcaide={c.get('total_fuel_rcaide_kg')} kg | "
            f"MTOW_rcaide={c.get('mtow_rcaide_closed_kg')} kg (diff {c.get('mtow_diff_pct')}%) | "
            f"CG_mac=[{rm.get('cg_min_mac_pct')}%, {rm.get('cg_max_mac_pct')}%]",
            flush=True,
        )

    out_doc = dict(
        schema="concorde_stage1_rcaide_bundle_v1",
        generated_at=now_iso(),
        source_eval_json=str(args.eval_json),
        verifications=reports,
    )
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    print(f"[RCAIDE SAVED] {args.out_json}", flush=True)


if __name__ == "__main__":
    main()
