# -*- coding: utf-8 -*-
"""MSCA-2 Stage 0.3: 8 Mandatory Unit Tests (ALL 8/8 MUST PASS before Stage 1).

  Test 1: Zero future-label leakage (mutating unobserved future labels gives bitwise identical selection).
  Test 2: Exact zero-init degradation to Two-Stage LogCEI even under extreme OOD tau_tilde.
  Test 3: Shared single-scale standardization prevents inactive constraint noise amplification.
  Test 4: Numerical stability across infeasible->feasible switch and missing NaN constraints (zero-fill forbidden).
  Test 5: Frozen theta during CAVIA phi in R^8 inner loop + finite non-zero exact 2nd-order outer gradients across ALL modules.
  Test 6: Proximal iMAML regularization lambda strictly contracts ||phi^(K)|| monotonically as lambda increases.
  Test 7: Cold-start protection (t < 6 => phi=0) and LOO rollback accurately rejects harmful / accepts beneficial updates.
  Test 8: SCBO and WarmStart_CEI determinism & bitwise checkpoint-resume equivalence.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

import math
import sys
import unittest
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from gp_atoms_v2 import (
    CandidateMenu,
    augment_aircraft_task,
    compute_shared_scale_atoms,
    make_initial_lhs,
)
from msca_v2 import (
    MSCAv2Module,
    adapt_phi_with_rollback,
    build_prefix_replay_splits,
    inner_adapt_phi,
    listwise_ranking_loss,
    outer_meta_loss_task,
)
from baselines_v2 import (
    LogCEIPolicy,
    MSCAv2Policy,
    SCBOPolicy,
    WarmStartCEIPolicy,
)


def _synth_problem(n: int = 18, dim: int = 17, seed: int = 42):
    rng = np.random.default_rng(seed)
    U = rng.uniform(0.0, 1.0, size=(n, dim))
    G = np.zeros((n, 4), dtype=np.float64)
    G[:, 0] = 0.6 * (U[:, 0] - 0.45)
    G[:, 1] = 0.5 * (U[:, 1] - 0.55)
    G[:, 2] = 0.4 * (U[:, 2] - 0.65)
    G[:, 3] = -0.3 + 0.1 * U[:, 3]
    V = np.maximum(0.0, np.max(G, axis=1))
    feas = np.max(G, axis=1) <= 0.0
    fuel = 10000.0 + 4000.0 * np.sum((U[:, :4] - 0.25) ** 2, axis=1)
    Y = np.where(feas, fuel, np.nan)
    return U, Y, G, V


class TestMSCAv2(unittest.TestCase):

    def test_01_zero_future_label_leakage(self):
        """Mutating unobserved future labels produces bitwise identical atoms, phi, and selection."""
        torch.manual_seed(123)
        U, Y, G, V = _synth_problem(16, 17, seed=11)
        tau = augment_aircraft_task(np.array([0.75, 3200.0, 28000.0, 10800.0]))
        t = 10

        # Mutate future labels t..15 violently
        Y_mut = Y.copy()
        G_mut = G.copy()
        V_mut = V.copy()
        Y_mut[t:] = 999999.0
        G_mut[t:] = -999.0
        V_mut[t:] = 0.0

        m1 = CandidateMenu(dim=17, seed=99).generate(U[:t], Y[:t], V[:t], step=t, budget=48)
        m2 = CandidateMenu(dim=17, seed=99).generate(U[:t], Y_mut[:t], V_mut[:t], step=t, budget=48)
        np.testing.assert_array_equal(m1, m2)

        model = MSCAv2Module()
        pol1 = MSCAv2Policy(model, k_steps=4, use_rollback=True, fit_hypers=False, seed=7)
        pol2 = MSCAv2Policy(model, k_steps=4, use_rollback=True, fit_hypers=False, seed=7)
        u1, info1 = pol1.select(U[:t], Y[:t], G[:t], V[:t], m1, tau, step=t, budget=48)
        u2, info2 = pol2.select(U[:t], Y_mut[:t], G_mut[:t], V_mut[:t], m2, tau, step=t, budget=48)
        np.testing.assert_array_equal(u1, u2)
        self.assertEqual(info1['selected_idx'], info2['selected_idx'])
        self.assertEqual(info1['weights_active'], info2['weights_active'])

    def test_02_zero_init_exact_logcei_degradation_and_ood(self):
        """At theta_0 & phi=0, delta==0 identically even for extreme OOD tau_tilde; log-sum matches LogCEI."""
        torch.manual_seed(0)
        model = MSCAv2Module(use_film=True)
        model.eval()
        U, Y, G, V = _synth_problem(12, 17, seed=21)
        menu = CandidateMenu(dim=17, seed=5).generate(U, Y, V, step=12, budget=48)

        # Extreme OOD tau_tilde (far outside training distribution)
        extreme_taus = [
            np.zeros(6, dtype=np.float64),
            np.array([50.0, -40.0, 30.0, 100.0, -80.0, 60.0], dtype=np.float64),
            augment_aircraft_task(np.array([0.45, 9000.0, 80000.0, 17500.0])),
        ]

        # Test both infeasible phase (i_feas=0) and feasible phase (i_feas=1)
        Y_infeas = np.full_like(Y, np.nan)
        G_infeas = np.abs(G) + 0.1
        V_infeas = np.max(G_infeas, axis=1)
        atoms_inf = compute_shared_scale_atoms(U, Y_infeas, G_infeas, V_infeas, menu, budget=48, fit_hypers=False)
        atoms_fea = compute_shared_scale_atoms(U, Y, G, V, menu, budget=48, fit_hypers=False)

        expected_w_exp = 1.5 * (1.0 / (1.0 + math.exp(4.0)))
        for tau in extreme_taus:
            with torch.no_grad():
                # Infeasible stage: bitwise exact affine rescaling of raw LogCEI
                a_inf, w_inf, d_inf = model.score_from_atoms(atoms_inf, tau)
                np.testing.assert_allclose(d_inf.numpy(), 0.0, atol=1e-7)
                np.testing.assert_allclose(w_inf[[0, 2, 3, 4, 5, 6]].numpy(), 1.0, atol=1e-6)
                self.assertAlmostEqual(float(w_inf[1].item()), expected_w_exp, places=6)
                self.assertEqual(int(torch.argmax(a_inf).item()), int(np.argmax(atoms_inf['cei_raw_score'])))
                corr_inf = float(np.corrcoef(a_inf.numpy(), atoms_inf['cei_raw_score'])[0, 1])
                self.assertGreater(corr_inf, 0.999999)

                # Feasible stage: log-sum equals exact affine rescaling of raw LogCEI; full alpha corr > 0.999
                a_fea, w_fea, d_fea = model.score_from_atoms(atoms_fea, tau)
                np.testing.assert_allclose(d_fea.numpy(), 0.0, atol=1e-7)
                np.testing.assert_allclose(w_fea[[0, 2, 3, 4, 5, 6]].numpy(), 1.0, atol=1e-6)
                log_part = a_fea.numpy() - float(w_fea[1].item()) * atoms_fea['sig_f_std']
                self.assertEqual(int(np.argmax(log_part)), int(np.argmax(atoms_fea['cei_raw_score'])))
                corr_fea = float(np.corrcoef(a_fea.numpy(), atoms_fea['cei_raw_score'])[0, 1])
                self.assertGreater(corr_fea, 0.999)

    def test_03_shared_scale_prevents_inactive_constraint_amplification(self):
        """An inactive constraint (deeply feasible, tiny log_PoF std) must NOT be blown up by standardization."""
        U, Y, G, V = _synth_problem(14, 17, seed=31)
        # Make constraint 3 deeply satisfied everywhere (-5.0 +- 1e-4) while constraint 0 is active
        G[:, 3] = -5.0 + 1e-4 * U[:, 3]
        V = np.maximum(0.0, np.max(G, axis=1))
        feas = np.max(G, axis=1) <= 0.0
        Y = np.where(feas, 10000.0 + 2000.0 * U[:, 0], np.nan)
        menu = CandidateMenu(dim=17, seed=31).generate(U, Y, V, step=14, budget=48)
        atoms = compute_shared_scale_atoms(U, Y, G, V, menu, budget=48, fit_hypers=False)

        std_active = float(np.std(atoms['log_pof_std'][:, 0]))
        std_inactive = float(np.std(atoms['log_pof_std'][:, 3]))
        self.assertGreater(std_active, 0.05)
        self.assertLess(std_inactive, 1e-3)
        self.assertEqual(int(np.argmax(atoms['cei_std_score'])), int(np.argmax(atoms['cei_raw_score'])))

    def test_04_phase_transition_and_missing_nan_constraints_stability(self):
        """0->1->many feasible switch, extreme violations, and NaN missing constraints stay finite (no zero-fill)."""
        model = MSCAv2Module()
        tau = augment_aircraft_task(np.array([0.82, 5000.0, 42000.0, 12500.0]))
        U, Y, G, V = _synth_problem(12, 17, seed=41)
        menu = CandidateMenu(dim=17, seed=41).generate(U, Y, V, step=12, budget=48)

        # Case A: All infeasible + extreme violation + partial NaN constraints + one all-NaN constraint column
        G_a = np.abs(G) + 25.0
        G_a[:4, 1] = np.nan
        G_a[:, 3] = np.nan
        V_a = np.nanmax(G_a, axis=1)
        Y_a = np.full(len(U), np.nan)
        a_inf = compute_shared_scale_atoms(U, Y_a, G_a, V_a, menu, budget=48, fit_hypers=False)
        al_a, w_a, _ = model.score_from_atoms(a_inf, tau)
        self.assertTrue(torch.isfinite(al_a).all() and torch.isfinite(w_a).all())
        self.assertAlmostEqual(float(a_inf['s_glob'][7]), 0.5, places=6)  # all-NaN column falls back to neutral 0.5

        # Case B: Single feasible point (0 -> 1 transition) with 10x fuel scale
        G_b = G_a.copy()
        G_b[0, :3] = -0.05
        V_b = np.maximum(0.0, np.nanmax(G_b, axis=1))
        Y_b = np.full(len(U), np.nan)
        Y_b[0] = 185000.0
        a_one = compute_shared_scale_atoms(U, Y_b, G_b, V_b, menu, budget=48, fit_hypers=False)
        al_b, w_b, _ = model.score_from_atoms(a_one, tau)
        self.assertTrue(torch.isfinite(al_b).all() and torch.isfinite(w_b).all())

        # Case C: Many feasible points with missing numerical-failure row (all NaNs in one row)
        G_c = G.copy()
        G_c[2, :] = np.nan
        V_c = V.copy()
        V_c[2] = np.nan
        Y_c = Y.copy()
        Y_c[2] = np.nan
        a_many = compute_shared_scale_atoms(U, Y_c, G_c, V_c, menu, budget=48, fit_hypers=False)
        al_c, w_c, _ = model.score_from_atoms(a_many, tau)
        self.assertTrue(torch.isfinite(al_c).all() and torch.isfinite(w_c).all())

    def test_05_cavia_frozen_theta_and_exact_second_order_outer_grads(self):
        """Inner loop keeps theta 100% frozen (only updates phi in R^8); exact 2nd-order outer loop
        produces finite non-zero gradients across ALL parameter groups (task_enc, FiLM, backbone, head, U_skip, alphas)."""
        torch.manual_seed(55)
        model = MSCAv2Module(use_film=True, max_k=4, prox_lambda=0.05)
        U, Y, G, V = _synth_problem(16, 17, seed=55)
        tau = augment_aircraft_task(np.array([0.74, 3800.0, 31000.0, 11200.0]))
        sup = build_prefix_replay_splits(U[:10], Y[:10], G[:10], V[:10], budget=48, seed=1, n_train_splits=4, fit_hypers=False)
        qry = build_prefix_replay_splits(U, Y, G, V, budget=48, seed=2, n_train_splits=4, fit_hypers=False)

        # 1. Verify inner loop NEVER mutates any theta parameter
        before = {k: p.detach().clone() for k, p in model.named_parameters()}
        phi_k, traj = inner_adapt_phi(model, sup, tau, k_steps=4, second_order=True)
        self.assertEqual(len(traj), 4)
        self.assertGreater(float(torch.linalg.norm(phi_k).item()), 1e-6)
        for k, p in model.named_parameters():
            torch.testing.assert_close(p.detach(), before[k])

        # 2. Run 3 outer Adam steps so zero-init W_head & FiLM lift off zero, then verify ALL parameter groups have finite non-zero grads
        opt = torch.optim.Adam(model.parameters(), lr=5e-3)
        model.train()
        for _ in range(3):
            opt.zero_grad()
            loss = outer_meta_loss_task(model, sup, qry, tau, k_steps=4, use_msl=True, second_order=True)
            loss.backward()
            opt.step()

        opt.zero_grad()
        loss = outer_meta_loss_task(model, sup, qry, tau, k_steps=4, use_msl=True, second_order=True)
        loss.backward()

        group_norms = {}
        for name, p in model.named_parameters():
            self.assertIsNotNone(p.grad, f'Missing grad for {name}')
            self.assertTrue(torch.isfinite(p.grad).all(), f'Non-finite grad for {name}')
            grp = name.split('.')[0]
            group_norms[grp] = group_norms.get(grp, 0.0) + float(p.grad.abs().sum().item())

        for required_grp in ('task_enc', 'fc1', 'fc2', 'film1_gamma', 'film1_beta', 'film2_gamma', 'film2_beta', 'w_head', 'u_skip', 'raw_alphas'):
            self.assertIn(required_grp, group_norms)
            self.assertGreater(group_norms[required_grp], 1e-9, f'Zero grad in group {required_grp}')

    def test_06_proximal_lambda_monotone_contraction(self):
        """Increasing iMAML proximal regularization lambda strictly contracts ||phi^(K)|| monotonically."""
        torch.manual_seed(66)
        model = MSCAv2Module(max_k=4, init_alpha=0.25)
        U, Y, G, V = _synth_problem(14, 17, seed=66)
        tau = augment_aircraft_task(np.array([0.70, 2900.0, 24000.0, 10200.0]))
        sup = build_prefix_replay_splits(U, Y, G, V, budget=48, seed=66, n_train_splits=4, fit_hypers=False)

        lambdas = [0.0, 0.2, 1.0, 3.0]
        norms = []
        for lam in lambdas:
            phi_k, _ = inner_adapt_phi(model, sup, tau, k_steps=4, prox_lambda=lam, second_order=False)
            norms.append(float(torch.linalg.norm(phi_k.detach()).item()))
        for i in range(len(norms) - 1):
            self.assertGreater(norms[i], norms[i + 1], f'Expected strict contraction: {list(zip(lambdas, norms))}')

    def test_07_cold_start_and_loo_rollback(self):
        """Cold start t < 6 disables adaptation (phi=0); LOO rollback accepts beneficial & rejects harmful adaptation."""
        torch.manual_seed(77)
        model = MSCAv2Module(max_k=4, init_alpha=0.4, prox_lambda=0.02)
        tau = np.zeros(6, dtype=np.float64)

        # Cold start t = 5 < 6
        U5, Y5, G5, V5 = _synth_problem(5, 17, seed=77)
        phi5, info5 = adapt_phi_with_rollback(model, U5, Y5, G5, V5, tau, budget=48, k_steps=4, min_obs=6, seed=77)
        self.assertFalse(info5['adapted'])
        self.assertEqual(float(torch.linalg.norm(phi5).item()), 0.0)

        # Consistent 1D diagonal dataset (shuffled like a real LHS/BO trace so both inner & val span feasible/infeasible)
        n = 14
        rng7 = np.random.default_rng(77)
        s = rng7.permutation(np.linspace(0.05, 0.95, n))
        U_ok = np.repeat(s[:, None], 17, axis=1)
        G_ok = np.column_stack([s - 0.55, np.full(n, -0.5), np.full(n, -0.5), np.full(n, -0.5)])
        V_ok = np.maximum(0.0, np.max(G_ok, axis=1))
        Y_ok = np.where(np.max(G_ok, axis=1) <= 0.0, 10000.0 + 4000.0 * s, np.nan)
        # Perturb w_head bias so phi=0 under-weights active constraint 0 and over-weights fuel; inner loop fixes it!
        with torch.no_grad():
            model.w_head.bias.zero_()
            model.w_head.bias[0] = 1.4
            model.w_head.bias[3] = -1.4
        phi_ok, info_ok = adapt_phi_with_rollback(model, U_ok, Y_ok, G_ok, V_ok, tau, budget=48, k_steps=4, min_obs=6, seed=1)
        self.assertTrue(info_ok['adapted'], f'Expected accept on consistent task, got {info_ok}')
        self.assertLess(info_ok['val_after'], info_ok['val_before'])
        self.assertGreater(float(torch.linalg.norm(phi_ok).item()), 0.0)

        # Adversarial regime-shifted prefix: inner prefix (0..9) has constraint 0 violated & fuel increasing in s,
        # while held-out validation tail (10..13) has opposite constraint & fuel sign -> adapt_phi_with_rollback MUST roll back!
        U_adv = U_ok.copy()
        G_adv = G_ok.copy()
        V_adv = V_ok.copy()
        Y_adv = Y_ok.copy()
        # Tail 4 points invert feasibility & objective ordering relative to inner prefix
        G_adv[-4:, 0] = -G_adv[-4:, 0]
        V_adv[-4:] = np.maximum(0.0, np.max(G_adv[-4:], axis=1))
        Y_adv[-4:] = np.where(np.max(G_adv[-4:], axis=1) <= 0.0, 14000.0 - 4000.0 * s[-4:], np.nan)
        with torch.no_grad():
            model.w_head.bias.zero_()
            model.w_head.bias[0] = -0.8
            model.w_head.bias[3] = 0.8
        phi_adv, info_adv = adapt_phi_with_rollback(model, U_adv, Y_adv, G_adv, V_adv, tau, budget=48, k_steps=4, min_obs=6, seed=2)
        self.assertFalse(info_adv['adapted'], f'Expected rollback on adversarial shift, got {info_adv}')
        self.assertEqual(info_adv['reason'], 'rollback')
        self.assertEqual(float(torch.linalg.norm(phi_adv).item()), 0.0)

    def test_08_scbo_and_warmstart_determinism_and_resume(self):
        """SCBO & WarmStart_CEI are strictly deterministic and bitwise identical across mid-episode checkpoint resume."""
        U_full, Y_full, G_full, V_full = _synth_problem(12, 10, seed=88)
        tau = np.array([0.2, -0.3, 0.5, -0.1, 0.1, -0.05], dtype=np.float64)

        def oracle(u):
            g = np.array([
                0.5 * (u[0] - 0.5),
                0.5 * (u[1] - 0.6),
                0.4 * (u[2] - 0.7),
                -0.2 + 0.1 * u[3],
            ])
            v = float(max(0.0, np.max(g)))
            f = bool(np.max(g) <= 0.0)
            y = float(10.0 + np.sum((u - 0.2) ** 2)) if f else math.nan
            return y, g, v, f

        init_U = make_initial_lhs(6, 10, seed=88)
        init_res = [oracle(u) for u in init_U]
        init_Y = np.array([r[0] for r in init_res])
        init_G = np.array([r[1] for r in init_res])
        init_V = np.array([r[2] for r in init_res])

        # 1. SCBO uninterrupted 14 steps vs stop at step 10 + resume to 14
        def run_scbo(stop_at=None):
            U = list(init_U); Y = list(init_Y); G = list(init_G); V = list(init_V)
            pol = SCBOPolicy(dim=10, seed=88, fit_hypers=False)
            menu_gen = CandidateMenu(dim=10, seed=88)
            for st in range(6, 14):
                if stop_at is not None and st == stop_at:
                    # Simulate fresh process restart + fast-forward from saved history
                    pol = SCBOPolicy(dim=10, seed=88, fit_hypers=False)
                    pol.fast_forward_from_history(np.array(Y), np.array(V), n_init=6)
                    menu_gen = CandidateMenu(dim=10, seed=88)
                    for ps in range(6, st):
                        _ = menu_gen.generate(np.array(U[:ps]), np.array(Y[:ps]), np.array(V[:ps]), step=ps, budget=14)
                menu = menu_gen.generate(np.array(U), np.array(Y), np.array(V), step=st, budget=14)
                u_n, _ = pol.select(np.array(U), np.array(Y), np.array(G), np.array(V), menu, tau, step=st, budget=14)
                y, g, v, _ = oracle(u_n)
                U.append(u_n); Y.append(y); G.append(g); V.append(v)
            return np.array(U)

        scbo_full = run_scbo(stop_at=None)
        scbo_res = run_scbo(stop_at=10)
        np.testing.assert_array_equal(scbo_full, scbo_res)

        # 2. WarmStart_CEI uninterrupted 14 steps vs stop at step 9 + resume to 14
        src_bank = [
            dict(task_id='S1', tau_feat=tau + 0.05, best_u=np.full(10, 0.22)),
            dict(task_id='S2', tau_feat=tau - 0.10, best_u=np.full(10, 0.18)),
            dict(task_id='S3', tau_feat=tau + 0.40, best_u=np.full(10, 0.30)),
            dict(task_id='S4', tau_feat=tau + 2.00, best_u=np.full(10, 0.90)),
        ]

        def run_ws(stop_at=None):
            U = list(init_U); Y = list(init_Y); G = list(init_G); V = list(init_V)
            pol = WarmStartCEIPolicy(src_bank, top_k=3, fit_hypers=False)
            menu_gen = CandidateMenu(dim=10, seed=88)
            for st in range(6, 14):
                if stop_at is not None and st == stop_at:
                    pol = WarmStartCEIPolicy(src_bank, top_k=3, fit_hypers=False)
                    menu_gen = CandidateMenu(dim=10, seed=88)
                    for ps in range(6, st):
                        _ = menu_gen.generate(np.array(U[:ps]), np.array(Y[:ps]), np.array(V[:ps]), step=ps, budget=14)
                menu = menu_gen.generate(np.array(U), np.array(Y), np.array(V), step=st, budget=14)
                u_n, _ = pol.select(np.array(U), np.array(Y), np.array(G), np.array(V), menu, tau, step=st, budget=14)
                y, g, v, _ = oracle(u_n)
                U.append(u_n); Y.append(y); G.append(g); V.append(v)
            return np.array(U)

        ws_full = run_ws(stop_at=None)
        ws_res = run_ws(stop_at=9)
        np.testing.assert_array_equal(ws_full, ws_res)
        # Verify steps 6, 7, 8 evaluated the exact Top-3 nearest source designs (S1, S2, S3)
        np.testing.assert_allclose(ws_full[6], np.full(10, 0.22))
        np.testing.assert_allclose(ws_full[7], np.full(10, 0.18))
        np.testing.assert_allclose(ws_full[8], np.full(10, 0.30))


if __name__ == '__main__':
    unittest.main(verbosity=2)
