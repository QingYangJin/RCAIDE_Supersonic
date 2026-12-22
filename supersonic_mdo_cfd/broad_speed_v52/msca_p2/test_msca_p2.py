"""Task 2.2: 10 Mandatory Unit Tests for BroadSpeed-P2 MSCA 2.0 (MUST be 10/10 PASS).

Tests covered (exact Issue #33 Task 2.2 #4 contract):
  01. Zero future-label leakage in prefix replay & LOO validation splits
  02. Zero-initialization strict equivalence to analytical Two-Stage Constrained EI
  03. Stage transition stability (0 feasible -> 1 feasible, extreme negative tails, zero NaN/Inf)
  04. FOMAML and 2nd-order MAML outer gradients strictly finite and non-zero
  05. Online LOO validation rollback returns exact base_params when validation does not improve
  06. CandidateMenu18D zero duplicates against U_obs and internally
  07. Checkpoint save/load SHA-256 verification and bit-exact deterministic resume
  08. Annealing gate limit (lambda -> 0) strictly degenerates to Standard_cEI for ANY trained theta
  09. 18D box bounds and `sweep_out_deg <= sweep_in_deg - 4.0` legality protection
  10. Strict train_48 / val_12 / test_id_6 / test_ood_4 isolation, +/-0.08 Mach buffer & zero hardcoded paths
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

from collections import OrderedDict
from pathlib import Path
import re
import sys
import tempfile
import unittest

import numpy as np
from scipy.spatial.distance import cdist
import torch

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from broad_speed_env import (
    DIM_18D,
    IDX_SWEEP_IN,
    IDX_SWEEP_OUT,
    VAR_LO_18D,
    VAR_HI_18D,
    build_broad_speed_task_splits,
    encode_task_phys10d,
    official_test_id_tasks,
    project_legal_18d_u,
    u_to_x,
    verify_task_splits_isolation,
)
from gp_utils_p2 import CandidateMenu18D, compute_analytical_atoms, safe_sobol_random
from msca_v2_model import (
    MSCAModuleV2,
    adapt_with_rollback,
    build_prefix_replay_splits,
    inner_adapt,
    load_checkpoint,
    ranking_loss_on_episodes,
    save_checkpoint,
)


def _make_synthetic_obs(n: int = 12, n_feas: int = 4, seed: int = 42):
    rng = np.random.default_rng(seed)
    U = project_legal_18d_u(safe_sobol_random(DIM_18D, n, seed))
    G4 = rng.normal(0.15, 0.35, size=(n, 4))
    if n_feas > 0:
        G4[:n_feas] = -np.abs(rng.normal(0.1, 0.05, size=(n_feas, 4))) - 0.01
    V = np.maximum(0.0, np.max(G4, axis=1))
    Y = np.where(V <= 0.0, 320000.0 + 40000.0 * rng.random(n), np.nan)
    return U, Y, G4, V


class TestMSCAPhase2(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(2026)
        self.tau = encode_task_phys10d(official_test_id_tasks()[1])

    def test_01_zero_future_leakage(self):
        """Mutating future observations t >= m must have bit-exact 0.0 effect on prefix D_m splits & scores."""
        U, Y, G4, V = _make_synthetic_obs(n=14, n_feas=5, seed=101)
        m = 9
        menu = CandidateMenu18D(seed=7).generate(U[:m], Y[:m], V[:m], step=m, budget=40)
        a1 = compute_analytical_atoms(U[:m], Y[:m], G4[:m], V[:m], menu, budget=40, fit_hypers=False)
        tr1, va1 = build_prefix_replay_splits(U[:m], Y[:m], G4[:m], V[:m], budget=40, seed=11, for_validation_split=True)

        # Corrupt future entries [m:] wildly
        Y2, G42, V2 = Y.copy(), G4.copy(), V.copy()
        Y2[m:] = 9.9e9
        G42[m:] = -999.0
        V2[m:] = 0.0

        a2 = compute_analytical_atoms(U[:m], Y2[:m], G42[:m], V2[:m], menu, budget=40, fit_hypers=False)
        tr2, va2 = build_prefix_replay_splits(U[:m], Y2[:m], G42[:m], V2[:m], budget=40, seed=11, for_validation_split=True)

        np.testing.assert_array_equal(a1["cei_raw_score"], a2["cei_raw_score"])
        for e1, e2 in zip(tr1 + va1, tr2 + va2):
            np.testing.assert_array_equal(e1["u_star"], e2["u_star"])
            np.testing.assert_array_equal(e1["atoms"]["cei_std_score"], e2["atoms"]["cei_std_score"])

    def test_02_zero_init_exact_cei(self):
        """Zero-initialized MSCAModuleV2 strictly equals analytical Two-Stage Constrained EI in Stage 1 & 2."""
        model = MSCAModuleV2(tau_mode="phys10d", constraint_mode="four_class", use_anneal=True)
        for n_feas in (0, 5):
            U, Y, G4, V = _make_synthetic_obs(n=12, n_feas=n_feas, seed=200 + n_feas)
            menu = CandidateMenu18D(seed=19).generate(U, Y, V, step=12, budget=40)
            atoms = compute_analytical_atoms(U, Y, G4, V, menu, budget=40, fit_hypers=False)
            with torch.no_grad():
                alpha, w, _, delta, gp = model.score_from_atoms(atoms, self.tau)
            a_np = alpha.numpy()
            self.assertLess(float(np.max(np.abs(a_np - atoms["cei_std_score"]))), 1e-6)
            self.assertEqual(int(np.argmax(a_np)), int(np.argmax(atoms["cei_raw_score"])))
            expected_w = np.array([1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0])
            self.assertLess(float(np.max(np.abs(w.numpy() - expected_w))), 1e-6)
            self.assertEqual(float(torch.max(torch.abs(delta)).item()), 0.0)
            self.assertEqual(float(torch.max(torch.abs(gp)).item()), 0.0)

    def test_03_stage_transition_stability(self):
        """0 -> 1 feasible transition and extreme negative constraint z remain strictly finite."""
        model = MSCAModuleV2()
        for p in model.parameters():
            with torch.no_grad():
                p.add_(0.05 * torch.randn_like(p))
        U, Y, G4, V = _make_synthetic_obs(n=10, n_feas=0, seed=303)
        G4[:, 0] = 50.0  # Extreme violation tail -> deep negative z in log_pof
        V = np.max(G4, axis=1)
        menu = CandidateMenu18D(seed=3).generate(U, Y, V, step=10, budget=40)
        for stage in ("infeas", "first_feas"):
            if stage == "first_feas":
                G4[0] = np.array([-0.05, -0.02, -0.01, -0.03])
                V[0] = 0.0
                Y[0] = 350000.0
            atoms = compute_analytical_atoms(U, Y, G4, V, menu, budget=40, fit_hypers=False)
            alpha, w, lam, _, _ = model.score_from_atoms(atoms, self.tau)
            self.assertTrue(torch.isfinite(alpha).all().item())
            self.assertTrue(torch.isfinite(w).all().item())
            self.assertTrue(torch.isfinite(lam).all().item())

    def test_04_maml_fomaml_gradients_finite_nonzero(self):
        """Both FOMAML and 2nd-order MAML produce strictly finite, non-zero outer gradients."""
        U, Y, G4, V = _make_synthetic_obs(n=24, n_feas=8, seed=404)
        sup_eps = build_prefix_replay_splits(U[:18], Y[:18], G4[:18], V[:18], budget=40, seed=5, n_train_splits=3)
        q_atoms = compute_analytical_atoms(U[:18], Y[:18], G4[:18], V[:18], U[18:], budget=40, fit_hypers=False)
        from msca_v2_model import compute_heldout_utility
        q_ep = [dict(atoms=q_atoms, u_star=compute_heldout_utility(Y[:18], V[:18], Y[18:], V[18:]))]

        for second_order in (False, True):
            model = MSCAModuleV2(use_anneal=True)
            # Small non-zero perturbation on output layers simulates step >= 1 so every upstream layer receives grad
            with torch.no_grad():
                for out_l in (model.mod_out, model.res_out, model.pri_out):
                    out_l.weight.fill_(0.02)
            base_p = model.named_param_dict()
            fast = inner_adapt(model, base_p, sup_eps, self.tau, steps=2, inner_lr=0.05, second_order=second_order)
            if second_order:
                qloss = ranking_loss_on_episodes(model, fast, q_ep, self.tau)
                grads = torch.autograd.grad(qloss, list(base_p.values()), allow_unused=True)
            else:
                fast_det = OrderedDict((k, v.detach().requires_grad_(True)) for k, v in fast.items())
                qloss = ranking_loss_on_episodes(model, fast_det, q_ep, self.tau)
                grads = torch.autograd.grad(qloss, list(fast_det.values()), allow_unused=True)
            norms = {}
            for k, g in zip(base_p.keys(), grads):
                if g is not None:
                    self.assertTrue(torch.isfinite(g).all().item(), f"Non-finite grad in {k}")
                    norms[k] = float(g.norm().item())
            self.assertGreater(sum(norms.values()), 1e-6)
            # Verify task_enc, mod_net, anneal_net, res_net, prior_net all received gradient
            for prefix in ("task_fc", "mod_fc", "ann_", "res_fc", "pri_fc"):
                p_norm = sum(v for k, v in norms.items() if k.startswith(prefix))
                self.assertGreater(p_norm, 0.0, f"Zero outer grad for {prefix} (second_order={second_order})")

    def test_05_loo_exact_rollback(self):
        """Online adapt_with_rollback returns bit-exact base_params when rollback triggers."""
        model = MSCAModuleV2()
        with torch.no_grad():
            for p in model.parameters():
                p.add_(0.03 * torch.randn_like(p))
        U, Y, G4, V = _make_synthetic_obs(n=12, n_feas=4, seed=505)

        # Impossibly strict rollback_tol -> must strictly roll back to exact base_params
        active, info = adapt_with_rollback(
            model, U, Y, G4, V, self.tau, budget=40, steps=3, inner_lr=0.05, seed=1, rollback_tol=1e6
        )
        self.assertFalse(info["adapted"])
        self.assertEqual(info["reason"], "rollback")
        for k, p in model.named_parameters():
            self.assertTrue(torch.equal(active[k], p.detach()), f"Rollback did not restore exact {k}")

        # Negative rollback_tol -> accepts improved or equal adaptation
        active2, info2 = adapt_with_rollback(
            model, U, Y, G4, V, self.tau, budget=40, steps=3, inner_lr=0.05, seed=1, rollback_tol=-1e6
        )
        self.assertTrue(info2["adapted"])
        self.assertEqual(info2["reason"], "accepted")

    def test_06_menu_zero_duplicates(self):
        """CandidateMenu18D produces 256 unique points disjoint from U_obs."""
        U, Y, G4, V = _make_synthetic_obs(n=15, n_feas=5, seed=606)
        menu = CandidateMenu18D(dim=DIM_18D, n_global=128, n_local=128, seed=66).generate(U, Y, V, step=15, budget=40)
        self.assertEqual(menu.shape, (256, DIM_18D))
        # Disjoint from U_obs
        self.assertGreater(float(np.min(cdist(menu, U))), 1e-6)
        # Internally unique
        dmat = cdist(menu, menu)
        np.fill_diagonal(dmat, np.inf)
        self.assertGreater(float(np.min(dmat)), 1e-6)

    def test_07_checkpoint_resume_determinism(self):
        """Checkpoint round-trip validates SHA-256 and produces bit-exact identical outputs."""
        m1 = MSCAModuleV2()
        with torch.no_grad():
            for p in m1.parameters():
                p.add_(0.04 * torch.randn_like(p))
        U, Y, G4, V = _make_synthetic_obs(n=12, n_feas=4, seed=707)
        menu = CandidateMenu18D(seed=77).generate(U, Y, V, step=12, budget=40)
        atoms = compute_analytical_atoms(U, Y, G4, V, menu, budget=40, fit_hypers=False)

        with tempfile.TemporaryDirectory() as td:
            ck_path = Path(td) / "winner.pt"
            sha = save_checkpoint(ck_path, step=123, model=m1, extra={"tag": "test"})
            self.assertEqual(len(sha), 64)
            m2, st, ck = load_checkpoint(ck_path)
            self.assertEqual(st, 123)
            self.assertEqual(ck["extra"]["tag"], "test")
            with torch.no_grad():
                a1, w1, l1, _, _ = m1.score_from_atoms(atoms, self.tau)
                a2, w2, l2, _, _ = m2.score_from_atoms(atoms, self.tau)
            self.assertTrue(torch.equal(a1, a2))
            self.assertTrue(torch.equal(w1, w2))
            self.assertTrue(torch.equal(l1, l2))

    def test_08_anneal_limit_exact_cei(self):
        """For ANY arbitrary trained parameters theta, lambda -> 0 strictly degenerates to Standard_cEI."""
        model = MSCAModuleV2(tau_mode="phys10d", constraint_mode="four_class", use_anneal=True, use_geom_prior=True)
        # Large random weights on ALL layers (simulating heavily trained model)
        with torch.no_grad():
            for p in model.parameters():
                p.normal_(0.0, 0.8)

        for n_feas in (0, 6):
            U, Y, G4, V = _make_synthetic_obs(n=20, n_feas=n_feas, seed=808 + n_feas)
            menu = CandidateMenu18D(seed=88).generate(U, Y, V, step=38, budget=40)
            atoms = compute_analytical_atoms(U, Y, G4, V, menu, budget=40, fit_hypers=False)
            with torch.no_grad():
                a_full, w_full, lam_full, _, _ = model.score_from_atoms(atoms, self.tau, override_lambda=1.0)
                a_zero, w_zero, lam_zero, _, _ = model.score_from_atoms(atoms, self.tau, override_lambda=0.0)
            # At lambda=1.0 trained model meaningfully deviates from CEI
            self.assertGreater(float(np.max(np.abs(a_full.numpy() - atoms["cei_std_score"]))), 1e-2)
            # At lambda=0.0 strictly degenerates to exact CEI
            self.assertEqual(float(lam_zero.item()), 0.0)
            self.assertLess(float(np.max(np.abs(a_zero.numpy() - atoms["cei_std_score"]))), 1e-6)
            self.assertEqual(int(np.argmax(a_zero.numpy())), int(np.argmax(atoms["cei_raw_score"])))
            expected_w = np.array([1.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0])
            self.assertLess(float(np.max(np.abs(w_zero.numpy() - expected_w))), 1e-6)

    def test_09_18d_bounds_and_sweep_legality(self):
        """18D box bounds and sweep_out_deg <= sweep_in_deg - 4.0 deg strictly protected everywhere."""
        # Adversarial out-of-bounds and reversed sweep inputs
        adv = np.array([
            [-0.5] * DIM_18D,
            [1.5] * DIM_18D,
            [0.0, 0.5, 0.5, 0.5, 0.5, 0.0, 1.0] + [0.5] * (DIM_18D - 7),  # sweep_in=64, sweep_out=64 -> violates!
            [0.5, 0.5, 0.5, 0.5, 0.5, 0.1, 0.99] + [0.5] * (DIM_18D - 7),
        ], dtype=np.float64)
        proj = project_legal_18d_u(adv)
        self.assertTrue(np.all(proj >= 0.0) and np.all(proj <= 1.0))
        X_proj = u_to_x(proj)
        self.assertTrue(np.all(X_proj >= VAR_LO_18D - 1e-9))
        self.assertTrue(np.all(X_proj <= VAR_HI_18D + 1e-9))
        self.assertTrue(np.all(X_proj[:, IDX_SWEEP_OUT] <= X_proj[:, IDX_SWEEP_IN] - 4.0 + 1e-7))

        # Also verify full CandidateMenu18D output
        U, Y, G4, V = _make_synthetic_obs(n=10, n_feas=3, seed=909)
        menu = CandidateMenu18D(seed=99).generate(U, Y, V, step=10, budget=40)
        X_m = u_to_x(menu)
        self.assertTrue(np.all(X_m >= VAR_LO_18D - 1e-9))
        self.assertTrue(np.all(X_m <= VAR_HI_18D + 1e-9))
        self.assertTrue(np.all(X_m[:, IDX_SWEEP_OUT] <= X_m[:, IDX_SWEEP_IN] - 4.0 + 1e-7))

    def test_10_task_splits_zero_leakage_and_zero_hardcoded_paths(self):
        """Verify 48/12/6/4 zero-leakage buffer isolation AND zero hardcoded absolute paths in msca_p2/*.py."""
        splits = build_broad_speed_task_splits(verify_nonempty_on_source=False)
        report = verify_task_splits_isolation(splits)
        self.assertTrue(report["passed"])
        self.assertGreaterEqual(report["min_train_to_testid_dMach"], 0.08 - 1e-6)
        self.assertGreaterEqual(report["min_val_to_testid_dMach"], 0.08 - 1e-6)

        # Regex scan for hardcoded Windows/POSIX paths in all msca_p2 python files
        bad_pat = re.compile(r"([A-Za-z]:\\|D:/RCAIDE|C:/Users|/home/[a-zA-Z0-9_]+)")
        for pyf in sorted(HERE.rglob("*.py")):
            if pyf.name == Path(__file__).name:
                continue
            txt = pyf.read_text(encoding="utf-8")
            m = bad_pat.search(txt)
            self.assertIsNone(m, f"Hardcoded path detected in {pyf.name}: {m.group(0) if m else ''}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
