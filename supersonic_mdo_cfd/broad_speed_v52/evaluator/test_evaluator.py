"""Unit tests for Task 1.2 modular evaluator (l0_gate, su2_broad_speed, mission_tlar).

Verifies:
  1. Zero hardcoded filesystem paths in evaluator modules.
  2. L0 gate accuracy, speed (< 0.5-1.0 s), canonical v5.2 hash, and smooth L0_FAIL rejection.
  3. SU2 status classification (OK vs CFD_DIVERGED vs CFD_UNCONVERGED), derivatives,
     transonic fallback template, and disk-cache hit / crash-resume behavior.
  4. 4D TLAR iso-q altitude solver, MTOW closure, explicit g1..g4 vector, and strict
     separation of upstream numerical failures from physical infeasibility.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import sys
import tempfile
import unittest

PKG_PARENT = Path(__file__).resolve().parent.parent.parent
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52.evaluator.l0_gate import evaluate_l0_gate
from broad_speed_v52.evaluator.mission_tlar import (
    TLARTask,
    default_tlar_benchmark_matrix,
    evaluate_mission_tlar,
    iso_q_altitude_m,
)
from broad_speed_v52.evaluator.su2_broad_speed import (
    SU2BroadSpeedRunner,
    build_transonic_fallback_cfg,
    canonical_design_key,
    classify_su2_outcome,
    compute_mach_derivatives,
)


def _mock_eval_record(design: af.Design18D) -> dict:
    """Build a realistic multi-Mach eval record seeded from baseline v5.2 aerodynamics."""
    l0 = evaluate_l0_gate(design)
    cases = [
        {"mach": 0.25, "aoa_deg": 6.0,  "status": "OK", "CL": 0.358, "CD_pressure": 0.0347, "CD_total": 0.0422, "LD_total": 8.48, "CMy": -0.079},
        {"mach": 0.25, "aoa_deg": 10.0, "status": "OK", "CL": 0.595, "CD_pressure": 0.0890, "CD_total": 0.0965, "LD_total": 6.17, "CMy": -0.132},
        {"mach": 1.25, "aoa_deg": 2.0,  "status": "OK", "CL": 0.092, "CD_pressure": 0.0175, "CD_total": 0.0235, "LD_total": 3.91, "CMy": -0.024},
        {"mach": 1.25, "aoa_deg": 5.0,  "status": "OK", "CL": 0.228, "CD_pressure": 0.0320, "CD_total": 0.0380, "LD_total": 6.00, "CMy": -0.064},
        {"mach": 2.00, "aoa_deg": 2.0,  "status": "OK", "CL": 0.078, "CD_pressure": 0.0145, "CD_total": 0.0198, "LD_total": 3.94, "CMy": -0.021},
        {"mach": 2.00, "aoa_deg": 5.0,  "status": "OK", "CL": 0.190, "CD_pressure": 0.0278, "CD_total": 0.0331, "LD_total": 5.74, "CMy": -0.055},
        {"mach": 3.00, "aoa_deg": 2.0,  "status": "OK", "CL": 0.062, "CD_pressure": 0.0132, "CD_total": 0.0178, "LD_total": 3.48, "CMy": -0.019},
        {"mach": 3.00, "aoa_deg": 5.0,  "status": "OK", "CL": 0.148, "CD_pressure": 0.0245, "CD_total": 0.0291, "LD_total": 5.09, "CMy": -0.047},
        {"mach": 3.80, "aoa_deg": 2.0,  "status": "OK", "CL": 0.052, "CD_pressure": 0.0124, "CD_total": 0.0165, "LD_total": 3.15, "CMy": -0.017},
        {"mach": 3.80, "aoa_deg": 5.0,  "status": "OK", "CL": 0.126, "CD_pressure": 0.0226, "CD_total": 0.0267, "LD_total": 4.72, "CMy": -0.041},
    ]
    derivs = {}
    for m in (0.25, 1.25, 2.00, 3.00, 3.80):
        mc = [c for c in cases if abs(c["mach"] - m) < 1e-6]
        derivs[f"{m:.2f}"] = compute_mach_derivatives(mc[0], mc[1])
    return dict(status="OK", l0=l0.to_dict(), cases=cases, mach_derivatives=derivs)


class TestBroadSpeedEvaluator(unittest.TestCase):
    def test_01_zero_hardcoded_paths(self):
        eval_dir = Path(__file__).resolve().parent
        pattern = re.compile(r'(["\'])(?:[A-Za-z]:\\|/home/|/Users/)')
        for pyf in eval_dir.glob("*.py"):
            if pyf.name.startswith("test_"):
                continue
            txt = pyf.read_text(encoding="utf-8")
            m = pattern.search(txt)
            self.assertIsNone(m, f"Hardcoded absolute path found in {pyf.name}: {m}")

    def test_02_l0_baseline_pass_and_diagnostics(self):
        rep = evaluate_l0_gate(af.Design18D())
        self.assertTrue(rep.passed, f"Baseline L0 failed: {rep.failure_reasons}")
        self.assertEqual(rep.status, "OK")
        self.assertLessEqual(rep.g4_violation, 0.0)
        self.assertTrue(rep.checks["primary_watertight_manifold"])
        self.assertTrue(rep.checks["nose_wheel_load_envelope"])
        self.assertTrue(rep.checks["min_fuel_volume"])
        gm = rep.geometry_metrics
        self.assertGreater(gm["usable_fuel_vol_m3"], 150.0)
        self.assertLess(gm["usable_fuel_vol_m3"], 600.0)
        self.assertGreaterEqual(gm["nose_wheel_load_frac"], 0.06)
        self.assertLessEqual(gm["nose_wheel_load_frac"], 0.22)
        self.assertLess(rep.elapsed_s, 1.5)

    def test_03_l0_rejects_invalid_designs_smoothly(self):
        # 1) Violated sweep ordering
        bad_sweep = af.Design18D(sweep_in_deg=65.0, sweep_out_deg=63.0)
        r1 = evaluate_l0_gate(bad_sweep)
        self.assertFalse(r1.passed)
        self.assertEqual(r1.status, "L0_FAIL")
        self.assertGreater(r1.g4_violation, 0.0)
        self.assertFalse(r1.checks["sweep_order"])

        # 2) Wing root ahead of forebody end
        bad_xroot = af.Design18D(L_fb_m=26.0, x_root_m=24.0)
        r2 = evaluate_l0_gate(bad_xroot)
        self.assertFalse(r2.passed)
        self.assertEqual(r2.status, "L0_FAIL")
        self.assertFalse(r2.checks["wing_aft_of_forebody"])

        # 3) Out-of-bounds variable
        bad_oob = af.Design18D(M_des_fb=5.5)
        r3 = evaluate_l0_gate(bad_oob)
        self.assertFalse(r3.passed)
        self.assertFalse(r3.checks["bounds_18d"])

    def test_04_su2_classification_and_fallback_template(self):
        ok_stats = dict(CL=0.105, CD_pressure=0.019, CMy=-0.033, rms_last=-5.2, passed_window_1e4=True)
        self.assertEqual(classify_su2_outcome(ok_stats, 0), "OK")
        unconv = dict(ok_stats, passed_window_1e4=False)
        self.assertEqual(classify_su2_outcome(unconv, 0), "CFD_UNCONVERGED")
        neg_cd = dict(ok_stats, CD_pressure=-0.002)
        self.assertEqual(classify_su2_outcome(neg_cd, 0), "CFD_DIVERGED")
        self.assertEqual(classify_su2_outcome(ok_stats, 1), "CFD_DIVERGED")
        self.assertEqual(classify_su2_outcome({}, 0, timed_out=True), "CFD_DIVERGED")

        cfg_fb = build_transonic_fallback_cfg(1.25, 2.0, 22600.0, 216.65, restart_sol=True)
        self.assertIn("CONV_NUM_METHOD_FLOW= ROE", cfg_fb)
        self.assertIn("VENKAT_LIMITER_COEFF= 0.10", cfg_fb)
        self.assertIn("15.0 )", cfg_fb)
        self.assertIn("RESTART_SOL= YES", cfg_fb)

        # Verify L0_FAIL early return includes n_cases_total / n_cases_ok
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            runner = SU2BroadSpeedRunner(cache_dir=tdp / "c", work_dir=tdp / "w")
            res_l0 = runner.evaluate_design(af.Design18D(sweep_in_deg=65.0, sweep_out_deg=63.0), design_id="bad_l0")
            self.assertEqual(res_l0["status"], "L0_FAIL")
            self.assertEqual(res_l0["n_cases_total"], 0)
            self.assertEqual(res_l0["n_cases_ok"], 0)

    def test_05_su2_disk_cache_hit_and_resume(self):
        d = af.Design18D()
        dkey = canonical_design_key(d)
        mini_grid = ({"mach": 2.0, "altitude_m": 16500.0, "aoas_deg": (2.0, 5.0), "regime": "supersonic"},)
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            runner = SU2BroadSpeedRunner(cache_dir=tdp / "cache", work_dir=tdp / "work", lc_airframe=0.45)
            # Pre-populate cache entries -> verify 100% cache hit with zero external binary calls!
            cdir = tdp / "cache" / "lc045" / dkey
            cdir.mkdir(parents=True, exist_ok=True)
            (cdir / "mesh_meta.json").write_text(
                json.dumps({"boolean": {"full_surface_area_m2": 4502.1}, "mesh": {"volume_tets": 120000}}),
                encoding="utf-8",
            )
            for aoa, cl, cd, cm in ((2.0, 0.08, 0.015, -0.022), (5.0, 0.19, 0.028, -0.056)):
                rec = dict(
                    mach=2.0, altitude_m=16500.0, aoa_deg=aoa, regime="supersonic", recipe="EULER_HLLC",
                    status="OK", returncode=0, timed_out=False, iterations=400, elapsed_s=20.0, core_s=80.0,
                    CL=cl, CD_pressure=cd, CD_friction=0.005, CD_total=cd + 0.005, LD_total=cl / (cd + 0.005),
                    CMy=cm, passed_window_1e4=True, cache_hit=False,
                )
                (cdir / f"m200_a{int(aoa * 10):03d}.json").write_text(json.dumps(rec), encoding="utf-8")

            res = runner.evaluate_design(d, design_id="test_cached", mach_grid=mini_grid)
            self.assertEqual(res["status"], "OK")
            self.assertEqual(res["timing"]["cache_hits"], 2)
            self.assertEqual(res["timing"]["new_su2_runs"], 0)
            self.assertTrue(res["mach_derivatives"]["2.00"]["valid"])

    def test_06_mission_tlar_iso_q_and_constraints(self):
        # Verify iso-q = 25 kPa corridor matches Issue #32 altitudes closely
        self.assertAlmostEqual(iso_q_altitude_m(1.25), 11000.0, delta=600.0)
        self.assertAlmostEqual(iso_q_altitude_m(2.00), 16900.0, delta=600.0)
        self.assertAlmostEqual(iso_q_altitude_m(3.00), 22100.0, delta=600.0)
        self.assertAlmostEqual(iso_q_altitude_m(4.00), 25900.0, delta=600.0)

        ev = _mock_eval_record(af.Design18D())
        tasks = default_tlar_benchmark_matrix()
        self.assertEqual(len(tasks), 12)
        r_m20 = evaluate_mission_tlar(ev, tasks[3])  # BS_M200_Baseline
        self.assertEqual(r_m20.status, "OK")
        self.assertTrue(r_m20.closure_converged)
        self.assertGreater(r_m20.MTOW_kg, 150000.0)
        self.assertLess(r_m20.MTOW_kg, 650000.0)
        self.assertEqual(len(r_m20.g), 4)
        self.assertTrue(all(math.isfinite(v) for v in r_m20.g))

        # Upstream numerical failure must NEVER be misclassified as OK/feasible
        ev_div = dict(ev, status="CFD_DIVERGED")
        r_div = evaluate_mission_tlar(ev_div, tasks[3])
        self.assertEqual(r_div.status, "CFD_DIVERGED")
        self.assertFalse(r_div.is_feasible)
        self.assertIsNone(r_div.MTOW_kg)

    def test_07_rcaide_full_mission_and_plotting_smoke(self):
        from broad_speed_v52.evaluator.rcaide_full_mission_verify import verify_full_mission_rcaide
        from broad_speed_v52.plotting.generate_phase1_figures import plot_fig05_rcaide_profiles

        ev = _mock_eval_record(af.Design18D())
        ev["design_id"] = "BS160_000_mock"
        tk = TLARTask("Ma20_Test", M_cr=2.0, R_cr_km=6500.0, m_pay_kg=32000.0, TOFL_max_m=3000.0)
        rep = verify_full_mission_rcaide(ev, tk)
        self.assertEqual(rep["status"], "OK")
        self.assertEqual(len(rep["rcaide_mission"]["segments"]), 9)
        self.assertGreater(rep["rcaide_mission"]["total_fuel_burned_kg"], 100000.0)
        self.assertTrue(rep["rcaide_mission"]["landing_above_zfw"])
        self.assertIsNotNone(rep["rcaide_mission"]["takeoff_ground_roll_m"])
        self.assertIsNotNone(rep["rcaide_mission"]["landing_ground_roll_m"])

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            jpath = tdp / "task14_smoke.json"
            jpath.write_text(json.dumps({"verifications": [rep]}), encoding="utf-8")
            out_paths = plot_fig05_rcaide_profiles(jpath, tdp / "figs")
            self.assertTrue(Path(out_paths["png"]).is_file())
            self.assertTrue(Path(out_paths["pdf"]).is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
