"""Mandatory unit tests for BroadSpeed-P3 (Issue #34).

Verifies:
  01. Frozen Phase 2 winner checkpoint SHA-256 matches exact locked digest
  02. Tampered checkpoint is strictly rejected
  03. 4 official P3 tasks satisfy q_cr = 25 kPa and zero overlap with P2 train_48/val_12
  04. L0_FAIL never invokes Gmsh/SU2 and is separated from physical infeasibility
  05. MESH_FAIL / CFD_DIVERGED set numerical_failure=True without polluting g1..g3
  06. Single-flight deduplication ensures concurrent identical designs invoke SU2 only once
  07. MSCA_v2_FrozenWinner & Standard_cEI share identical CandidateMenu18D & atoms
  08. Zero hardcoded filesystem paths in all msca_p3/**/*.py
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
V52_DIR = HERE.parent
PKG_PARENT = V52_DIR.parent
P2_DIR = V52_DIR / "msca_p2"
for _p in (str(HERE), str(PKG_PARENT), str(P2_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52 import su2_dual_regime_verify as su2v
from broad_speed_v52.evaluator.l0_gate import evaluate_l0_gate
from broad_speed_env import encode_task_phys10d, x_to_u
from gp_utils_p2 import CandidateMenu18D, compute_analytical_atoms
from baselines_p2 import MSCAv2Policy, StandardCEIPolicy
from p3_common import (
    EXPECTED_FROZEN_SHA256,
    FROZEN_CKPT_PATH,
    SingleFlightSU2Evaluator,
    build_p3_result_from_eval,
    make_p3_mach_grid,
    official_p3_tasks,
    verify_frozen_checkpoint,
)


class _MockRunner:
    def __init__(self, status: str = "OK", sleep_s: float = 0.0):
        self.lc_airframe = 0.35
        self.status = status
        self.sleep_s = sleep_s
        self.calls = 0
        self._lock = threading.Lock()

    def evaluate_design(self, design, design_id="d", mach_grid=(), skip_l0_if_passed=None):
        with self._lock:
            self.calls += 1
        if self.sleep_s > 0:
            time.sleep(self.sleep_s)
        l0 = skip_l0_if_passed if skip_l0_if_passed is not None else evaluate_l0_gate(design)
        if self.status != "OK":
            return dict(
                schema="mock", design_id=design_id, design_key="mockkey", lc_airframe=0.35,
                status=self.status, n_cases_total=0, n_cases_ok=0, l0=l0.to_dict(),
                mesh=None, cases=[], mach_derivatives={},
                timing=dict(l0_s=l0.elapsed_s, boolean_s=0.1, gmsh_s=0.2, gmsh_core_s=0.8,
                            su2_wall_s=0.0, su2_core_s=0.0, total_wall_s=0.3, cache_hits=0, new_su2_runs=0),
            )
        m_cr = mach_grid[-1]["mach"]
        return dict(
            schema="mock", design_id=design_id, design_key="mockkey", lc_airframe=0.35,
            status="OK", n_cases_total=4, n_cases_ok=4, l0=l0.to_dict(), mesh=None,
            cases=[
                dict(mach=0.25, aoa_deg=6.0, status="OK", CL=0.45),
                dict(mach=0.25, aoa_deg=10.0, status="OK", CL=0.72),
                dict(mach=m_cr, aoa_deg=2.0, status="OK", CL=0.08),
                dict(mach=m_cr, aoa_deg=5.0, status="OK", CL=0.20),
            ],
            mach_derivatives={
                "0.25": dict(valid=True, CL0=0.045, CL_alpha_per_deg=0.0675, CMy0=0.0, CMy_alpha_per_deg=-0.01,
                             dCMy_dCL=-0.15, x_ac_m=50.0, CD0_total=0.025, k_induced_total=0.45),
                f"{m_cr:.2f}": dict(valid=True, CL0=0.0, CL_alpha_per_deg=0.04, CMy0=0.005, CMy_alpha_per_deg=-0.012,
                                    dCMy_dCL=-0.30, x_ac_m=55.25, CD0_total=0.018, k_induced_total=0.55),
            },
            timing=dict(l0_s=l0.elapsed_s, boolean_s=0.5, gmsh_s=1.0, gmsh_core_s=4.0,
                        su2_wall_s=2.0, su2_core_s=8.0, total_wall_s=3.5, cache_hits=0, new_su2_runs=4),
        )


class TestMSCAPhase3(unittest.TestCase):
    def test_01_frozen_checkpoint_sha256(self):
        model, meta = verify_frozen_checkpoint()
        self.assertEqual(meta["sha256"], EXPECTED_FROZEN_SHA256)
        self.assertEqual(meta["n_params"], 7371)
        self.assertEqual(meta["winner_arm_name"], "MSCA_v2_Anneal_K0")
        self.assertEqual(meta["adapt_steps"], 0)
        self.assertTrue(meta["config"]["use_anneal"])
        self.assertEqual(meta["config"]["tau_mode"], "phys10d")
        self.assertEqual(meta["config"]["constraint_mode"], "four_class")

    def test_02_frozen_rejection_on_tamper(self):
        with tempfile.TemporaryDirectory() as td:
            tampered = Path(td) / "tampered.pt"
            raw = bytearray(FROZEN_CKPT_PATH.read_bytes())
            raw[-1] ^= 0xFF
            tampered.write_bytes(bytes(raw))
            with self.assertRaises(RuntimeError):
                verify_frozen_checkpoint(tampered)

    def test_03_p3_task_definitions_iso_q(self):
        tasks = official_p3_tasks()
        self.assertEqual(len(tasks), 4)
        p2_splits = json.loads((P2_DIR / "validation" / "p2_task_splits.json").read_text(encoding="utf-8"))
        tr_va_ids = {t["task_id"] for t in p2_splits["train"] + p2_splits["val"]}
        for tk in tasks:
            self.assertNotIn(tk.task_id, tr_va_ids)
            grid = make_p3_mach_grid(tk.M_cr)
            self.assertEqual(len(grid), 2)
            _, p_pa, _ = su2v.isa_atmosphere(grid[1]["altitude_m"])
            q_pa = 0.5 * 1.4 * p_pa * tk.M_cr * tk.M_cr
            self.assertLess(abs(q_pa - 25000.0) / 25000.0, 0.005)

    def test_04_l0_fail_zero_su2_cost(self):
        # Deliberately violate sweep_out <= sweep_in - 4.0
        bad = af.Design18D(sweep_in_deg=66.0, sweep_out_deg=64.0)
        mock = _MockRunner()
        with tempfile.TemporaryDirectory() as td:
            evr = SingleFlightSU2Evaluator(mock, Path(td) / "ledger.jsonl", Path(td) / "recs")
            y, g4, v, info, _ = evr.evaluate_design_on_task(bad, official_p3_tasks()[1], "MSCA", 6)
            self.assertEqual(mock.calls, 0)
            self.assertEqual(info["status"], "L0_FAIL")
            self.assertFalse(info["l0_passed"])
            self.assertFalse(info["numerical_failure"])
            self.assertFalse(info["is_feasible"])
            self.assertTrue(math.isnan(y))
            self.assertTrue(all(math.isnan(g4[i]) for i in range(3)))
            self.assertGreater(g4[3], 0.0)

    def test_05_mesh_fail_vs_physical_infeasible(self):
        base = af.Design18D()
        l0 = evaluate_l0_gate(base)
        self.assertTrue(l0.passed)
        for tag in ("MESH_FAIL", "CFD_DIVERGED", "CFD_UNCONVERGED"):
            ev = dict(status=tag, l0=l0.to_dict(), n_cases_total=0, n_cases_ok=0, timing={})
            y, g4, v, info = build_p3_result_from_eval(ev, official_p3_tasks()[1])
            self.assertEqual(info["status"], tag)
            self.assertTrue(info["l0_passed"])
            self.assertTrue(info["numerical_failure"])
            self.assertFalse(info["is_feasible"])
            self.assertTrue(math.isnan(y))
            self.assertTrue(all(math.isnan(g4[i]) for i in range(3)))
            self.assertGreaterEqual(v, 1.0)

    def test_06_single_flight_cache_and_resume(self):
        base = af.Design18D()
        mock = _MockRunner(status="OK", sleep_s=0.15)
        tk = official_p3_tasks()[1]
        with tempfile.TemporaryDirectory() as td:
            evr = SingleFlightSU2Evaluator(mock, Path(td) / "ledger.jsonl", Path(td) / "recs")
            with ThreadPoolExecutor(max_workers=4) as ex:
                futs = [ex.submit(evr.evaluate_design_on_task, base, tk, f"arm{i}", 0) for i in range(4)]
                outs = [f.result() for f in futs]
            # Strictly only ONE underlying SU2 execution across 4 concurrent arms!
            self.assertEqual(mock.calls, 1)
            reused = sum(1 for o in outs if o[3]["cache_hits"] == 4)
            self.assertEqual(reused, 3)

    def test_07_msca_p3_policy_determinism(self):
        model, meta = verify_frozen_checkpoint()
        tk = official_p3_tasks()[1]
        tau = encode_task_phys10d(tk)
        base_u = x_to_u(af.Design18D().to_vector())
        rng = np.random.default_rng(7)
        U_obs = np.clip(base_u[None, :] + rng.normal(0, 0.05, size=(6, 18)), 0.0, 1.0)
        G4_obs = rng.normal(-0.02, 0.15, size=(6, 4))
        V_obs = np.maximum(0.0, np.max(G4_obs, axis=1))
        Y_obs = np.where(V_obs <= 0.0, 390000.0 + 10000.0 * rng.random(6), np.nan)
        menu = CandidateMenu18D(seed=601).generate(U_obs, Y_obs, V_obs, step=6, budget=40)

        p1 = MSCAv2Policy(model=model, adapt_steps=meta["adapt_steps"], fit_hypers=False, seed=601)
        p2 = MSCAv2Policy(model=model, adapt_steps=meta["adapt_steps"], fit_hypers=False, seed=601)
        u1, m1 = p1.select(U_obs, Y_obs, G4_obs, V_obs, menu, tau, step=6, budget=40)
        u2, m2 = p2.select(U_obs, Y_obs, G4_obs, V_obs, menu, tau, step=6, budget=40)
        np.testing.assert_array_equal(u1, u2)
        self.assertEqual(m1["selected_idx"], m2["selected_idx"])
        # Also verify StandardCEIPolicy runs cleanly on the exact same atoms/menu
        p_cei = StandardCEIPolicy(fit_hypers=False)
        uc, mc = p_cei.select(U_obs, Y_obs, G4_obs, V_obs, menu, tau, step=6, budget=40)
        self.assertEqual(uc.shape, (18,))
        self.assertIn("selected_idx", mc)

    def test_08_zero_hardcoded_paths(self):
        bad_pat = re.compile(r"([A-Za-z]:\\|D:/RCAIDE|C:/Users|/home/[a-zA-Z0-9_]+)")
        for pyf in sorted(HERE.rglob("*.py")):
            if pyf.name == Path(__file__).name:
                continue
            txt = pyf.read_text(encoding="utf-8")
            m = bad_pat.search(txt)
            self.assertIsNone(m, f"Hardcoded path in {pyf.name}: {m.group(0) if m else ''}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
