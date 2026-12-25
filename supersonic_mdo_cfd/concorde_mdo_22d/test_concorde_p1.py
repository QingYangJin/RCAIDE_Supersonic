# -*- coding: utf-8 -*-
"""Stage 0.3: Mandatory Concorde-22D Unit & Physical Monotonicity Test Suite (Issue #36 v1.1).

Verifies:
  1. Bitwise SHA-256 lock on frozen #35 MSCA-v2 core (msca_v2.py & gp_atoms_v2.py — zero edits!).
  2. C_BASE_000 production Concorde geometry metrics & L0 hard gate (< 0.5 s, watertight genus=0).
  3. Anti-piercing hard guards: rejects tc_tip < 0.018, abs_thick_tip < 4.0 cm, sweep_mid > sweep_in - 4 deg,
     and trailing edge exceeding 0.97 * L_f.
  4. V_app strictly computed from MLW (OEW + m_pay + m_fuel_res), NEVER MTOW, and Polhamus vortex lift closure.
  5. Variable-cycle propulsion physical monotonicity: d(T_sup/T_sl)/d(BPR) < 0 AND d(CD_nacelle)/d(BPR) > 0.
  6. Ultra-thin supersonic wing structural weight monotonicity: d(W_wing)/d(tc_root) < 0 AND d(W_wing)/d(half_span) > 0.
  7. 3 Hidden Operating Shifts (ISA+15K/1200m, TSFC +8%, CG transfer 4.5% MAC) keep visible 4D tau identical
     while physically tightening g3/g1/g4 respectively.
  8. Upstream numerical failure isolation (L0_FAIL / MESH_FAIL / CFD_DIVERGED never return feasible or finite fuel).
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
from pathlib import Path
import sys
import unittest

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from concorde_airframe_22d import ConcordeDesign22D, compute_concorde_planform
from l0_gate_concorde import evaluate_l0_gate_concorde
from mission_concorde_4d import (
    ConcordeTLARTask,
    SHIFT_CG_HALF,
    SHIFT_HOT_HIGH,
    SHIFT_NOMINAL,
    SHIFT_TSFC_DEG,
    concorde_wing_weight_kg,
    evaluate_concorde_mission,
    polhamus_vortex_cl_increment,
    vce_nacelle_wave_cd,
    vce_thrust_lapse,
)
from msca_v2_frozen import FROZEN_SHA256


def _synthetic_concorde_eval_record(d: ConcordeDesign22D) -> dict:
    """Clean physical mock SU2 eval record matching Concorde aerodynamic polars for fast unit tests."""
    l0 = evaluate_l0_gate_concorde(d, verify_manifold=False)
    pf = compute_concorde_planform(d)
    x_le_mac = pf["x_le_mac_m"]
    mac = pf["mac_m"]
    x_ref = pf["x_ref_mom_m"]
    # Realistic Concorde SU2-calibrated polars: low-speed x_ac ~ 37.8% MAC, supersonic x_ac ~ 52.5% MAC (+14.7% shift!)
    return dict(
        design_id="mock_unit",
        geom_key=d.geom_key(),
        full_key=d.full_key(),
        status="OK",
        l0=l0.to_dict(),
        cases=[],
        mach_derivatives={
            "0.25": dict(
                valid=True, CL0=-0.02, CL_alpha_per_deg=0.0477,
                CMy0=-0.004, CMy_alpha_per_deg=+0.0068, dCMy_dCL=+0.142,
                x_ac_m=x_le_mac + 0.378 * mac, CD0_total=0.0165, k_induced_total=0.22,
            ),
            "0.85": dict(
                valid=True, CL0=-0.01, CL_alpha_per_deg=0.055,
                CMy0=-0.003, CMy_alpha_per_deg=+0.0055, dCMy_dCL=+0.100,
                x_ac_m=x_le_mac + 0.420 * mac, CD0_total=0.0125, k_induced_total=0.20,
            ),
            "1.15": dict(
                valid=True, CL0=0.0, CL_alpha_per_deg=0.053,
                CMy0=-0.004, CMy_alpha_per_deg=+0.0010, dCMy_dCL=+0.019,
                x_ac_m=x_le_mac + 0.501 * mac, CD0_total=0.0250, k_induced_total=0.24,
            ),
            "1.50": dict(
                valid=True, CL0=0.0, CL_alpha_per_deg=0.042,
                CMy0=-0.003, CMy_alpha_per_deg=-0.0004, dCMy_dCL=-0.010,
                x_ac_m=x_le_mac + 0.530 * mac, CD0_total=0.0175, k_induced_total=0.26,
            ),
            "1.95": dict(
                valid=True, CL0=0.0, CL_alpha_per_deg=0.036,
                CMy0=-0.002, CMy_alpha_per_deg=-0.0002, dCMy_dCL=-0.005,
                x_ac_m=x_le_mac + 0.525 * mac, CD0_total=0.0142, k_induced_total=0.31,
            ),
            "2.40": dict(
                valid=True, CL0=0.0, CL_alpha_per_deg=0.029,
                CMy0=-0.002, CMy_alpha_per_deg=0.0000, dCMy_dCL=0.000,
                x_ac_m=x_le_mac + 0.520 * mac, CD0_total=0.0130, k_induced_total=0.36,
            ),
        },
    )


class TestConcordeP1(unittest.TestCase):
    def test_01_frozen_msca_v2_bitwise_sha256(self):
        """Issue #36 v1.1 rule 1: MSCA-v2 core must match #35 @ f9a52525 bitwise with zero modifications."""
        frozen_dir = HERE / "msca_v2_frozen"
        for fn, expected in FROZEN_SHA256.items():
            p = frozen_dir / fn
            self.assertTrue(p.is_file(), f"Missing frozen MSCA-v2 file: {p}")
            actual = hashlib.sha256(p.read_bytes()).hexdigest()
            self.assertEqual(actual, expected, f"Frozen {fn} was modified! {actual} != {expected}")

    def test_02_baseline_concorde_planform_and_l0_speed(self):
        """C_BASE_000 matches production Concorde physical envelope and passes watertight L0 in < 0.5 s."""
        base = ConcordeDesign22D()
        pf = compute_concorde_planform(base)
        self.assertTrue(340.0 <= pf["S_ref_full_m2"] <= 375.0, f"S_ref={pf['S_ref_full_m2']}")
        self.assertTrue(1.70 <= pf["AR"] <= 1.95, f"AR={pf['AR']}")
        self.assertTrue(17.0 <= pf["mac_m"] <= 20.5, f"MAC={pf['mac_m']}")
        self.assertTrue(90000.0 <= pf["usable_fuel_kg"] <= 102000.0, f"fuel={pf['usable_fuel_kg']}")

        rep = evaluate_l0_gate_concorde(base, verify_manifold=True)
        self.assertTrue(rep.passed, f"C_BASE_000 failed L0: {rep.fail_reasons}")
        self.assertLess(rep.elapsed_s, 0.5, f"L0 gate took {rep.elapsed_s}s >= 0.5s")

    def test_03_anti_piercing_and_planform_guards(self):
        """L0 gate strictly rejects thin wingtips (tc_tip<0.018 or <4 cm), invalid sweeps, and aft TE overrun."""
        base = ConcordeDesign22D()
        # 1. tc_tip = 0.022 * 0.55 = 0.0121 < 0.018 -> MUST FAIL
        d_thin = replace(base, tc_root=0.022, tc_tip_ratio=0.55)
        r_thin = evaluate_l0_gate_concorde(d_thin, verify_manifold=False)
        self.assertFalse(r_thin.passed)
        self.assertFalse(r_thin.checks["tc_tip_min_0p018"])

        # 2. sweep_mid > sweep_in - 4 deg -> MUST FAIL
        d_sw = replace(base, sweep_in_deg=66.0, sweep_mid_deg=64.0)
        r_sw = evaluate_l0_gate_concorde(d_sw, verify_manifold=False)
        self.assertFalse(r_sw.passed)
        self.assertFalse(r_sw.checks["sweep_margin"])

        # 3. Trailing edge overrun > 0.97 * L_f -> MUST FAIL
        d_te = replace(base, x_root_frac=0.30, c_root_frac=0.62, sweep_in_deg=80.0, te_sweep_deg=12.0)
        r_te = evaluate_l0_gate_concorde(d_te, verify_manifold=False)
        self.assertFalse(r_te.passed)

    def test_04_vapp_uses_mlw_not_mtow_and_polhamus_vortex_lift(self):
        """V_app MUST be computed strictly at MLW (OEW + m_pay + m_fuel_res) and Polhamus lift boosts delta CL."""
        base = ConcordeDesign22D()
        ev = _synthetic_concorde_eval_record(base)
        task = ConcordeTLARTask("T_Nom", M_cr=2.02, R_cr_km=6200.0, m_pay_kg=13000.0, TOFL_max_m=3550.0)
        res = evaluate_concorde_mission(ev, task)
        self.assertEqual(res.status, "OK")
        self.assertTrue(res.closure_converged)
        self.assertAlmostEqual(res.MLW_kg, res.OEW_kg + task.m_pay_kg + res.fuel_reserve_kg, delta=2.0)
        self.assertLess(res.MLW_kg, res.MTOW_kg * 0.72)
        # Verify V_app uses MLW (would be ~105+ m/s if mistakenly using MTOW!)
        self.assertLess(res.V_app_ms, 86.0, f"V_app={res.V_app_ms} looks like MTOW instead of MLW!")
        # Verify Polhamus vortex lift > 0 and larger for slender delta than high-AR wing
        dv_slender = polhamus_vortex_cl_increment(12.5, ar=1.83, sweep_eff_deg=65.0)
        dv_high_ar = polhamus_vortex_cl_increment(12.5, ar=3.5, sweep_eff_deg=35.0)
        self.assertGreater(dv_slender, 0.08)
        self.assertGreater(dv_slender, dv_high_ar)

    def test_05_vce_propulsion_monotonicity(self):
        """Mandatory v1.1 checks: d(T_sup/T_sl)/dBPR < 0 and d(CD_nacelle)/dBPR > 0."""
        bprs = [0.05, 0.25, 0.60, 1.00, 1.20]
        for mach, alt in ((1.15, 10500.0), (1.50, 13400.0), (2.02, 17282.0), (2.40, 19500.0)):
            lapses = [vce_thrust_lapse(mach, alt, b, reheat=False) for b in bprs]
            for a, b_next in zip(lapses[:-1], lapses[1:]):
                self.assertGreater(a, b_next, f"d(T_sup/T_sl)/dBPR not < 0 at M={mach}: {lapses}")
            cds = [vce_nacelle_wave_cd(mach, b, tw_sl=0.373, s_ref_full_m2=358.25) for b in bprs]
            for a, b_next in zip(cds[:-1], cds[1:]):
                self.assertLess(a, b_next, f"d(CD_nacelle)/dBPR not > 0 at M={mach}: {cds}")

    def test_06_thin_wing_structural_weight_monotonicity(self):
        """Mandatory v1.1 checks: d(W_wing)/d(tc_root) < 0 and d(W_wing)/d(half_span_m) > 0."""
        base = ConcordeDesign22D()
        # 1. Increasing tc_root must strictly decrease wing bending weight (at fixed MTOW)
        tcs = [0.022, 0.030, 0.038, 0.048]
        w_tc = []
        for tc in tcs:
            d_i = replace(base, tc_root=tc)
            w_tc.append(concorde_wing_weight_kg(d_i, compute_concorde_planform(d_i), 185100.0))
        for w0, w1 in zip(w_tc[:-1], w_tc[1:]):
            self.assertGreater(w0, w1, f"d(W_wing)/d(tc_root) not < 0: {w_tc}")

        # 2. Increasing half_span_m must strictly increase wing bending weight
        spans = [10.5, 12.8, 15.5, 18.5]
        w_sp = []
        for sp in spans:
            d_i = replace(base, half_span_m=sp)
            w_sp.append(concorde_wing_weight_kg(d_i, compute_concorde_planform(d_i), 185100.0))
        for w0, w1 in zip(w_sp[:-1], w_sp[1:]):
            self.assertLess(w0, w1, f"d(W_wing)/d(half_span) not > 0: {w_sp}")

    def test_07_hidden_shifts_invisible_in_4d_tau_but_tighten_physics(self):
        """Hidden shifts keep 4D tau bitwise identical while tightening g3 (hot-high), g1 (TSFC+8%), g4 (CG half)."""
        base = ConcordeDesign22D()
        ev = _synthetic_concorde_eval_record(base)
        t_nom = ConcordeTLARTask("T_Nom", 2.02, 6200.0, 13000.0, 3550.0, shift=SHIFT_NOMINAL)
        t_hh = ConcordeTLARTask("T_HH", 2.02, 6200.0, 13000.0, 3550.0, shift=SHIFT_HOT_HIGH)
        t_ts = ConcordeTLARTask("T_TSFC", 2.02, 6200.0, 13000.0, 3550.0, shift=SHIFT_TSFC_DEG)
        t_cg = ConcordeTLARTask("T_CG", 2.02, 6200.0, 13000.0, 3550.0, shift=SHIFT_CG_HALF)

        for tx in (t_hh, t_ts, t_cg):
            np.testing.assert_array_equal(t_nom.to_vector(), tx.to_vector())

        r_nom = evaluate_concorde_mission(ev, t_nom)
        r_hh = evaluate_concorde_mission(ev, t_hh)
        r_ts = evaluate_concorde_mission(ev, t_ts)
        r_cg = evaluate_concorde_mission(ev, t_cg)

        self.assertGreater(r_hh.TOFL_m, r_nom.TOFL_m + 300.0)
        self.assertGreater(r_hh.g[2], r_nom.g[2])
        self.assertGreater(r_ts.fuel_burn_kg, r_nom.fuel_burn_kg * 1.07)
        self.assertGreater(r_ts.details["v_tank"], r_nom.details["v_tank"] + 0.05)
        self.assertGreater(r_cg.SM_cr, r_nom.SM_cr + 0.02)
        self.assertGreater(r_cg.g[3], r_nom.g[3])

    def test_08_numerical_failure_isolation(self):
        """Upstream L0_FAIL / MESH_FAIL / CFD_DIVERGED never return feasible or finite fuel."""
        base = ConcordeDesign22D()
        task = ConcordeTLARTask("T_Fail", 2.02, 6200.0, 13000.0, 3550.0)
        for st in ("L0_FAIL", "MESH_FAIL", "CFD_DIVERGED", "CFD_UNCONVERGED"):
            ev = dict(status=st, l0={"design_22d": base.to_dict()})
            res = evaluate_concorde_mission(ev, task)
            self.assertEqual(res.status, st)
            self.assertFalse(res.is_feasible)
            self.assertIsNone(res.fuel_burn_kg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
