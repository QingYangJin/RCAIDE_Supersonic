# -*- coding: utf-8 -*-
"""Stage 0.3: RCAIDE 1.5.0 Complete 9-Segment Mission Verification for Concorde-MDO v2 (Issue #37).

Adapts `concorde_mdo_22d/rcaide_concorde_verify.py` (strictly read-only!) for 20D fixed-root Concorde
designs (`ConcordeDesign20D`) with dynamic cruise pressure `q_cr_kpa` and explicit cruise trim drag `dCD_trim_cr`.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"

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
from concorde_mdo_22d.rcaide_concorde_verify import (
    ConcordePrescribedWeights,
    ConcordeSU2Aerodynamics,
    ConcordeVCEEnergy,
    _build_concorde_9seg_mission,
)
from concorde_mdo_22d.su2_concorde_runner import now_iso
from concorde_airframe_v2 import ConcordeDesign19D, Z_WING_ROOT_FIXED, compute_concorde_v2_planform
from mission_concorde_5d import (
    ConcordeV2TLARTask,
    G0,
    concorde_v2_oew_and_cg,
    evaluate_concorde_v2_mission,
)


class ConcordeV2SU2Aerodynamics(ConcordeSU2Aerodynamics):
    """Extends ConcordeSU2Aerodynamics with explicit cruise trim drag increment dCD_trim_cr."""

    def __defaults__(self):
        super().__defaults__()
        self.dcd_trim_cr = 0.0

    def evaluate(self, state, vehicle):
        res = super().evaluate(state, vehicle)
        cond = state.state.conditions if hasattr(state, "state") else state.conditions
        mach = np.asarray(cond.freestream.mach_number[:, 0], dtype=float)
        if self.dcd_trim_cr > 0.0:
            cd_tot = np.asarray(cond.aerodynamics.coefficients.drag.total[:, 0], dtype=float)
            sup_w = np.clip((mach - 1.05) / 0.25, 0.0, 1.0)
            cd_tot = cd_tot + sup_w * float(self.dcd_trim_cr)
            cond.aerodynamics.coefficients.drag.total = cd_tot.reshape(len(mach), 1)
            res.CD = cd_tot
        return res


def _build_rcaide_v2_vehicle(
    d20: ConcordeDesign19D,
    pf: dict[str, Any],
    design_id: str,
    mtow_kg: float,
    oew_kg: float,
    m_pay_kg: float,
    x_cg_zfw_m: float,
) -> RCAIDE.Vehicle:
    vehicle = RCAIDE.Vehicle()
    vehicle.tag = f"ConcordeV2_{design_id}"
    vehicle.mass_properties.max_takeoff = float(mtow_kg)
    vehicle.mass_properties.takeoff = float(mtow_kg)
    vehicle.mass_properties.operating_empty = float(oew_kg)
    vehicle.mass_properties.max_fuel = float(pf["usable_fuel_kg"])
    vehicle.mass_properties.cargo = float(m_pay_kg)
    vehicle.mass_properties.payload = float(m_pay_kg)
    vehicle.mass_properties.max_payload = float(m_pay_kg)
    vehicle.mass_properties.max_zero_fuel = float(oew_kg + m_pay_kg)
    vehicle.mass_properties.center_of_gravity = [[float(x_cg_zfw_m), 0.0, 0.0]]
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
    wing.sweeps.leading_edge = math.radians(float(d20.sweep_in_deg))
    wing.sweeps.quarter_chord = math.radians(float(d20.sweep_mid_deg))
    wing.dihedral = math.radians(-2.5)
    wing.twists.root = math.radians(0.8)
    wing.twists.tip = math.radians(0.8 + float(d20.twist_washout_deg))
    wing.aspect_ratio = float(pf["AR"])
    wing.thickness_to_chord = float(d20.tc_root)
    wing.origin = [[float(pf["x_root_m"]), 0.0, Z_WING_ROOT_FIXED]]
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


def verify_concorde_v2_mission_rcaide(
    eval_record: dict[str, Any],
    task: ConcordeV2TLARTask,
    design_override: ConcordeDesign19D | None = None,
    close_mtow: bool = True,
) -> dict[str, Any]:
    """Run complete 9-segment RCAIDE 1.5.0 mission verification on a Concorde-MDO v2 design."""
    t0 = time.perf_counter()
    l0d = eval_record.get("l0") or {}
    if design_override is not None:
        d20 = design_override
    elif "design_19d" in l0d:
        d20 = ConcordeDesign19D.from_dict_compat(l0d["design_19d"])
    else:
        d20 = ConcordeDesign19D.from_dict_compat(l0d["design_20d"])
    pf = compute_concorde_v2_planform(d20)
    gm = eval_record.get("l0", {}).get("geometry_metrics") or {}
    if "manifold_full_surface_area_m2" in gm:
        pf["manifold_full_surface_area_m2"] = float(gm["manifold_full_surface_area_m2"])

    fast_res = evaluate_concorde_v2_mission(eval_record, task, design_override=d20).to_dict()
    if fast_res["status"] != "OK" or fast_res["MTOW_kg"] is None:
        return dict(schema="concorde_v2_rcaide_9seg_v1", status="SKIPPED_UPSTREAM", fast_model=fast_res)

    mtow_est = float(fast_res["MTOW_kg"])
    H_cr = float(fast_res["H_cr_m"])
    T_cr_isa, _, _ = su2v.isa_atmosphere(H_cr)
    T_cr = T_cr_isa + task.shift.isa_delta_k * 0.35

    n_iters = 5 if close_mtow else 1
    results = None
    oew_kg = float(fast_res["OEW_kg"])
    x_cg_zfw = float(fast_res["x_cg_zfw_m"])
    closure_hist = []

    # Minimal adapter so ConcordeSU2Aerodynamics can read sweep/BPR/TW from d20
    pf_adapt = dict(pf, x_cg_zfw_m=x_cg_zfw)
    for it in range(n_iters):
        oew_kg, x_cg_zfw, _ = concorde_v2_oew_and_cg(d20, pf, mtow_est, task.m_pay_kg, task.M_cr, T_cr)
        pf_adapt["x_cg_zfw_m"] = x_cg_zfw
        t_sl_N = float(d20.TW_sl_reheat) * mtow_est * G0
        veh = _build_rcaide_v2_vehicle(d20, pf_adapt, eval_record.get("design_id", "C_TRUE_000"), mtow_est, oew_kg, task.m_pay_kg, x_cg_zfw)

        analyses = RCAIDE.Framework.Analyses.Vehicle()
        analyses.vehicle = veh
        analyses.append(RCAIDE.Framework.Analyses.Geometry.Geometry())
        analyses.append(ConcordePrescribedWeights())

        aero = ConcordeV2SU2Aerodynamics()
        aero.load_from_eval_record(eval_record, d20, pf_adapt)
        aero.dcd_trim_cr = float(fast_res.get("dCD_trim_cr") or 0.0)
        analyses.append(aero)

        energy = ConcordeVCEEnergy()
        energy.t_sl_total_N = float(t_sl_N)
        energy.bpr_cycle = float(d20.BPR_cycle)
        energy.isa_delta_k = float(task.shift.isa_delta_k)
        energy.tsfc_mult = float(task.shift.tsfc_mult)
        analyses.append(energy)

        analyses.append(RCAIDE.Framework.Analyses.Planets.Earth())
        analyses.append(RCAIDE.Framework.Analyses.Atmospheric.US_Standard_1976())

        mission = _build_concorde_9seg_mission(analyses, task, fast_res)
        results = mission.evaluate()

        segs = results.segments
        m_start = float(segs["takeoff_roll"].conditions.weights.vehicle.mass[0, 0])
        m_end_land = float(segs["landing_roll"].conditions.weights.vehicle.mass[-1, 0])
        m_fuel_rcaide = max(0.0, m_start - m_end_land)
        # Include 5% contingency reserve margin consistent with fast model
        mtow_new = oew_kg + float(task.m_pay_kg) + m_fuel_rcaide * 1.01
        res_pct = (mtow_new - mtow_est) / max(mtow_est, 1.0) * 100.0
        closure_hist.append(dict(iter=it + 1, mtow_in=round(mtow_est, 1), mtow_out=round(mtow_new, 1), fuel_total=round(m_fuel_rcaide, 1), resid_pct=round(res_pct, 3)))
        mtow_est = 0.7 * mtow_new + 0.3 * mtow_est
        if abs(res_pct) < 0.25:
            break

    # Extract trajectory & segment summary
    seg_summaries = []
    traj_r, traj_h, traj_m, traj_w, traj_ld = [], [], [], [], []
    r_offset = 0.0
    for sname, seg in results.segments.items():
        c = seg.conditions
        r_seg = np.asarray(c.frames.inertial.aircraft_range[:, 0], dtype=float) / 1000.0
        r_seg = r_seg - r_seg[0] + r_offset
        r_offset = float(r_seg[-1])
        h_seg = np.asarray(c.freestream.altitude[:, 0], dtype=float) / 1000.0
        m_seg = np.asarray(c.freestream.mach_number[:, 0], dtype=float)
        w_seg = np.asarray(c.weights.vehicle.mass[:, 0], dtype=float)
        cl_seg = np.asarray(c.aerodynamics.coefficients.lift.total[:, 0], dtype=float)
        cd_seg = np.asarray(c.aerodynamics.coefficients.drag.total[:, 0], dtype=float)
        ld_seg = cl_seg / np.maximum(cd_seg, 1e-4)

        traj_r.extend([round(float(x), 2) for x in r_seg])
        traj_h.extend([round(float(x), 3) for x in h_seg])
        traj_m.extend([round(float(x), 3) for x in m_seg])
        traj_w.extend([round(float(x), 1) for x in w_seg])
        traj_ld.extend([round(float(x), 3) for x in ld_seg])

        seg_summaries.append(dict(
            segment=sname,
            range_km=round(float(r_seg[-1] - r_seg[0]), 1),
            alt_start_km=round(float(h_seg[0]), 2),
            alt_end_km=round(float(h_seg[-1]), 2),
            mach_end=round(float(m_seg[-1]), 3),
            fuel_used_kg=round(float(w_seg[0] - w_seg[-1]), 1),
            mean_LD=round(float(np.mean(ld_seg)), 3),
        ))

    m_start = float(results.segments["takeoff_roll"].conditions.weights.vehicle.mass[0, 0])
    m_pre_alt = float(results.segments["supersonic_descent"].conditions.weights.vehicle.mass[-1, 0])
    m_end = float(results.segments["landing_roll"].conditions.weights.vehicle.mass[-1, 0])
    rc_fuel_burn = max(0.0, m_start - m_pre_alt)
    rc_fuel_total = max(0.0, m_start - m_end)
    cr_ld = float(np.mean([
        cl / max(cd, 1e-4) for cl, cd in zip(
            results.segments["supersonic_cruise"].conditions.aerodynamics.coefficients.lift.total[:, 0],
            results.segments["supersonic_cruise"].conditions.aerodynamics.coefficients.drag.total[:, 0],
        )
    ]))

    mtow_diff_pct = round((mtow_est - float(fast_res["MTOW_kg"])) / max(float(fast_res["MTOW_kg"]), 1.0) * 100.0, 3)
    fuel_diff_pct = round((rc_fuel_burn - float(fast_res["fuel_burn_kg"])) / max(float(fast_res["fuel_burn_kg"]), 1.0) * 100.0, 3)

    return dict(
        schema="concorde_v2_rcaide_9seg_v1",
        generated_at=now_iso(),
        design_id=eval_record.get("design_id", "C_TRUE_000"),
        task=task.to_dict(),
        status="OK",
        elapsed_s=round(time.perf_counter() - t0, 2),
        fast_model=dict(
            MTOW_kg=fast_res["MTOW_kg"], OEW_kg=fast_res["OEW_kg"],
            fuel_burn_kg=fast_res["fuel_burn_kg"], fuel_total_kg=fast_res["fuel_total_kg"],
            LD_cr=fast_res["LD_cr"], dCD_trim_cr=fast_res["dCD_trim_cr"],
            boom_dp_max_pa=fast_res["boom_dp_max_pa"],
        ),
        rcaide_mission=dict(
            MTOW_kg=round(float(mtow_est), 1),
            OEW_kg=round(float(oew_kg), 1),
            fuel_burn_kg=round(float(rc_fuel_burn), 1),
            fuel_total_kg=round(float(rc_fuel_total), 1),
            cruise_LD=round(float(cr_ld), 3),
            total_range_km=round(float(r_offset), 1),
            n_segments=len(seg_summaries),
            segments=seg_summaries,
            closure_history=closure_hist,
        ),
        comparison=dict(
            mtow_diff_pct=mtow_diff_pct,
            fuel_burn_diff_pct=fuel_diff_pct,
            ld_diff_pct=round((cr_ld - float(fast_res["LD_cr"])) / max(float(fast_res["LD_cr"]), 0.1) * 100.0, 3),
        ),
        trajectory=dict(range_km=traj_r, altitude_km=traj_h, mach=traj_m, mass_kg=traj_w, LD=traj_ld),
    )
