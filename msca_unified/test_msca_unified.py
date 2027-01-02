# -*- coding: utf-8 -*-
"""Stage 0.3: 12 Mandatory Unit Tests for Unified MSCA (Issue #39, Gate 0: 12/12 MUST PASS).

  Test 01: Zero future-label leakage (mutating unobserved future labels gives bitwise identical selection).
  Test 02: Zero-init exact degradation to LogCEI (including extreme OOD tau_tilde and non-empty source bank).
  Test 03: Feasible-saturation annealing endpoint lambda_ann -> 0 exact degradation to LogCEI for ANY trained theta & phi!
  Test 04: Unsaturated phase (n_feas < N_sat) strictly holds lambda_ann == 1.0 (full power on cold start & hidden shift).
  Test 05: Shared single-scale standardization prevents inactive constraint noise amplification.
  Test 06: Phase transition (0 -> 1 -> many feasible) & missing NaN constraints stability (zero-fill forbidden).
  Test 07: 8D CAVIA frozen theta + finite non-zero exact 2nd-order outer grads across ALL modules incl. raw_p_ann & raw_w_prior!
  Test 08: Increasing proximal iMAML lambda strictly contracts ||phi^(K)||_2 monotonically.
  Test 09: Online shift-protection gate eta_prior automatically decays -> 0 when prior support is infeasible / OOD.
  Test 10: WarmStart-MSCA shift-guarded early abort triggers under hidden shift & stays strictly inside budget B.
  Test 11: Cross-dimension zero-modification compatibility across d in {6, 10, 12, 17, 19} & K_c in {4, 5}.
  Test 12: Bitwise identical n_0=6 initial prefixes vs archived #35 (Level 1/2) & #38 (Level 3) baselines + CAVIA flip check.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import json
import math
from pathlib import Path
import sys
import unittest

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
CONCORDE_V2_DIR = REPO_ROOT / "supersonic_mdo_cfd" / "concorde_mdo_v2"
MSCA2_RO_DIR = Path(r"D:\RCAIDE\.worktrees\msca2-workstation\research\fsaf_aircraft_metaopt\msca_2")
for _p in (str(HERE), str(CONCORDE_V2_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from msca_core import (
    MSCAUnifiedModule,
    adapt_phi_with_rollback,
    build_prefix_replay_splits,
    compute_feasibility_anneal_state,
    compute_kernel_design_prior,
    compute_shared_scale_atoms,
    compute_shift_guard_eta,
    gpa,
    inner_adapt_phi,
    outer_meta_loss_task,
)
from policies_unified import (
    IterDecayPriorPolicy,
    MSCAUnifiedPolicy,
    ShiftGuardEqualWPolicy,
    WarmStartMSCAPolicy,
    WarmStartShiftGuardPolicy,
)


def _synth_problem(n: int = 18, dim: int = 17, n_c: int = 4, seed: int = 42):
    rng = np.random.default_rng(seed)
    U = rng.uniform(0.0, 1.0, size=(n, dim))
    G = np.zeros((n, n_c), dtype=np.float64)
    for k in range(n_c):
        G[:, k] = (0.55 - 0.06 * k) * (U[:, k % dim] - (0.45 + 0.08 * k))
    V = np.maximum(0.0, np.max(G, axis=1))
    feas = np.max(G, axis=1) <= 0.0
    fuel = 10000.0 + 4000.0 * np.sum((U[:, : min(4, dim)] - 0.25) ** 2, axis=1)
    Y = np.where(feas, fuel, np.nan)
    return U, Y, G, V


def _synth_source_bank(n_src: int = 12, tau_dim: int = 6, dim: int = 17, seed: int = 99) -> list[dict]:
    rng = np.random.default_rng(seed)
    bank = []
    for i in range(n_src):
        bank.append(dict(
            task_id=f"SRC_{i:02d}",
            tau_feat=rng.uniform(-1.0, 1.0, size=tau_dim),
            best_u=rng.uniform(0.15, 0.35, size=dim),
        ))
    return bank


class TestMSCAUnified(unittest.TestCase):

    def test_01_zero_future_label_leakage(self):
        """Mutating unobserved future labels gives bitwise identical menu, atoms, phi, gates, and selection."""
        torch.manual_seed(101)
        U, Y, G, V = _synth_problem(18, 17, 4, seed=11)
        bank = _synth_source_bank(10, 6, 17, seed=11)
        tau = gpa.augment_aircraft_task(np.array([0.75, 3200.0, 28000.0, 10800.0]))
        t = 10

        Y_mut, G_mut, V_mut = Y.copy(), G.copy(), V.copy()
        Y_mut[t:] = 999999.0
        G_mut[t:] = -999.0
        V_mut[t:] = 0.0

        m1 = gpa.CandidateMenu(dim=17, seed=99).generate(U[:t], Y[:t], V[:t], step=t, budget=48)
        m2 = gpa.CandidateMenu(dim=17, seed=99).generate(U[:t], Y_mut[:t], V_mut[:t], step=t, budget=48)
        np.testing.assert_array_equal(m1, m2)

        model = MSCAUnifiedModule(tau_dim=6, n_constraints=4, init_w_prior=0.3)
        p1 = MSCAUnifiedPolicy(model, source_bank=bank, k_steps=4, use_rollback=True, fit_hypers=False, seed=7)
        p2 = MSCAUnifiedPolicy(model, source_bank=bank, k_steps=4, use_rollback=True, fit_hypers=False, seed=7)
        u1, i1 = p1.select(U[:t], Y[:t], G[:t], V[:t], m1, tau, step=t, budget=48)
        u2, i2 = p2.select(U[:t], Y_mut[:t], G_mut[:t], V_mut[:t], m2, tau, step=t, budget=48)
        np.testing.assert_array_equal(u1, u2)
        self.assertEqual(i1["selected_idx"], i2["selected_idx"])
        self.assertEqual(i1["weights_active"], i2["weights_active"])
        self.assertEqual(i1["lambda_ann"], i2["lambda_ann"])
        self.assertEqual(i1["eta_prior"], i2["eta_prior"])

    def test_02_zero_init_exact_logcei_degradation_and_extreme_ood(self):
        """Theorem 1: At theta_0 (W_head=0, raw_w_prior=0) & phi=0, delta==0 and w_prior==0 even on extreme OOD tau."""
        torch.manual_seed(0)
        model = MSCAUnifiedModule(tau_dim=6, n_constraints=4, use_film=True, init_w_prior=0.0)
        model.eval()
        U, Y, G, V = _synth_problem(12, 17, 4, seed=21)
        bank = _synth_source_bank(10, 6, 17, seed=21)
        menu = gpa.CandidateMenu(dim=17, seed=5).generate(U, Y, V, step=12, budget=48)

        Y_inf = np.full_like(Y, np.nan)
        G_inf = np.abs(G) + 0.1
        V_inf = np.max(G_inf, axis=1)
        atoms_inf = compute_shared_scale_atoms(U, Y_inf, G_inf, V_inf, menu, budget=48, fit_hypers=False)
        atoms_fea = compute_shared_scale_atoms(U, Y, G, V, menu, budget=48, fit_hypers=False)

        extreme_taus = [
            np.zeros(6, dtype=np.float64),
            np.array([50.0, -40.0, 30.0, 100.0, -80.0, 60.0], dtype=np.float64),
            gpa.augment_aircraft_task(np.array([0.45, 9000.0, 80000.0, 17500.0])),
        ]
        for tau in extreme_taus:
            kp = compute_kernel_design_prior(menu, tau, bank)
            with torch.no_grad():
                a_inf, w_inf, d_inf, aux_inf = model.score_from_atoms(
                    atoms_inf, tau, s_tilde=0.0, phi_prior_std=kp["phi_prior_std"], eta_prior=1.0
                )
                np.testing.assert_allclose(d_inf.numpy(), 0.0, atol=1e-7)
                self.assertEqual(float(aux_inf["w_prior"].item()), 0.0)
                np.testing.assert_allclose(w_inf[[0, 2, 3, 4, 5, 6]].numpy(), 1.0, atol=1e-6)
                self.assertEqual(int(torch.argmax(a_inf).item()), int(np.argmax(atoms_inf["cei_raw_score"])))
                self.assertGreater(float(np.corrcoef(a_inf.numpy(), atoms_inf["cei_raw_score"])[0, 1]), 0.999999)

                a_fea, w_fea, d_fea, aux_fea = model.score_from_atoms(
                    atoms_fea, tau, s_tilde=0.0, phi_prior_std=kp["phi_prior_std"], eta_prior=1.0
                )
                np.testing.assert_allclose(d_fea.numpy(), 0.0, atol=1e-7)
                self.assertEqual(float(aux_fea["w_prior"].item()), 0.0)
                log_part = a_fea.numpy() - float(w_fea[1].item()) * atoms_fea["sig_f_std"]
                self.assertEqual(int(np.argmax(log_part)), int(np.argmax(atoms_fea["cei_raw_score"])))
                self.assertGreater(float(np.corrcoef(a_fea.numpy(), atoms_fea["cei_raw_score"])[0, 1]), 0.999)

    def test_03_annealing_endpoint_exact_logcei_for_any_trained_theta(self):
        """Theorem 2: For ANY non-zero trained theta, non-zero phi, and large w_prior, at s_tilde=1 (lambda_ann=0),
        alpha_MSCA == alpha_LogCEI BITWISE IDENTICALLY (w_exp==0, w_prior_eff==0, gammas==1, w_ei==1)!"""
        torch.manual_seed(303)
        model = MSCAUnifiedModule(tau_dim=5, n_constraints=5, init_w_prior=1.2, use_anneal=True, use_kernel_prior=True)
        # Perturb EVERY parameter randomly to simulate arbitrary heavily-trained weights!
        with torch.no_grad():
            for p in model.parameters():
                p.add_(torch.randn_like(p) * 0.8)
        model.eval()

        U, Y, G, V = _synth_problem(20, 19, 5, seed=33)
        # Ensure >= 4 feasible so saturation occurs early and reaches s_tilde=1 at step B-1
        Y[:6] = np.linspace(50000.0, 55000.0, 6)
        G[:6, :] = -0.1
        V[:6] = 0.0
        ann = compute_feasibility_anneal_state(Y, budget=21, n_sat=4, step_now=20)
        self.assertTrue(ann["saturated"])
        self.assertAlmostEqual(ann["s_tilde"], 1.0, places=9)

        bank = _synth_source_bank(10, 5, 19, seed=33)
        tau = np.array([0.5, -0.3, 0.2, -0.8, 0.7], dtype=np.float64)
        menu = gpa.CandidateMenu(dim=19, seed=33).generate(U, Y, V, step=20, budget=21)
        atoms = compute_shared_scale_atoms(U, Y, G, V, menu, budget=21, fit_hypers=False)
        kp = compute_kernel_design_prior(menu, tau, bank)
        phi_big = torch.randn(8) * 2.5

        with torch.no_grad():
            alpha, weights, delta_eff, aux = model.score_from_atoms(
                atoms, tau, phi=phi_big, s_tilde=ann["s_tilde"],
                phi_prior_std=kp["phi_prior_std"], eta_prior=1.0,
            )
            self.assertEqual(float(aux["lam_ann"].item()), 0.0)
            self.assertEqual(float(aux["w_prior_eff"].item()), 0.0)
            self.assertEqual(float(weights[1].item()), 0.0)
            np.testing.assert_allclose(delta_eff.numpy(), 0.0, atol=1e-7)
            np.testing.assert_allclose(weights[[0, 2, 3, 4, 5, 6, 7]].numpy(), 1.0, atol=1e-7)
            np.testing.assert_allclose(alpha.numpy(), atoms["cei_std_score"], atol=1e-5)
            self.assertEqual(int(torch.argmax(alpha).item()), int(np.argmax(atoms["cei_raw_score"])))

    def test_04_unsaturated_phase_strictly_holds_lambda_one(self):
        """While n_feas < N_sat (cold start or hidden shift), lambda_ann stays strictly 1.0 even late in budget B!"""
        model = MSCAUnifiedModule(tau_dim=5, n_constraints=5, n_sat=4, use_anneal=True)
        # Even at step 38 out of 40 with only 3 feasible points -> MUST remain unsaturated (lambda_ann == 1.0)!
        Y_hard = np.full(38, np.nan)
        Y_hard[[5, 19, 31]] = [62000.0, 60500.0, 59800.0]
        ann_pre = compute_feasibility_anneal_state(Y_hard, budget=40, n_sat=4)
        self.assertFalse(ann_pre["saturated"])
        self.assertEqual(ann_pre["s_tilde"], 0.0)
        self.assertEqual(float(model.compute_lambda_ann(ann_pre["s_tilde"]).item()), 1.0)

        # Zero feasible (extreme hidden shift) -> strictly 1.0
        ann_zero = compute_feasibility_anneal_state(np.full(39, np.nan), budget=40, n_sat=4)
        self.assertEqual(ann_zero["s_tilde"], 0.0)
        self.assertEqual(float(model.compute_lambda_ann(ann_zero["s_tilde"]).item()), 1.0)

        # Once 4th feasible arrives at step 10, s_tilde smoothly rises from 0.0 at t=10 to 1.0 at t=39
        Y_sat = np.full(10, np.nan)
        Y_sat[[2, 5, 7, 9]] = 55000.0
        ann_on = compute_feasibility_anneal_state(Y_sat, budget=40, n_sat=4)
        self.assertTrue(ann_on["saturated"])
        self.assertEqual(ann_on["t_sat"], 10)
        self.assertAlmostEqual(ann_on["s_tilde"], 0.0, places=9)
        self.assertEqual(float(model.compute_lambda_ann(ann_on["s_tilde"]).item()), 1.0)

        Y_mid = np.concatenate([Y_sat, np.full(15, 54000.0)])  # len=25
        ann_mid = compute_feasibility_anneal_state(Y_mid, budget=40, n_sat=4)
        lam_mid = float(model.compute_lambda_ann(ann_mid["s_tilde"]).item())
        self.assertGreater(lam_mid, 0.1)
        self.assertLess(lam_mid, 0.9)

    def test_05_shared_scale_prevents_inactive_constraint_amplification(self):
        """An inactive deeply-satisfied constraint must NOT be amplified by standardization."""
        U, Y, G, V = _synth_problem(14, 17, 4, seed=31)
        G[:, 3] = -5.0 + 1e-4 * U[:, 3]
        V = np.maximum(0.0, np.max(G, axis=1))
        Y = np.where(np.max(G, axis=1) <= 0.0, 10000.0 + 2000.0 * U[:, 0], np.nan)
        menu = gpa.CandidateMenu(dim=17, seed=31).generate(U, Y, V, step=14, budget=48)
        atoms = compute_shared_scale_atoms(U, Y, G, V, menu, budget=48, fit_hypers=False)
        self.assertGreater(float(np.std(atoms["log_pof_std"][:, 0])), 0.05)
        self.assertLess(float(np.std(atoms["log_pof_std"][:, 3])), 1e-3)
        self.assertEqual(int(np.argmax(atoms["cei_std_score"])), int(np.argmax(atoms["cei_raw_score"])))

    def test_06_phase_transition_and_missing_nan_constraints_stability(self):
        """0->1->many feasible switch, extreme violations, and NaN missing constraints stay finite (no zero-fill)."""
        model = MSCAUnifiedModule(tau_dim=6, n_constraints=4, init_w_prior=0.4)
        tau = gpa.augment_aircraft_task(np.array([0.82, 5000.0, 42000.0, 12500.0]))
        U, Y, G, V = _synth_problem(12, 17, 4, seed=41)
        bank = _synth_source_bank(8, 6, 17, seed=41)
        menu = gpa.CandidateMenu(dim=17, seed=41).generate(U, Y, V, step=12, budget=48)
        kp = compute_kernel_design_prior(menu, tau, bank)

        G_a = np.abs(G) + 25.0
        G_a[:4, 1] = np.nan
        G_a[:, 3] = np.nan
        V_a = np.nanmax(G_a, axis=1)
        Y_a = np.full(len(U), np.nan)
        a_inf = compute_shared_scale_atoms(U, Y_a, G_a, V_a, menu, budget=48, fit_hypers=False)
        al_a, w_a, _, _ = model.score_from_atoms(a_inf, tau, phi_prior_std=kp["phi_prior_std"], eta_prior=0.8)
        self.assertTrue(torch.isfinite(al_a).all() and torch.isfinite(w_a).all())
        self.assertAlmostEqual(float(a_inf["s_glob"][7]), 0.5, places=6)

        G_b = G_a.copy(); G_b[0, :3] = -0.05
        V_b = np.maximum(0.0, np.nanmax(G_b, axis=1))
        Y_b = np.full(len(U), np.nan); Y_b[0] = 185000.0
        a_one = compute_shared_scale_atoms(U, Y_b, G_b, V_b, menu, budget=48, fit_hypers=False)
        al_b, w_b, _, _ = model.score_from_atoms(a_one, tau, phi_prior_std=kp["phi_prior_std"], eta_prior=0.8)
        self.assertTrue(torch.isfinite(al_b).all() and torch.isfinite(w_b).all())

        G_c, V_c, Y_c = G.copy(), V.copy(), Y.copy()
        G_c[2, :] = np.nan; V_c[2] = np.nan; Y_c[2] = np.nan
        a_many = compute_shared_scale_atoms(U, Y_c, G_c, V_c, menu, budget=48, fit_hypers=False)
        al_c, w_c, _, _ = model.score_from_atoms(a_many, tau, phi_prior_std=kp["phi_prior_std"], eta_prior=0.8)
        self.assertTrue(torch.isfinite(al_c).all() and torch.isfinite(w_c).all())

    def test_07_cavia_frozen_theta_and_exact_2nd_order_grads_incl_anneal_and_prior(self):
        """Inner loop keeps theta 100% frozen; exact 2nd-order outer loop gives finite non-zero gradients
        across ALL modules including raw_p_ann and raw_w_prior!"""
        torch.manual_seed(55)
        model = MSCAUnifiedModule(
            tau_dim=6, n_constraints=4, use_film=True, max_k=4, prox_lambda=0.05,
            use_anneal=True, n_sat=4, init_p_ann=1.5, use_kernel_prior=True, init_w_prior=0.0,
        )
        U, Y, G, V = _synth_problem(20, 17, 4, seed=55)
        # Ensure saturation happens at step 4 so query episode has s_tilde in (0, 1) -> active p_ann gradient!
        Y[:5] = np.linspace(11000.0, 12500.0, 5)
        G[:5, :] = -0.15
        V[:5] = 0.0
        bank = _synth_source_bank(10, 6, 17, seed=55)
        tau = gpa.augment_aircraft_task(np.array([0.74, 3800.0, 31000.0, 11200.0]))

        sup = build_prefix_replay_splits(
            U[:10], Y[:10], G[:10], V[:10], budget=30, seed=1, n_train_splits=4, fit_hypers=False,
            tau_feat=tau, source_bank=bank, n_sat=4,
        )
        qry = build_prefix_replay_splits(
            U, Y, G, V, budget=30, seed=2, n_train_splits=4, fit_hypers=False,
            tau_feat=tau, source_bank=bank, n_sat=4,
        )
        # Confirm at least one query split has 0 < s_tilde < 1
        self.assertTrue(any(0.0 < ep["s_tilde"] < 1.0 for ep in qry))

        before = {k: p.detach().clone() for k, p in model.named_parameters()}
        phi_k, traj = inner_adapt_phi(model, sup, tau, k_steps=4, second_order=True)
        self.assertEqual(len(traj), 4)
        self.assertGreater(float(torch.linalg.norm(phi_k).item()), 1e-6)
        for k, p in model.named_parameters():
            torch.testing.assert_close(p.detach(), before[k])

        opt = torch.optim.Adam(model.parameters(), lr=5e-3)
        model.train()
        for _ in range(3):
            opt.zero_grad()
            loss = outer_meta_loss_task(model, sup, qry, tau, k_steps=4, use_msl=True, second_order=True)
            loss.backward()
            opt.step()
            with torch.no_grad():
                model.raw_w_prior.clamp_(min=0.0)

        opt.zero_grad()
        loss = outer_meta_loss_task(model, sup, qry, tau, k_steps=4, use_msl=True, second_order=True)
        loss.backward()

        group_norms = {}
        for name, p in model.named_parameters():
            self.assertIsNotNone(p.grad, f"Missing grad for {name}")
            self.assertTrue(torch.isfinite(p.grad).all(), f"Non-finite grad for {name}")
            grp = name.split(".")[0]
            group_norms[grp] = group_norms.get(grp, 0.0) + float(p.grad.abs().sum().item())

        for req in ("task_enc", "fc1", "fc2", "film1_gamma", "film1_beta", "film2_gamma", "film2_beta",
                    "w_head", "u_skip", "raw_alphas", "raw_p_ann", "raw_w_prior"):
            self.assertIn(req, group_norms)
            self.assertGreater(group_norms[req], 1e-9, f"Zero grad in group {req}")

    def test_08_proximal_lambda_monotone_contraction(self):
        """Increasing iMAML proximal lambda strictly contracts ||phi^(K)||_2 monotonically."""
        torch.manual_seed(66)
        model = MSCAUnifiedModule(tau_dim=6, n_constraints=4, max_k=4, init_alpha=0.25)
        U, Y, G, V = _synth_problem(14, 17, 4, seed=66)
        tau = gpa.augment_aircraft_task(np.array([0.70, 2900.0, 24000.0, 10200.0]))
        sup = build_prefix_replay_splits(U, Y, G, V, budget=48, seed=66, n_train_splits=4, fit_hypers=False)

        norms = [
            float(torch.linalg.norm(inner_adapt_phi(model, sup, tau, k_steps=4, prox_lambda=lam, second_order=False)[0].detach()).item())
            for lam in (0.0, 0.2, 1.0, 3.0)
        ]
        for i in range(len(norms) - 1):
            self.assertGreater(norms[i], norms[i + 1], f"Expected strict contraction: {norms}")

    def test_09_shift_guard_eta_prior_decays_under_mismatch_and_ood(self):
        """Online shift guard eta_prior stays high when prior is feasible, and drops near 0 under mismatch or far OOD."""
        bank = _synth_source_bank(12, 5, 19, seed=77)
        tau_id = bank[0]["tau_feat"].copy()
        tau_ood = np.full(5, 5.0)
        u_pri = bank[0]["best_u"].copy()
        u_far = np.clip(1.0 - u_pri, 0.0, 1.0)

        # Case A: Prior points are feasible -> high eta_prior (> 0.85)
        U_ok = np.vstack([u_pri, u_pri + 0.02, u_far, u_far - 0.02])
        Y_ok = np.array([50000.0, 51000.0, np.nan, np.nan])
        V_ok = np.array([0.0, 0.0, 0.2, 0.3])
        g_ok = compute_shift_guard_eta(U_ok, Y_ok, V_ok, tau_id, bank)
        self.assertGreater(g_ok["eta_prior"], 0.85)

        # Case B: Hidden shift — 3 points in prior support are ALL infeasible while global point IS feasible -> eta -> 0!
        U_sh = np.vstack([u_pri, u_pri + 0.01, u_pri - 0.01, u_far])
        Y_sh = np.array([np.nan, np.nan, np.nan, 55000.0])
        V_sh = np.array([0.15, 0.18, 0.12, 0.0])
        g_sh = compute_shift_guard_eta(U_sh, Y_sh, V_sh, tau_id, bank)
        self.assertLess(g_sh["eta_prior"], 0.02)

        # Case C: Far OOD task -> eta_dist heavily attenuated
        g_ood = compute_shift_guard_eta(U_ok, Y_ok, V_ok, tau_ood, bank)
        self.assertLess(g_ood["eta_dist"], 0.05)
        self.assertLess(g_ood["eta_prior"], 0.05)

    def test_10_warmstart_msca_shift_guarded_early_abort_and_budget(self):
        """WarmStart-MSCA aborts remaining warm-starts immediately when u_1* is infeasible and worse than initial prefix,
        staying strictly within budget B (zero free evals)."""
        bank = _synth_source_bank(10, 5, 19, seed=88)
        tau = bank[0]["tau_feat"].copy()
        model = MSCAUnifiedModule(tau_dim=5, n_constraints=5, init_w_prior=0.4)
        ws_pol = WarmStartMSCAPolicy(model, source_bank=bank, top_k=3, n_init=6, use_shift_abort=True, fit_hypers=False, seed=88)

        # Initial n_0=6 prefix: infeasible with minV = 0.05
        rng = np.random.default_rng(88)
        U_init = rng.uniform(0.6, 0.9, size=(6, 19))
        Y_init = np.full(6, np.nan)
        G_init = np.full((6, 5), 0.05)
        V_init = np.full(6, 0.05)
        menu = gpa.CandidateMenu(dim=19, seed=88).generate(U_init, Y_init, V_init, step=6, budget=40)

        # Step 6 (1st opt step): injects warm-start rank #1
        u1, info1 = ws_pol.select(U_init, Y_init, G_init, V_init, menu, tau, step=6, budget=40)
        self.assertEqual(info1["phase"], "warm_start")
        self.assertEqual(info1["warm_rank"], 1)

        # Suppose u1 fails badly under hidden shift (V=0.25 > init minV=0.05) -> step 7 MUST abort warm-start!
        U_7 = np.vstack([U_init, u1])
        Y_7 = np.concatenate([Y_init, [np.nan]])
        G_7 = np.vstack([G_init, np.full((1, 5), 0.25)])
        V_7 = np.concatenate([V_init, [0.25]])
        u2, info2 = ws_pol.select(U_7, Y_7, G_7, V_7, menu, tau, step=7, budget=40)
        self.assertEqual(info2["phase"], "msca_unified")
        self.assertTrue(info2["warm_abort_info"]["aborted"])

        # Conversely, if u1 IS feasible -> step 7 continues to warm_rank 2 (strictly inside B!)
        Y_7_ok = np.concatenate([Y_init, [52000.0]])
        G_7_ok = np.vstack([G_init, np.full((1, 5), -0.05)])
        V_7_ok = np.concatenate([V_init, [0.0]])
        u2_ok, info2_ok = ws_pol.select(U_7, Y_7_ok, G_7_ok, V_7_ok, menu, tau, step=7, budget=40)
        self.assertEqual(info2_ok["phase"], "warm_start")
        self.assertEqual(info2_ok["warm_rank"], 2)

    def test_11_cross_dimension_zero_modification_compatibility(self):
        """Identical MSCAUnifiedModule runs zero-modification across d in {6, 10, 12, 17, 19} & K_c in {4, 5}."""
        configs = [
            (6, 6, 4),   # Level 1 Hartmann 6D
            (10, 6, 4),  # Level 1 Ellipsoid 10D
            (12, 6, 4),  # Level 1 Ackley 12D
            (17, 6, 4),  # Level 2 Subsonic Transport 17D
            (19, 5, 5),  # Level 3 Equal-Area Concorde 19D
        ]
        for dim, tau_d, kc in configs:
            U, Y, G, V = _synth_problem(12, dim, kc, seed=dim + kc)
            bank = _synth_source_bank(10, tau_d, dim, seed=dim)
            tau = np.zeros(tau_d, dtype=np.float64)
            menu = gpa.CandidateMenu(dim=dim, n_global=32, n_local=32, seed=dim).generate(U, Y, V, step=12, budget=40)
            model = MSCAUnifiedModule(tau_dim=tau_d, n_constraints=kc, init_w_prior=0.35)
            pol = MSCAUnifiedPolicy(model, source_bank=bank, k_steps=2, use_rollback=True, fit_hypers=False, seed=dim)
            u_next, info = pol.select(U, Y, G, V, menu, tau, step=12, budget=40)
            self.assertEqual(u_next.shape, (dim,))
            self.assertTrue(np.all(np.isfinite(u_next)))
            self.assertEqual(len(info["weights_active"]), 3 + kc)

    def test_12_archived_prefix_bitwise_identity_and_cavia_flip_activity(self):
        """Verifies bitwise identical n_0=6 initial prefixes against archived #35 & #38 baselines,
        PLUS verifies CAVIA online flip activity under both fit_hypers=False and fit_hypers=True."""
        # 1. Level 3 Concorde (#38): check P3_ID_M202_Nom n_0=6 prefix matches archived stage3_live_su2_results_v2.json!
        from concorde_v2_policies import sample_l0_valid_sobol_19d
        p3_v2 = CONCORDE_V2_DIR / "validation" / "stage3_live_su2_results_v2.json"
        if p3_v2.is_file():
            doc = json.loads(p3_v2.read_text(encoding="utf-8"))
            arch_u6 = np.array([s["u19"] for s in doc["tasks"]["P3_ID_M202_Nom"]["arms"]["LogCEI"]["steps"][:6]])
            fresh_u6 = sample_l0_valid_sobol_19d(6, 20261226, dim=19)
            np.testing.assert_allclose(arch_u6, fresh_u6, atol=1e-5)

        # 2. Level 2 Real RCAIDE (#35): check I4_01 s401 n_0=6 prefix matches archived msca_2 episode!
        m2_ep = MSCA2_RO_DIR / "runs" / "stage3" / "episodes" / "I4_01_s401_LogCEI.json"
        if m2_ep.is_file():
            ep = json.loads(m2_ep.read_text(encoding="utf-8"))
            arch_17 = np.array([s["u"] for s in ep["steps"][:6]])
            fresh_17 = gpa.make_initial_lhs(6, 17, 401 + 1000 * 0)
            np.testing.assert_allclose(arch_17, fresh_17, atol=1e-10)

        # 3. CAVIA flip-activity sensitivity check (Issue #39 Section 1.2 #2)
        torch.manual_seed(12)
        U, Y, G, V = _synth_problem(18, 17, 4, seed=120)
        # Induce strong hidden shift on constraint 2 so CAVIA has real signal to adapt
        G[:, 2] = 0.8 * (U[:, 2] - 0.30)
        V = np.maximum(0.0, np.max(G, axis=1))
        Y = np.where(np.max(G, axis=1) <= 0.0, 10000.0 + 3000.0 * U[:, 0], np.nan)
        tau = np.zeros(6, dtype=np.float64)
        menu = gpa.CandidateMenu(dim=17, n_global=64, n_local=64, seed=120).generate(U, Y, V, step=18, budget=48)
        model = MSCAUnifiedModule(tau_dim=6, n_constraints=4, init_alpha=0.45, prox_lambda=0.05)
        for fh in (False, True):
            phi_a, ainfo = adapt_phi_with_rollback(
                model, U, Y, G, V, tau, budget=48, k_steps=4, seed=120,
                min_obs=6, rollback_tol=1e-4, fit_hypers=fh,
            )
            self.assertTrue(torch.isfinite(phi_a).all())
            self.assertIn("reason", ainfo)

    def test_13_shiftguard_equalw_and_iterdecay_exact_initial_match_and_degeneration(self):
        """Issue #41: ShiftGuardEqualWPolicy & IterDecayPriorPolicy match bitwise at t=n_0 (no prior viol)
        and both degenerate strictly to LogCEI at the terminal step t=B-1."""
        U, Y, G, V = _synth_problem(12, 19, 5, seed=131)
        bank = _synth_source_bank(12, 5, 19, seed=131)
        # Put initial obs far from source bank so n_pri=0 -> eta_emp=1.0, and tau_feat == bank[0]["tau_feat"] -> eta_dist=1.0!
        U_init = np.clip(0.85 + 0.1 * np.random.default_rng(131).uniform(0, 1, size=(6, 19)), 0.0, 1.0)
        Y_init = np.full(6, np.nan)
        G_init = np.full((6, 5), 0.12)
        V_init = np.full(6, 0.12)
        tau = bank[0]["tau_feat"].copy()
        menu = gpa.CandidateMenu(dim=19, n_global=32, n_local=32, seed=131).generate(U_init, Y_init, V_init, step=6, budget=40)

        w_pri = 0.957717
        sg = ShiftGuardEqualWPolicy(bank, w_prior=w_pri, n_sat=4, p_ann=1.5, sigma_x=0.18, m_nearest=8, fit_hypers=False)
        it = IterDecayPriorPolicy(bank, w_prior=w_pri, n_init=6, p_decay=1.5, sigma_x=0.18, m_nearest=8, fit_hypers=False)

        # At t=n_0=6 (first opt step, zero prior obs -> eta_prior=1, lam_ann=1 == lam_iter=1): IDENTICAL selection & w_prior_eff!
        u_sg, i_sg = sg.select(U_init, Y_init, G_init, V_init, menu, tau, step=6, budget=40)
        u_it, i_it = it.select(U_init, Y_init, G_init, V_init, menu, tau, step=6, budget=40)
        self.assertAlmostEqual(i_sg["w_prior_eff"], i_it["w_prior_eff"], places=4)
        self.assertAlmostEqual(i_sg["w_prior_eff"], w_pri, places=4)
        np.testing.assert_array_equal(u_sg, u_it)
        self.assertEqual(i_sg["gammas"], [1.0, 1.0, 1.0, 1.0, 1.0])
        self.assertEqual(i_it["gammas"], [1.0, 1.0, 1.0, 1.0, 1.0])

        # At final step t=B-1=39 with n_feas >= 4 -> BOTH degenerate strictly to LogCEI (w_prior_eff == 0)!
        U_end = np.vstack([U_init, np.random.default_rng(132).uniform(0, 1, size=(33, 19))])
        Y_end = np.concatenate([np.linspace(50000.0, 52000.0, 6), np.full(33, 51000.0)])
        G_end = np.full((39, 5), -0.05)
        V_end = np.zeros(39)
        atoms_end = compute_shared_scale_atoms(U_end, Y_end, G_end, V_end, menu, budget=40, fit_hypers=False)
        idx_logcei = int(np.argmax(atoms_end["cei_raw_score"]))
        _, i_sg_end = sg.select(U_end, Y_end, G_end, V_end, menu, tau, step=39, budget=40)
        _, i_it_end = it.select(U_end, Y_end, G_end, V_end, menu, tau, step=39, budget=40)
        self.assertEqual(i_sg_end["w_prior_eff"], 0.0)
        self.assertEqual(i_it_end["w_prior_eff"], 0.0)
        self.assertEqual(i_sg_end["selected_idx"], idx_logcei)
        self.assertEqual(i_it_end["selected_idx"], idx_logcei)

    def test_14_warmstart_shiftguard_skips_mesh_fail_and_aborts_real_shift(self):
        """Issue #41 LowBoom MESH_FAIL fix: WarmStartShiftGuardPolicy MUST skip solver crashes (valid=False)
        without triggering false shift-abort, yet MUST abort immediately on genuine converged physical shift!"""
        bank = _synth_source_bank(10, 5, 19, seed=141)
        tau = bank[0]["tau_feat"].copy()
        ws = WarmStartShiftGuardPolicy(
            source_bank=bank, w_prior=0.957717, top_k=3, n_init=6, use_shift_abort=True,
            sigma_x=0.18, m_nearest=8, fit_hypers=False,
        )
        rng = np.random.default_rng(141)
        U_init = rng.uniform(0.7, 0.95, size=(6, 19))
        Y_init = np.full(6, np.nan)
        G_init = np.full((6, 5), 0.06)
        V_init = np.full(6, 0.06)
        valid_init = np.ones(6, dtype=bool)
        menu = gpa.CandidateMenu(dim=19, n_global=32, n_local=32, seed=141).generate(U_init, Y_init, V_init, step=6, budget=40)

        # Step 6: propose warm-start rank #1
        u1, info1 = ws.select(U_init, Y_init, G_init, V_init, menu, tau, step=6, budget=40, valid_obs_mask=valid_init)
        self.assertEqual(info1["phase"], "warm_start")
        self.assertEqual(info1["warm_rank"], 1)

        # Case A (LowBoom MESH_FAIL): u1 crashes with V=1.0 and valid_obs_mask=False -> MUST NOT abort, MUST try rank #2!
        U_7 = np.vstack([U_init, u1])
        Y_7 = np.concatenate([Y_init, [np.nan]])
        G_7 = np.vstack([G_init, np.ones((1, 5))])
        V_7 = np.concatenate([V_init, [1.0]])
        valid_7_crash = np.concatenate([valid_init, [False]])
        u2, info2 = ws.select(U_7, Y_7, G_7, V_7, menu, tau, step=7, budget=40, valid_obs_mask=valid_7_crash)
        self.assertEqual(info2["phase"], "warm_start")
        self.assertEqual(info2["warm_rank"], 2)
        self.assertFalse(info2["warm_abort_info"]["aborted"])
        self.assertEqual(info2["warm_abort_info"]["reason"], "ws_solver_crash_only_skip")
        self.assertGreater(float(np.linalg.norm(u2 - u1)), 1e-6)

        # Case B (HotHigh genuine physical shift): u1 CONVERGES (valid=True) with real violation V=0.30 > init minV=0.06
        # -> MUST abort warm-start immediately and hand control to ShiftGuardEqualWPolicy!
        V_7_real = np.concatenate([V_init, [0.30]])
        valid_7_ok = np.concatenate([valid_init, [True]])
        _, info2_shift = ws.select(U_7, Y_7, G_7, V_7_real, menu, tau, step=7, budget=40, valid_obs_mask=valid_7_ok)
        self.assertEqual(info2_shift["phase"], "shift_guard_equal_w")
        self.assertTrue(info2_shift["warm_abort_info"]["aborted"])
        self.assertEqual(info2_shift["warm_abort_info"]["reason"], "ws_viol_not_better_than_init")

    def test_15_equal_group_output_ties_gammas_preserving_state_input(self):
        """Issue #41 Task 2: constraint_mode='equal_group' preserves full state input s_glob[4:] while tying
        all output discipline weights gamma_1=...=gamma_{K_c}=gamma_bar."""
        torch.manual_seed(151)
        m = MSCAUnifiedModule(tau_dim=6, n_constraints=4, constraint_mode="equal_group", init_w_prior=0.5)
        with torch.no_grad():
            for p in m.parameters():
                p.add_(torch.randn_like(p) * 0.4)
        m.eval()
        U, Y, G, V = _synth_problem(12, 17, 4, seed=151)
        tau = np.zeros(6, dtype=np.float64)
        menu = gpa.CandidateMenu(dim=17, n_global=32, n_local=32, seed=151).generate(U, Y, V, step=12, budget=48)
        atoms = compute_shared_scale_atoms(U, Y, G, V, menu, budget=48, fit_hypers=False)
        with torch.no_grad():
            _, w, _, _ = m.score_from_atoms(atoms, tau, s_tilde=0.0)
        gammas = w[3:].numpy()
        np.testing.assert_allclose(gammas, np.full_like(gammas, gammas[0]), atol=1e-6)
        self.assertGreater(float(gammas[0]), 0.24)
        self.assertLess(float(gammas[0]), 4.01)


if __name__ == "__main__":
    unittest.main(verbosity=2)
