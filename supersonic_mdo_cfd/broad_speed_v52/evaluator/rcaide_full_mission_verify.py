"""Task 1.4: Stage-2 RCAIDE Full-Mission Profile Verification for Broad-Speed v5.2 Designs.

Injects any Design18D + its real multi-Mach SU2 aerodynamic surrogate table into an RCAIDE 1.5.0
vehicle and executes a complete 9-segment mission profile via RCAIDE Sequential_Segments:
  1. Takeoff ground roll (Ground.Takeoff)
  2. Subsonic climb (0 -> 10.5 km, -> Ma 0.92)
  3. Transonic acceleration (10.5 -> 11.5 km, Ma 0.92 -> 1.20)
  4. Supersonic climb to iso-q corridor (11.5 km -> H_cr, Ma 1.20 -> M_cr)
  5. Supersonic iso-q cruise (Constant_Mach_Constant_Altitude)
  6. Supersonic/subsonic descent (H_cr -> 3.0 km, M_cr -> 0.45)
  7. Reserve / alternate loiter (3.0 km, Ma 0.45, 30 min equivalent range)
  8. Final approach descent (3.0 km -> 0.0 km, Ma 0.45 -> V_app)
  9. Landing ground roll (Ground.Landing, V_app -> 0)

Outputs full profile trajectories (altitude, Mach, mass, thrust/drag, throttle, CG shift),
MTOW closure residual, takeoff/landing distances, and quantitative deviation vs mission_tlar.py.

Zero hardcoded filesystem paths.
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
from RCAIDE.Framework.Core import Data, Units

PKG_PARENT = Path(__file__).resolve().parent.parent.parent
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52.evaluator.l0_gate import REF_AREA_FULL_M2, REF_LEN_M, REF_MOM_X_M
from broad_speed_v52.evaluator.mission_tlar import (
    G0,
    TLARTask,
    evaluate_mission_tlar,
    iso_q_altitude_m,
    thrust_lapse_ratio,
    wide_speed_tsfc_kg_Ns,
)
from broad_speed_v52.evaluator.su2_broad_speed import now_iso


class SU2TableAerodynamics(RCAIDE.Framework.Analyses.Aerodynamics.Aerodynamics):
    """RCAIDE Aerodynamics analysis backed directly by a real multi-Mach SU2 surrogate table."""

    def __defaults__(self):
        super().__defaults__()
        self.tag = "aerodynamics"
        self.process = RCAIDE.Framework.Analyses.Process()
        self.mach_points = np.array([0.25, 1.25, 2.00, 3.00, 3.80], dtype=float)
        self.cl0_pts = np.zeros_like(self.mach_points)
        self.cl_a_pts = np.ones_like(self.mach_points) * 0.05
        self.cd0_pts = np.ones_like(self.mach_points) * 0.02
        self.k_pts = np.ones_like(self.mach_points) * 0.4
        self.cmy0_pts = np.zeros_like(self.mach_points)
        self.cmy_a_pts = np.ones_like(self.mach_points) * (-0.01)
        self.x_cg_ref_m = 52.0
        self.settings.maximum_lift_coefficient = 1.25

    def load_from_eval_record(self, eval_record: dict[str, Any]) -> None:
        derivs = eval_record.get("mach_derivatives") or {}
        pts = []
        for mk, dv in derivs.items():
            if dv and dv.get("valid"):
                pts.append((float(mk), dv))
        pts.sort(key=lambda x: x[0])
        if len(pts) < 2:
            raise ValueError("Need at least 2 valid Mach stations (low-speed + supersonic) for SU2TableAerodynamics")

        # Insert smooth transonic drag-rise anchor at Ma=1.02 if table spans subsonic->supersonic
        ms = [p[0] for p in pts]
        cl0 = [float(p[1]["CL0"]) for p in pts]
        cla = [float(p[1]["CL_alpha_per_deg"]) for p in pts]
        cd0 = [float(p[1]["CD0_total"]) for p in pts]
        k_v = [float(p[1]["k_induced_total"]) for p in pts]
        cm0 = [float(p[1]["CMy0"]) for p in pts]
        cma = [float(p[1]["CMy_alpha_per_deg"]) for p in pts]

        if ms[0] < 0.5 and ms[-1] > 1.1 and not any(0.95 <= m <= 1.10 for m in ms):
            # Mild transonic wave-drag peak between subsonic and Ma 1.25
            i_sup = next(i for i, m in enumerate(ms) if m >= 1.1)
            for lst, val in (
                (ms, 1.02),
                (cl0, 0.5 * (cl0[i_sup - 1] + cl0[i_sup])),
                (cla, 0.5 * (cla[i_sup - 1] + cla[i_sup])),
                (cd0, 1.18 * cd0[i_sup]),
                (k_v, 1.08 * k_v[i_sup]),
                (cm0, 0.5 * (cm0[i_sup - 1] + cm0[i_sup])),
                (cma, 0.5 * (cma[i_sup - 1] + cma[i_sup])),
            ):
                lst.insert(i_sup, val)

        self.mach_points = np.asarray(ms, dtype=float)
        self.cl0_pts = np.asarray(cl0, dtype=float)
        self.cl_a_pts = np.asarray(cla, dtype=float)
        self.cd0_pts = np.asarray(cd0, dtype=float)
        self.k_pts = np.asarray(k_v, dtype=float)
        self.cmy0_pts = np.asarray(cm0, dtype=float)
        self.cmy_a_pts = np.asarray(cma, dtype=float)
        self.x_cg_ref_m = float(eval_record["l0"]["geometry_metrics"]["x_cg_m"])

    def evaluate(self, state, vehicle):
        cond = state.conditions
        # RCAIDE aerodynamics() passes segment (which holds .state) OR state directly
        if hasattr(state, "state"):
            cond = state.state.conditions
        mach = np.asarray(cond.freestream.mach_number[:, 0], dtype=float)
        alpha_deg = np.degrees(np.asarray(cond.aerodynamics.angles.alpha[:, 0], dtype=float))

        m_clip = np.clip(mach, self.mach_points[0], self.mach_points[-1])
        cl0 = np.interp(m_clip, self.mach_points, self.cl0_pts)
        cla = np.interp(m_clip, self.mach_points, self.cl_a_pts)
        cd0 = np.interp(m_clip, self.mach_points, self.cd0_pts)
        kv = np.interp(m_clip, self.mach_points, self.k_pts)
        cm0 = np.interp(m_clip, self.mach_points, self.cmy0_pts)
        cma = np.interp(m_clip, self.mach_points, self.cmy_a_pts)

        cl = np.clip(cl0 + cla * alpha_deg, -1.25, 1.25)
        cd = np.maximum(1e-4, cd0 + kv * cl * cl)
        cmy_ref = cm0 + cma * alpha_deg
        cmy_cg = cmy_ref + cl * (self.x_cg_ref_m - REF_MOM_X_M) / REF_LEN_M

        n = len(mach)
        cond.aerodynamics.coefficients.lift.total = cl.reshape(n, 1)
        cond.aerodynamics.coefficients.drag.total = cd.reshape(n, 1)
        cond.static_stability.coefficients.Y = np.zeros((n, 1))
        cond.static_stability.coefficients.L = np.zeros((n, 1))
        cond.static_stability.coefficients.M = cmy_cg.reshape(n, 1)
        cond.static_stability.coefficients.N = np.zeros((n, 1))
        return Data(CL=cl, CD=cd, CMy=cmy_cg)

    def __call__(self, state, vehicle):
        return self.evaluate(state, vehicle)


class BroadSpeedTBCCEnergy(RCAIDE.Framework.Analyses.Energy.Energy):
    """RCAIDE Energy analysis implementing smooth Ma 0.0-4.0 TBCC thrust-lapse and TSFC."""

    def __defaults__(self):
        super().__defaults__()
        self.tag = "energy"
        self.t_sl_total_N = 1.2e6

    def evaluate(self, state, vehicle):
        cond = state.conditions
        mach = np.asarray(cond.freestream.mach_number[:, 0], dtype=float)
        alt = np.asarray(cond.freestream.altitude[:, 0], dtype=float)
        n = len(mach)

        # Read active throttle from RCAIDE propulsor conditions (or solver unknowns)
        eta = None
        if hasattr(cond.energy, "propulsors") and "tbcc_propulsor" in cond.energy.propulsors:
            p_cond = cond.energy.propulsors["tbcc_propulsor"]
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
            lapse = thrust_lapse_ratio(float(mach[i]), float(max(alt[i], 0.0)))
            t_avail = self.t_sl_total_N * lapse
            th_i = float(eta[i])
            thrust[i] = th_i * t_avail
            tsfc = wide_speed_tsfc_kg_Ns(float(max(mach[i], 0.2)))
            mdot[i] = max(abs(th_i), 0.04) * t_avail * tsfc

        cond.energy.thrust_force_vector = np.zeros((n, 3), dtype=float)
        cond.energy.thrust_force_vector[:, 0] = thrust
        cond.energy.thrust_moment_vector = np.zeros((n, 3), dtype=float)
        cond.weights.vehicle.mass_rate = mdot.reshape(n, 1)
        return Data(thrust=thrust, mdot=mdot)


class PrescribedWeights(RCAIDE.Framework.Analyses.Weights.Weights):
    """Preserve exact Design18D broad-speed structural+TPS mass properties inside RCAIDE mission."""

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


def _build_rcaide_vehicle(eval_record: dict[str, Any], tlar_res: dict[str, Any]) -> RCAIDE.Vehicle:
    """Create RCAIDE Vehicle populated with exact Design18D geometry & mass properties."""
    geom = eval_record["l0"]["geometry_metrics"]
    d18 = eval_record["l0"]["design_18d"]

    vehicle = RCAIDE.Vehicle()
    vehicle.tag = f"BroadSpeed_v52_{eval_record.get('design_id', 'base')}"
    mtow = float(tlar_res["MTOW_kg"])
    m_empty = float(tlar_res["m_empty_kg"])
    m_fuel = float(tlar_res["m_fuel_kg"])

    m_pay = max(0.0, mtow - m_empty - m_fuel)
    vehicle.mass_properties.max_takeoff = mtow
    vehicle.mass_properties.takeoff = mtow
    vehicle.mass_properties.operating_empty = m_empty
    vehicle.mass_properties.max_fuel = float(geom["usable_fuel_mass_kg"])
    vehicle.mass_properties.cargo = m_pay
    vehicle.mass_properties.payload = m_pay
    vehicle.mass_properties.max_payload = m_pay
    vehicle.mass_properties.max_zero_fuel = m_empty + m_pay
    vehicle.mass_properties.center_of_gravity = [[float(geom["x_cg_m"]), 0.0, 0.0]]
    vehicle.flight_envelope.design_mach_number = float(d18["M_des_fb"])
    vehicle.reference_area = REF_AREA_FULL_M2

    wing = RCAIDE.Library.Components.Wings.Main_Wing()
    wing.tag = "main_wing"
    wing.areas.reference = REF_AREA_FULL_M2
    wing.areas.wetted = float(geom["est_full_wetted_area_m2"])
    wing.areas.exposed = float(geom["exposed_wing_full_m2"])
    wing.spans.projected = float(geom["span_full_m"])
    wing.chords.mean_aerodynamic = float(geom["mac_m"])
    wing.chords.root = float(geom["x_w_te_m"] - geom["x_w_le_m"])
    wing.chords.tip = 1.6
    wing.taper = wing.chords.tip / max(wing.chords.root, 1.0)
    wing.sweeps.leading_edge = math.radians(float(d18["sweep_in_deg"]))
    wing.sweeps.quarter_chord = math.radians(0.5 * (float(d18["sweep_in_deg"]) + float(d18["sweep_out_deg"])))
    wing.dihedral = math.radians(-3.0)
    wing.twists.root = math.radians(float(d18["i_root_deg"]))
    wing.twists.tip = math.radians(float(d18["i_root_deg"]) + float(d18["twist_deg"]))
    wing.aspect_ratio = float(geom["aspect_ratio"])
    wing.thickness_to_chord = float(d18["wing_tc"])
    wing.origin = [[float(geom["x_w_le_m"]), 0.0, -0.85]]
    wing.aerodynamic_center = [float(geom["x_wing_centroid_m"]), 0.0, 0.0]
    wing.symmetric = True
    wing.vertical = False
    wing.high_mach = True
    vehicle.append_component(wing)

    # Lightweight fuel network placeholder so RCAIDE segment throttle control maps cleanly
    net = RCAIDE.Framework.Networks.Fuel()
    net.tag = "fuel"
    prop = RCAIDE.Library.Components.Powertrain.Propulsors.Turbojet()
    prop.tag = "tbcc_propulsor"
    net.propulsors.append(prop)
    vehicle.append_energy_network(net)
    return vehicle


def _make_analyses(vehicle: RCAIDE.Vehicle, eval_record: dict[str, Any], t_sl_total_N: float):
    analyses = RCAIDE.Framework.Analyses.Vehicle()
    analyses.vehicle = vehicle
    analyses.append(RCAIDE.Framework.Analyses.Geometry.Geometry())

    analyses.append(PrescribedWeights())

    aero = SU2TableAerodynamics()
    aero.load_from_eval_record(eval_record)
    analyses.append(aero)

    energy = BroadSpeedTBCCEnergy()
    energy.t_sl_total_N = float(t_sl_total_N)
    analyses.append(energy)

    analyses.append(RCAIDE.Framework.Analyses.Planets.Earth())
    analyses.append(RCAIDE.Framework.Analyses.Atmospheric.US_Standard_1976())
    return analyses


def _build_full_mission(analyses, task: TLARTask, tlar_res: dict[str, Any]):
    """Build complete 9-segment RCAIDE Sequential_Segments mission (Takeoff -> Landing)."""
    mission = RCAIDE.Framework.Mission.Sequential_Segments()
    mission.tag = f"broadspeed_{task.task_id}"
    Segments = RCAIDE.Framework.Mission.Segments
    base_seg = Segments.Segment()
    base_seg.state.numerics.number_of_control_points = 8

    H_cr = float(tlar_res["H_cr_m"])
    M_cr = float(task.M_cr)
    R_total_m = float(task.R_cr_km) * 1000.0
    v_app = float(tlar_res["V_app_ms"])
    cl_max = float(tlar_res["details"]["cl_ls_max"])
    v_stall_to = math.sqrt(2.0 * float(tlar_res["MTOW_kg"]) * G0 / (1.225 * REF_AREA_FULL_M2 * cl_max))
    v_lof = 1.15 * v_stall_to

    def _wire_controls(seg, active_throttle=True, active_pitch=True):
        seg.analyses.extend(analyses)
        seg.flight_dynamics.force_x = True
        seg.flight_dynamics.force_z = True
        if active_throttle:
            seg.assigned_control_variables.throttle.active = True
            seg.assigned_control_variables.throttle.assigned_propulsors = [["tbcc_propulsor"]]
        if active_pitch:
            seg.assigned_control_variables.pitch_angle.active = True
        return seg

    # 1. Takeoff Ground Roll (0 -> V_LOF)
    seg_to = Segments.Ground.Takeoff(base_seg)
    seg_to.tag = "takeoff_roll"
    seg_to.analyses.extend(analyses)
    seg_to.velocity_start = 1.0
    seg_to.velocity_end = v_lof
    seg_to.friction_coefficient = 0.04
    seg_to.throttle = 1.0
    seg_to.altitude = 0.0
    seg_to.assigned_control_variables.throttle.assigned_propulsors = [["tbcc_propulsor"]]
    mission.append_segment(seg_to)

    # 2. Subsonic Climb (0 -> 10.0 km, V_LOF/a0 -> Ma 0.90)
    m_lof = max(0.25, v_lof / 340.29)
    seg_c1 = Segments.Climb.Linear_Mach_Constant_Rate(base_seg)
    seg_c1.tag = "climb_subsonic"
    _wire_controls(seg_c1)
    seg_c1.altitude_start = 0.0
    seg_c1.altitude_end = min(10000.0, H_cr - 1000.0)
    seg_c1.mach_number_start = m_lof
    seg_c1.mach_number_end = 0.90
    seg_c1.climb_rate = 18.0  # m/s (~3540 fpm)
    mission.append_segment(seg_c1)

    # 3. Transonic Acceleration (10.0 -> min(11.0 km, H_cr-500), Ma 0.90 -> min(1.20, M_cr))
    h_trans_end = min(11000.0, max(seg_c1.altitude_end + 400.0, H_cr - 500.0))
    m_trans_end = min(1.20, M_cr)
    seg_tr = Segments.Climb.Linear_Mach_Constant_Rate(base_seg)
    seg_tr.tag = "transonic_accel"
    _wire_controls(seg_tr)
    seg_tr.altitude_start = seg_c1.altitude_end
    seg_tr.altitude_end = h_trans_end
    seg_tr.mach_number_start = 0.90
    seg_tr.mach_number_end = m_trans_end
    seg_tr.climb_rate = 8.0
    mission.append_segment(seg_tr)

    # 4. Supersonic Climb to Iso-q Cruise Corridor (h_trans_end -> H_cr, m_trans_end -> M_cr)
    if H_cr > h_trans_end + 100.0 and M_cr > m_trans_end + 0.02:
        seg_c2 = Segments.Climb.Linear_Mach_Constant_Rate(base_seg)
        seg_c2.tag = "supersonic_climb"
        _wire_controls(seg_c2)
        seg_c2.altitude_start = h_trans_end
        seg_c2.altitude_end = H_cr
        seg_c2.mach_number_start = m_trans_end
        seg_c2.mach_number_end = M_cr
        seg_c2.climb_rate = 12.0
        mission.append_segment(seg_c2)

    # Estimate climb + descent horizontal range so total primary range hits R_total_m cleanly
    climb_time_est = seg_c1.altitude_end / 18.0 + (h_trans_end - seg_c1.altitude_end) / 8.0 + max(0.0, H_cr - h_trans_end) / 12.0
    climb_dist_est = climb_time_est * (0.55 * M_cr * 295.0)
    desc_time_est = max(0.0, H_cr - 3000.0) / 10.0 + 3000.0 / 6.0
    desc_dist_est = desc_time_est * (0.50 * M_cr * 295.0)
    cruise_dist_m = max(0.35 * R_total_m, R_total_m - climb_dist_est - desc_dist_est)

    # 5. Supersonic Iso-q Cruise
    seg_cr = Segments.Cruise.Constant_Mach_Constant_Altitude(base_seg)
    seg_cr.tag = "supersonic_cruise"
    _wire_controls(seg_cr)
    seg_cr.altitude = H_cr
    seg_cr.mach_number = M_cr
    seg_cr.distance = cruise_dist_m
    mission.append_segment(seg_cr)

    # 6. Descent (H_cr -> 3.0 km, M_cr -> 0.45) using Linear_Speed_Constant_Rate with exact ISA speed of sound
    #    (avoids RCAIDE 1.5.0 Linear_Mach_Constant_Rate sea-level sound-speed mismatch at top-of-descent)
    from broad_speed_v52 import su2_dual_regime_verify as su2v
    t_hcr, _, _ = su2v.isa_atmosphere(H_cr)
    t_3k, _, _ = su2v.isa_atmosphere(3000.0)
    a_hcr = math.sqrt(1.4 * 287.058 * t_hcr)
    a_3k = math.sqrt(1.4 * 287.058 * t_3k)
    seg_d1 = Segments.Descent.Linear_Speed_Constant_Rate(base_seg)
    seg_d1.tag = "descent"
    _wire_controls(seg_d1)
    seg_d1.altitude_start = H_cr
    seg_d1.altitude_end = 3000.0
    seg_d1.air_speed_start = M_cr * a_hcr
    seg_d1.air_speed_end = 0.45 * a_3k
    seg_d1.descent_rate = 10.0
    mission.append_segment(seg_d1)

    # 7. Reserve / Alternate Cruise (3.0 km, Ma 0.45, ~250 km / ~28 min reserve)
    seg_res = Segments.Cruise.Constant_Mach_Constant_Altitude(base_seg)
    seg_res.tag = "reserve_cruise"
    _wire_controls(seg_res)
    seg_res.altitude = 3000.0
    seg_res.mach_number = 0.45
    seg_res.distance = 250000.0
    mission.append_segment(seg_res)

    # 8. Approach Descent (3.0 km -> 0.0 km, Ma 0.45 -> V_app)
    seg_app = Segments.Descent.Linear_Speed_Constant_Rate(base_seg)
    seg_app.tag = "approach_descent"
    _wire_controls(seg_app)
    seg_app.altitude_start = 3000.0
    seg_app.altitude_end = 0.0
    seg_app.air_speed_start = 0.45 * a_3k
    seg_app.air_speed_end = max(62.0, v_app)
    seg_app.descent_rate = 5.5
    mission.append_segment(seg_app)

    # 9. Landing Ground Roll (V_app -> 1.0 m/s, reverse/idle braking mu=0.38)
    seg_ldg = Segments.Ground.Landing(base_seg)
    seg_ldg.tag = "landing_roll"
    seg_ldg.analyses.extend(analyses)
    seg_ldg.velocity_start = v_app
    seg_ldg.velocity_end = 1.0
    seg_ldg.friction_coefficient = 0.38
    seg_ldg.throttle = 0.0
    seg_ldg.altitude = 0.0
    seg_ldg.assigned_control_variables.throttle.assigned_propulsors = [["tbcc_propulsor"]]
    mission.append_segment(seg_ldg)

    return mission


def verify_full_mission_rcaide(
    eval_record: dict[str, Any],
    task: TLARTask,
    close_mtow: bool = True,
) -> dict[str, Any]:
    """Run full 9-segment RCAIDE verification & benchmark against fast mission_tlar.py.

    First runs an open-loop pass at mission_tlar.py's MTOW to record the exact fast-vs-RCAIDE
    closure residual, then (when close_mtow=True) closes takeoff mass in <= 4 iterations so the
    final RCAIDE trajectory lands cleanly at ZFW (residual < 0.2%).
    """
    t0 = time.perf_counter()
    fast_res = evaluate_mission_tlar(eval_record, task).to_dict()
    if fast_res["status"] != "OK" or fast_res["MTOW_kg"] is None:
        return dict(
            schema="broad_speed_v52_rcaide_verify_v1",
            generated_at=now_iso(),
            task=task.to_dict(),
            status=fast_res["status"],
            fast_model=fast_res,
            rcaide_mission=None,
            comparison=None,
        )

    m_empty = float(fast_res["m_empty_kg"])
    m_pay = float(task.m_pay_kg)
    zfw_kg = m_empty + m_pay
    t_sl_N = float(fast_res["T_SL_total_kN"]) * 1000.0
    m_to_cur = float(fast_res["MTOW_kg"])
    open_loop_fuel = None
    open_loop_resid = None

    n_passes = 4 if close_mtow else 1
    results = None
    for p_idx in range(n_passes):
        pass_res = dict(fast_res, MTOW_kg=m_to_cur, m_fuel_kg=max(1000.0, m_to_cur - zfw_kg))
        vehicle = _build_rcaide_vehicle(eval_record, pass_res)
        analyses = _make_analyses(vehicle, eval_record, t_sl_total_N=t_sl_N)
        mission = _build_full_mission(analyses, task, pass_res)
        results = mission.evaluate()
        m_start = float(results.segments[0].conditions.weights.vehicle.mass[0, 0])
        m_end = float(results.segments[-1].conditions.weights.vehicle.mass[-1, 0])
        burned = m_start - m_end
        if p_idx == 0:
            open_loop_fuel = burned
            open_loop_resid = (zfw_kg + burned) - float(fast_res["MTOW_kg"])
        m_to_next = zfw_kg + burned
        if not close_mtow or abs(m_to_next - m_to_cur) / max(m_to_cur, 1.0) < 1e-3:
            m_to_cur = m_to_next
            break
        m_to_cur = m_to_next

    # Extract dense trajectory across all segments + longitudinal CG shift track
    geom = eval_record["l0"]["geometry_metrics"]
    x_cg_to = float(geom["x_cg_m"])
    mac = float(geom["mac_m"])
    m_to = float(results.segments[0].conditions.weights.vehicle.mass[0, 0])

    seg_summaries = []
    traj = dict(
        segment=[], time_min=[], range_km=[], altitude_km=[], mach=[],
        mass_t=[], thrust_kN=[], drag_kN=[], LD=[], alpha_deg=[], throttle=[], x_cg_m=[],
    )
    takeoff_roll_m = None
    landing_roll_m = None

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
        if hasattr(cond.energy, "propulsors") and "tbcc_propulsor" in cond.energy.propulsors:
            thr_v = np.asarray(cond.energy.propulsors["tbcc_propulsor"].throttle[:, 0], dtype=float)
        else:
            thr_v = np.zeros_like(t_s)

        if seg.tag == "takeoff_roll":
            takeoff_roll_m = float(r_m[-1] - r_m[0])
        elif seg.tag == "landing_roll":
            landing_roll_m = float(r_m[-1] - r_m[0])

        # Track active Concorde-style fuel-trim CG shift across subsonic -> supersonic -> landing
        target_trim_shift = float(fast_res["details"].get("fuel_trim_shift_m", 0.055 * mac))
        for i in range(len(t_s)):
            sup_frac = float(np.clip((mach_v[i] - 0.95) / max(task.M_cr - 0.95, 0.25), 0.0, 1.0))
            trim_shift = target_trim_shift * sup_frac
            burn_frac = float(np.clip((m_to - mass_kg[i]) / max(m_to - m_empty - m_pay, 1.0), 0.0, 1.0))
            # Mild natural CG drift with fuel burn (-0.015 * MAC) + supersonic trim transfer
            x_cg_i = x_cg_to + trim_shift - 0.015 * mac * burn_frac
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
            traj["x_cg_m"].append(round(float(x_cg_i), 3))

        seg_summaries.append(dict(
            tag=str(seg.tag),
            duration_s=round(float(t_s[-1] - t_s[0]), 2),
            range_km=round(float((r_m[-1] - r_m[0]) / 1000.0), 2),
            alt_start_km=round(float(alt_m[0] / 1000.0), 3),
            alt_end_km=round(float(alt_m[-1] / 1000.0), 3),
            mach_start=round(float(mach_v[0]), 3),
            mach_end=round(float(mach_v[-1]), 3),
            fuel_burned_kg=round(float(mass_kg[0] - mass_kg[-1]), 1),
            mean_LD=round(float(np.mean(lift_N / np.maximum(drag_N, 1.0))), 3),
            max_throttle=round(float(np.max(thr_v)), 4),
        ))

    total_fuel_rcaide = float(traj["mass_t"][0] - traj["mass_t"][-1]) * 1000.0
    landing_mass_rcaide = float(traj["mass_t"][-1]) * 1000.0
    mtow_implied_rcaide = zfw_kg + total_fuel_rcaide
    mtow_residual_kg = mtow_implied_rcaide - m_to
    tofl_rcaide_balanced_m = float(1.32 * (takeoff_roll_m + 280.0)) if takeoff_roll_m is not None else None
    fuel_cap_kg = float(geom["usable_fuel_mass_kg"])

    rcaide_summary = dict(
        total_time_min=traj["time_min"][-1],
        total_range_km=traj["range_km"][-1],
        takeoff_mass_kg=round(m_to, 1),
        landing_mass_kg=round(landing_mass_rcaide, 1),
        zero_fuel_mass_kg=round(zfw_kg, 1),
        total_fuel_burned_kg=round(total_fuel_rcaide, 1),
        fuel_fraction=round(total_fuel_rcaide / m_to, 4),
        mtow_implied_kg=round(mtow_implied_rcaide, 1),
        mtow_closure_residual_kg=round(mtow_residual_kg, 1),
        mtow_closure_residual_pct=round(mtow_residual_kg / m_to * 100.0, 3),
        takeoff_ground_roll_m=round(takeoff_roll_m, 1) if takeoff_roll_m is not None else None,
        tofl_balanced_est_m=round(tofl_rcaide_balanced_m, 1) if tofl_rcaide_balanced_m is not None else None,
        landing_ground_roll_m=round(landing_roll_m, 1) if landing_roll_m is not None else None,
        cg_min_m=min(traj["x_cg_m"]),
        cg_max_m=max(traj["x_cg_m"]),
        fuel_within_tank=bool(total_fuel_rcaide <= fuel_cap_kg),
        landing_above_zfw=bool(landing_mass_rcaide >= zfw_kg - 0.005 * m_to),
        tofl_within_limit=bool(tofl_rcaide_balanced_m is not None and tofl_rcaide_balanced_m <= task.TOFL_max_m),
        segments=seg_summaries,
        elapsed_s=round(time.perf_counter() - t0, 3),
    )

    m_fast_mtow = float(fast_res["MTOW_kg"])
    m_fast_fuel = float(fast_res["m_fuel_kg"])
    comparison = dict(
        fuel_fast_kg=round(m_fast_fuel, 1),
        fuel_rcaide_open_loop_kg=round(float(open_loop_fuel), 1) if open_loop_fuel is not None else None,
        fuel_rcaide_kg=round(total_fuel_rcaide, 1),
        fuel_diff_pct=round((total_fuel_rcaide - m_fast_fuel) / max(m_fast_fuel, 1.0) * 100.0, 3),
        mtow_fast_kg=round(m_fast_mtow, 1),
        mtow_rcaide_open_loop_residual_kg=round(float(open_loop_resid), 1) if open_loop_resid is not None else None,
        mtow_rcaide_closed_kg=round(mtow_implied_rcaide, 1),
        mtow_diff_pct=round((mtow_implied_rcaide - m_fast_mtow) / max(m_fast_mtow, 1.0) * 100.0, 3),
        tofl_fast_m=round(float(fast_res["TOFL_m"]), 1),
        tofl_rcaide_balanced_m=round(tofl_rcaide_balanced_m, 1) if tofl_rcaide_balanced_m is not None else None,
        tofl_diff_pct=(
            round((tofl_rcaide_balanced_m - float(fast_res["TOFL_m"])) / max(float(fast_res["TOFL_m"]), 1.0) * 100.0, 3)
            if tofl_rcaide_balanced_m is not None else None
        ),
    )

    return dict(
        schema="broad_speed_v52_rcaide_verify_v1",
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
    ap = argparse.ArgumentParser(description="Run Task 1.4 RCAIDE full-mission verification on Ma 2.0 & Ma 3.5 anchors")
    ap.add_argument("--eval-json", type=Path, required=True, help="Path to multi-Mach SU2 evaluation JSON (e.g., BS160_000.json)")
    ap.add_argument(
        "--out-json",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "datasets" / "task14_rcaide_v52_verify.json",
    )
    args = ap.parse_args()

    ev = json.loads(args.eval_json.read_text(encoding="utf-8"))
    anchor_tasks = [
        TLARTask("Anchor_Ma20_MidSup",  M_cr=2.00, R_cr_km=6500.0, m_pay_kg=32000.0, TOFL_max_m=3000.0),
        TLARTask("Anchor_Ma35_HighSup", M_cr=3.50, R_cr_km=7000.0, m_pay_kg=25000.0, TOFL_max_m=3300.0),
    ]
    reports = []
    for tk in anchor_tasks:
        rep = verify_full_mission_rcaide(ev, tk)
        reports.append(rep)
        cmp_d = rep.get("comparison") or {}
        print(
            f"[RCAIDE VERIFY] {tk.task_id}: status={rep['status']} | "
            f"fuel_fast={cmp_d.get('fuel_fast_kg')} vs rcaide={cmp_d.get('fuel_rcaide_kg')} kg "
            f"({cmp_d.get('fuel_diff_pct')}%) | TOFL_fast={cmp_d.get('tofl_fast_m')} vs "
            f"rcaide={cmp_d.get('tofl_rcaide_balanced_m')} m",
            flush=True,
        )

    out_doc = dict(
        schema="broad_speed_v52_task14_bundle_v1",
        generated_at=now_iso(),
        source_eval_json=str(args.eval_json),
        verifications=reports,
    )
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    print(f"[TASK 1.4 SAVED] {args.out_json}", flush=True)


if __name__ == "__main__":
    main()
