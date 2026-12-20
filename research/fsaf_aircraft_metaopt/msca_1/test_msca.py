# -*- coding: utf-8 -*-
"""MSCA-1 Stage 2.2 Mandatory Unit Tests (7+ strict scientific & numerical checks):
  1. Future-label mutation invariance (zero leakage)
  2. Zero-initialization exact equivalence to Two-Stage Constrained EI
  3. Infeasible -> first-feasible phase transition stability (no NaN / -inf underflow)
  4. Finite & non-zero inner + outer gradients (both FOMAML & 2nd-order MAML) & param budget
  5. Leave-one-out / holdout validation rollback & cold-start protection correctness
  6. Continuous dynamic hybrid CandidateMenu non-duplication & masking
  7. Deterministic checkpoint save/resume equivalence & config-drift rejection
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

from collections import OrderedDict
import math
import tempfile
import unittest
from pathlib import Path
import numpy as np
import torch

import sys
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from gp_utils import compute_analytical_atoms, log_ei_min, log_pof_leq_zero
from hier_gp_env import CandidateMenu
from msca_model import (
    MSCAModule,
    adapt_with_rollback,
    build_prefix_replay_splits,
    inner_adapt,
    load_checkpoint,
    ranking_loss_on_episodes,
    save_checkpoint,
)


def _synth_problem(n=30, seed=42, n_feas=8):
    rng = np.random.default_rng(seed)
    U = rng.uniform(0.0, 1.0, size=(n, 17))
    # Smooth synthetic constraints & fuel
    G4 = np.column_stack([
        0.5 - 1.2 * U[:, 14] + 0.3 * U[:, 0] - 0.15,
        0.4 * U[:, 0] - 0.3,
        0.4 * U[:, 1] - 0.35,
        -0.5 + 0.2 * U[:, 2],
    ])
    # Force exact n_feas feasible points in first n
    order = np.argsort(np.max(G4, axis=1))
    shift = np.max(G4[order[n_feas - 1]]) + 1e-4 if n_feas > 0 else (np.min(np.max(G4, axis=1)) - 1.0)
    if n_feas > 0:
        G4 = G4 - shift
    else:
        G4 = np.abs(G4) + 0.1
    V = np.maximum(0.0, np.max(G4, axis=1))
    feas = np.max(G4, axis=1) <= 0.0
    Y = np.where(feas, 15000.0 + 8000.0 * U[:, 0] - 3000.0 * U[:, 1], np.nan)
    return U, Y, G4, V


class TestMSCA(unittest.TestCase):
    def test_01_zero_future_label_leakage(self):
        """Mutating unobserved future labels produces bitwise identical atoms, adaptation & selection."""
        torch.manual_seed(11)
        U, Y, G4, V = _synth_problem(n=24, seed=101, n_feas=10)
        t = 10
        tau = np.array([0.2, -0.3, 0.5, -0.1])
        model = MSCAModule()

        # Run A: original data
        atoms_a = compute_analytical_atoms(U[:t], Y[:t], G4[:t], V[:t], U[t:], budget=24, fit_hypers=False)
        params_a, info_a = adapt_with_rollback(
            model, U[:t], Y[:t], G4[:t], V[:t], tau, budget=24, steps=3, seed=7
        )
        with torch.no_grad():
            sc_a, _, _ = model.score_from_atoms(atoms_a, tau, params=params_a)

        # Run B: wildly corrupt ALL future labels [t:]
        Y_b, G4_b, V_b = Y.copy(), G4.copy(), V.copy()
        Y_b[t:] = 999999.0
        G4_b[t:] = -100.0
        V_b[t:] = 0.0
        atoms_b = compute_analytical_atoms(U[:t], Y_b[:t], G4_b[:t], V_b[:t], U[t:], budget=24, fit_hypers=False)
        params_b, info_b = adapt_with_rollback(
            model, U[:t], Y_b[:t], G4_b[:t], V_b[:t], tau, budget=24, steps=3, seed=7
        )
        with torch.no_grad():
            sc_b, _, _ = model.score_from_atoms(atoms_b, tau, params=params_b)

        np.testing.assert_array_equal(atoms_a['cei_std_score'], atoms_b['cei_std_score'])
        self.assertEqual(info_a, info_b)
        self.assertTrue(torch.equal(sc_a, sc_b))

    def test_02_zero_init_exact_cei_equivalence(self):
        """At zero init, weights equal [1, 0.1, 1, 1, 1, 1, 1], residual is 0, and
        acquisition strictly equals Two-Stage Constrained EI (including extreme OOD tau)."""
        torch.manual_seed(22)
        U, Y, G4, V = _synth_problem(n=20, seed=202, n_feas=6)
        U_inf, Y_inf, G4_inf, V_inf = _synth_problem(n=20, seed=203, n_feas=0)

        model = MSCAModule(w_exp_init=0.1)
        model_exact = MSCAModule(w_exp_init=0.05)  # verify configurable init
        self.assertGreaterEqual(model.n_params(), 1000)
        self.assertLessEqual(model.n_params(), 10000)

        # Extreme OOD task vector
        tau_ood = np.array([-3.5, 4.0, -2.0, 5.0])

        # Stage 0 (infeasible): exact match to standardized EVR + sum log PoF_k
        atoms0 = compute_analytical_atoms(U_inf[:8], Y_inf[:8], G4_inf[:8], V_inf[:8], U_inf[8:], budget=24, fit_hypers=False)
        with torch.no_grad():
            a0, w0, d0 = model.score_from_atoms(atoms0, tau_ood)
        expected_w = np.array([1.0, 0.1, 1.0, 1.0, 1.0, 1.0, 1.0], dtype=np.float32)
        np.testing.assert_allclose(w0.numpy(), expected_w, atol=1e-5)
        np.testing.assert_allclose(d0.numpy(), np.zeros_like(d0.numpy()), atol=1e-7)
        np.testing.assert_allclose(a0.numpy(), atoms0['cei_std_score'], atol=1e-5)
        self.assertEqual(int(torch.argmax(a0).item()), int(np.argmax(atoms0['cei_std_score'])))
        self.assertEqual(int(torch.argmax(a0).item()), int(np.argmax(atoms0['cei_raw_score'])))

        # Stage 1 (feasible): exact match to log_ei_std + 0.1*sig_f_std + sum log_pof_std
        atoms1 = compute_analytical_atoms(U[:10], Y[:10], G4[:10], V[:10], U[10:], budget=24, fit_hypers=False)
        with torch.no_grad():
            a1, w1, d1 = model.score_from_atoms(atoms1, tau_ood)
        expected_a1 = atoms1['log_ei_std'] + 0.1 * atoms1['sig_f_std'] + np.sum(atoms1['log_pof_std'], axis=1)
        np.testing.assert_allclose(w1.numpy(), expected_w, atol=1e-5)
        np.testing.assert_allclose(d1.numpy(), 0.0, atol=1e-7)
        np.testing.assert_allclose(a1.numpy(), expected_a1, atol=1e-5)

    def test_03_phase_transition_numerical_stability(self):
        """Extreme violations, 0->1->many feasible transition, and 10x fuel scale stay finite (no NaN/-inf)."""
        # Extreme log-EI and log-PoF tails
        mu_ext = np.array([100.0, 20.0, 0.0, -5.0])
        sig_ext = np.array([1e-3, 0.1, 1.0, 0.5])
        lei = log_ei_min(mu_ext, sig_ext, best_y=-10.0)
        lpof = log_pof_leq_zero(mu_ext, sig_ext)
        self.assertTrue(np.isfinite(lei).all())
        self.assertTrue(np.isfinite(lpof).all())

        rng = np.random.default_rng(303)
        U = rng.uniform(0.0, 1.0, size=(20, 17))
        # 0 feasible -> 1 feasible -> 4 feasible (including missing NaN constraint margin!)
        for n_f, fuel_scale in [(0, 1.0), (1, 1.0), (1, 15.0), (4, 15.0)]:
            G4 = rng.uniform(0.5, 5.0, size=(10, 4))
            Y = np.full(10, np.nan)
            for k in range(n_f):
                G4[k] = -rng.uniform(0.01, 0.5, size=4)
                Y[k] = fuel_scale * (3000.0 + 500.0 * k)
            # Inject a missing margin NaN (like S4_07/H001) to test strict zero-imputation handling
            G4[-1, 1] = np.nan
            V = np.maximum(0.0, np.nanmax(G4, axis=1))
            atoms = compute_analytical_atoms(U[:10], Y, G4, V, U[10:], budget=24, fit_hypers=True)
            for key in ('log_ei', 'log_evr', 'log_pof', 'log_ei_std', 'log_evr_std', 'log_pof_std', 's_glob', 'psi'):
                self.assertTrue(np.isfinite(atoms[key]).all(), f'Non-finite {key} at n_f={n_f}')
            model = MSCAModule()
            alpha, w, d = model.score_from_atoms(atoms, np.array([0.0, 0.0, 0.0, 0.0]))
            self.assertTrue(torch.isfinite(alpha).all())
            self.assertTrue(torch.isfinite(w).all())
            self.assertTrue(torch.isfinite(d).all())

    def test_04_inner_and_outer_gradients_finite_nonzero(self):
        """Both FOMAML and 2nd-order MAML produce finite, non-zero gradients across all parameter groups."""
        torch.manual_seed(44)
        U, Y, G4, V = _synth_problem(n=24, seed=404, n_feas=9)
        tau = np.array([0.4, -0.2, 0.6, 0.1])
        support_eps = build_prefix_replay_splits(U[:14], Y[:14], G4[:14], V[:14], budget=24, seed=1, n_train_splits=4)
        query_atoms = compute_analytical_atoms(U[:14], Y[:14], G4[:14], V[:14], U[14:], budget=24, fit_hypers=False)
        from msca_model import compute_heldout_utility
        query_ep = [dict(atoms=query_atoms, u_star=compute_heldout_utility(Y[:14], V[:14], Y[14:], V[14:]))]

        for second_order in (False, True):
            torch.manual_seed(44)
            model = MSCAModule()
            base_params = model.named_param_dict()
            # K=3 inner steps so step 1 wakes zero-init output layers and steps 2-3 flow into encoder/hidden
            fast = inner_adapt(
                model, base_params, support_eps, tau,
                steps=3, inner_lr=0.1, second_order=second_order, anil=False,
            )
            # Check parameters actually moved in inner loop
            delta_norm = sum((fast[k].detach() - base_params[k].detach()).norm().item() for k in base_params)
            self.assertGreater(delta_norm, 1e-5, f'Inner loop did not update params (2nd={second_order})')

            # Outer query loss & backward
            if second_order:
                q_loss = ranking_loss_on_episodes(model, fast, query_ep, tau)
                model.zero_grad()
                q_loss.backward()
            else:
                # FOMAML: evaluate gradient at detached fast params and copy to base params
                fast_det = OrderedDict((k, v.detach().requires_grad_(True)) for k, v in fast.items())
                q_loss = ranking_loss_on_episodes(model, fast_det, query_ep, tau)
                grads = torch.autograd.grad(q_loss, list(fast_det.values()), allow_unused=True)
                for p, g in zip(model.parameters(), grads):
                    p.grad = g

            # Verify every major module receives finite non-zero outer gradient
            group_norms = {'task': 0.0, 'mod': 0.0, 'res': 0.0}
            for name, p in model.named_parameters():
                self.assertIsNotNone(p.grad, f'Missing grad for {name} (2nd={second_order})')
                self.assertTrue(torch.isfinite(p.grad).all(), f'Non-finite grad for {name}')
                nrm = float(p.grad.norm().item())
                if name.startswith('task_'):
                    group_norms['task'] += nrm
                elif name.startswith('mod_'):
                    group_norms['mod'] += nrm
                elif name.startswith('res_'):
                    group_norms['res'] += nrm
            for grp, val in group_norms.items():
                self.assertGreater(val, 1e-6, f'Zero outer grad in group {grp} (2nd={second_order})')

    def test_05_rollback_and_cold_start_protection(self):
        """Cold start t<6 disables adaptation; LOO rollback rejects harmful update and accepts beneficial update."""
        torch.manual_seed(55)
        U, Y, G4, V = _synth_problem(n=18, seed=505, n_feas=8)
        tau = np.array([0.1, 0.2, -0.3, 0.4])
        model = MSCAModule()

        # Cold-start protection: t=5 < 6
        p_cold, info_cold = adapt_with_rollback(model, U[:5], Y[:5], G4[:5], V[:5], tau, budget=24, steps=3, min_obs=6)
        self.assertFalse(info_cold['adapted'])
        self.assertEqual(info_cold['reason'], 'cold_start_or_zero_steps')

        # Adversarial validation shift: place all points along the main diagonal u = s * 1_17
        # so the 17D GP strongly predicts feasibility = (s > 0.5) on inner [:10], pushing gamma_0 UP,
        # while the held-out validation points [10:14] have inverted labels -> val_after > val_before -> rollback!
        s_vals = np.array([0.75, 0.80, 0.85, 0.90, 0.95, 0.05, 0.10, 0.15, 0.20, 0.25, 0.82, 0.88, 0.12, 0.18])
        U_adv = np.repeat(s_vals[:, None], 17, axis=1)
        G4_adv = np.full((14, 4), -0.5, dtype=np.float64)
        G4_adv[:5, 0] = -0.4
        G4_adv[5:10, 0] = 0.5
        G4_adv[10:12, 0] = 0.8   # predicted feasible by inner GP, actually infeasible
        G4_adv[12:14, 0] = -0.4  # predicted infeasible by inner GP, actually feasible
        V_adv = np.maximum(0.0, np.max(G4_adv, axis=1))
        Y_adv = np.where(V_adv <= 0.0, 12000.0 + 3000.0 * (1.0 - s_vals), np.nan)
        model_adv = MSCAModule()
        p_rb, info_rb = adapt_with_rollback(
            model_adv, U_adv, Y_adv, G4_adv, V_adv, tau, budget=24, steps=5, inner_lr=0.3, seed=9
        )
        self.assertFalse(info_rb['adapted'], f'Expected rollback on inverted val labels, got {info_rb}')
        self.assertEqual(info_rb['reason'], 'rollback')
        self.assertGreaterEqual(info_rb['val_after'], info_rb['val_before'] - 1e-4)
        for k, base_p in model_adv.named_parameters():
            self.assertTrue(torch.allclose(p_rb[k], base_p.detach(), atol=1e-7))

        # Beneficial case: consistent smooth signal across inner & val with crippled base bias (-4.0 -> w~0.05)
        s_ok = np.array([0.72, 0.78, 0.84, 0.90, 0.96, 0.04, 0.10, 0.16, 0.22, 0.28, 0.80, 0.92, 0.12, 0.20])
        U_ok = np.repeat(s_ok[:, None], 17, axis=1)
        G4_ok = np.full((14, 4), -0.5, dtype=np.float64)
        G4_ok[:, 0] = 0.5 - s_ok
        V_ok = np.maximum(0.0, np.max(G4_ok, axis=1))
        Y_ok = np.where(V_ok <= 0.0, 12000.0 + 4000.0 * (1.0 - s_ok), np.nan)
        model_bad = MSCAModule()
        with torch.no_grad():
            model_bad.mod_out.bias.fill_(-1.5)  # deliberately cripple weights toward ~0.25 (unsaturated sigmoid)
        p_ok, info_ok = adapt_with_rollback(
            model_bad, U_ok, Y_ok, G4_ok, V_ok, tau, budget=24, steps=5, inner_lr=0.3, seed=12
        )
        self.assertTrue(info_ok['adapted'], f'Expected accept on beneficial update, got {info_ok}')
        self.assertLess(info_ok['val_after'], info_ok['val_before'])

    def test_06_continuous_menu_no_duplicates_and_bounds(self):
        """CandidateMenu yields 256 valid points in [0,1]^17 with zero duplicates against D_t."""
        U_init = np.random.default_rng(606).uniform(0.0, 1.0, size=(6, 17))
        Y_obs = np.array([np.nan, np.nan, 18000.0, np.nan, 16500.0, np.nan])
        V_obs = np.array([0.3, 0.2, 0.0, 0.1, 0.0, 0.4])
        menu_gen = CandidateMenu(dim=17, n_global=128, n_local=128, seed=606)

        U_obs = U_init.copy()
        for step in range(6, 20):
            menu = menu_gen.generate(U_obs, Y_obs, V_obs, step=step, budget=24)
            self.assertEqual(menu.shape, (256, 17))
            self.assertTrue(np.all((menu >= 0.0) & (menu <= 1.0)))
            # Zero overlap with observed set
            from scipy.spatial.distance import cdist
            d_obs = cdist(menu, U_obs)
            self.assertGreater(float(np.min(d_obs)), 1e-6)
            # Zero exact internal duplicates
            d_self = cdist(menu, menu)
            np.fill_diagonal(d_self, np.inf)
            self.assertGreater(float(np.min(d_self)), 1e-7)
            # Append picked point (0th global Sobol point) and verify next step masks it out!
            picked = menu[0]
            U_obs = np.vstack([U_obs, picked[None, :]])
            Y_obs = np.append(Y_obs, 16000.0 - 50.0 * step)
            V_obs = np.append(V_obs, 0.0)

    def test_07_checkpoint_resume_determinism_and_config_guard(self):
        """Continuous 6-step training == 3-step + save/reload + 3-step training; config drift raises."""
        U, Y, G4, V = _synth_problem(n=20, seed=707, n_feas=8)
        tau = np.array([-0.2, 0.3, 0.1, -0.4])
        sup = build_prefix_replay_splits(U[:12], Y[:12], G4[:12], V[:12], budget=24, seed=77, n_train_splits=3)
        q_atoms = compute_analytical_atoms(U[:12], Y[:12], G4[:12], V[:12], U[12:], budget=24, fit_hypers=False)
        from msca_model import compute_heldout_utility
        q_ep = [dict(atoms=q_atoms, u_star=compute_heldout_utility(Y[:12], V[:12], Y[12:], V[12:]))]

        def one_step(model, opt):
            opt.zero_grad(set_to_none=True)
            fast = inner_adapt(model, model.named_param_dict(), sup, tau, steps=2, inner_lr=0.05, second_order=True)
            loss = ranking_loss_on_episodes(model, fast, q_ep, tau)
            loss.backward()
            opt.step()
            return float(loss.detach().item())

        # Continuous 6 steps
        torch.manual_seed(777)
        m_full = MSCAModule()
        opt_full = torch.optim.Adam(m_full.parameters(), lr=1e-3)
        losses_full = [one_step(m_full, opt_full) for _ in range(6)]

        # Interrupted at step 3 -> reload -> finish to step 6
        tmp_root = HERE / '_tmp'
        tmp_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=tmp_root) as td:
            ck_path = Path(td) / 'ckpt.pt'
            cfg = {'seed': 777, 'variant': 'msca_test'}
            torch.manual_seed(777)
            m_a = MSCAModule()
            opt_a = torch.optim.Adam(m_a.parameters(), lr=1e-3)
            losses_a = [one_step(m_a, opt_a) for _ in range(3)]
            save_checkpoint(ck_path, 3, m_a, opt_a, cfg)

            m_b = MSCAModule()
            opt_b = torch.optim.Adam(m_b.parameters(), lr=1e-3)
            # Config mismatch must raise
            with self.assertRaises(ValueError):
                load_checkpoint(ck_path, m_b, opt_b, expected_config={'seed': 999, 'variant': 'wrong'})
            step, _ = load_checkpoint(ck_path, m_b, opt_b, expected_config=cfg)
            self.assertEqual(step, 3)
            losses_b = losses_a + [one_step(m_b, opt_b) for _ in range(3)]

        np.testing.assert_allclose(losses_full, losses_b, atol=1e-6)
        for (k1, p1), (k2, p2) in zip(m_full.named_parameters(), m_b.named_parameters()):
            self.assertEqual(k1, k2)
            self.assertTrue(torch.allclose(p1, p2, atol=1e-6))


if __name__ == '__main__':
    unittest.main(verbosity=2)
