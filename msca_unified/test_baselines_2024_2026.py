# -*- coding: utf-8 -*-
"""Mandatory unit tests for Stage 1b 2024-2026 Modern BO Baselines (`baselines_2024_2026.py`).

Tests:
  1. Hvarfner (ICML 2024) sqrt(D) lengthscale prior mode & fitted MAP lengthscales increase monotonically with D.
  2. Analytic gradient of DimScaledARDGP negative log posterior matches central finite differences (< 1e-5 rel err).
  3. Exact degeneration of IterDecay_Prior_LogCEI at t = B: lambda_iter(B) == 0 -> bit-for-bit identical argmax to LogCEI.
  4. IterDecay_Prior_LogCEI decreases monotonically with t and stays positive for t < B (ignores feasibility saturation!).
  5. Cross-dimensional compatibility of LogCEI_DimScaled, IterDecay_Prior_LogCEI, and MSCA_Unified_DimScaled
     across D in {6, 10, 12, 17, 19} and K_c in {4, 5}, including NaN-safe constraint handling.
"""
from __future__ import annotations

import math
from pathlib import Path
import sys

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from baselines_2024_2026 import (
    DimScaledARDGP,
    IterDecayPriorLogCEIPolicy,
    LogCEIDimScaledPolicy,
    MSCAUnifiedDimScaledPolicy,
    compute_shared_scale_atoms_dimscaled,
    hvarfner_prior_params,
)
from msca_core import MSCAUnifiedModule, compute_shared_scale_atoms


def test_hvarfner_prior_monotonic_in_dim():
    """Verify Hvarfner (ICML 2024) prior mu_D, mode_l, and fitted ARD lengthscale grow monotonically with D."""
    dims = [4, 6, 10, 17, 19]
    modes = [hvarfner_prior_params(d)[2] for d in dims]
    for a, b in zip(modes[:-1], modes[1:]):
        assert b > a, f"Prior mode not monotonic: {modes}"
    # Exact sqrt(D) scaling check
    assert abs(modes[-1] / modes[0] - math.sqrt(dims[-1] / dims[0])) < 1e-12

    # Verify fitted MAP lengthscales on pure white-noise y (data uninformative -> shrinks toward prior mode!)
    rng = np.random.default_rng(123)
    fitted_means = []
    for d in [4, 12, 19]:
        X = rng.uniform(0.0, 1.0, size=(12, d))
        y = rng.normal(0.0, 1.0, size=12)
        gp = DimScaledARDGP(fit_hypers=True).fit(X, y)
        assert gp.ls.shape == (d,)
        assert np.all(np.isfinite(gp.ls)) and np.all(gp.ls > 0.0)
        fitted_means.append(float(np.median(gp.ls)))
    assert fitted_means[0] < fitted_means[1] < fitted_means[2], f"Fitted MAP ls not monotonic with D: {fitted_means}"


def test_dimscaled_ard_gp_analytic_gradient():
    """Verify analytic gradient of DimScaledARDGP negative log posterior vs central finite differences."""
    rng = np.random.default_rng(7)
    n, d = 14, 7
    X = rng.uniform(0.0, 1.0, size=(n, d))
    y = np.sin(2.0 * X[:, 0]) + 0.5 * X[:, 1] ** 2 - 0.3 * X[:, 2]
    yn = (y - np.mean(y)) / np.std(y)
    diff = X[:, None, :] - X[None, :, :]
    diff2 = diff * diff
    mu_d, sig0, mode_l = hvarfner_prior_params(d)

    theta = np.concatenate([
        np.log(mode_l) + rng.uniform(-0.4, 0.4, size=d),
        np.array([0.2, math.log(5e-3)]),
    ])
    val0, grad_a = DimScaledARDGP._neg_log_posterior_and_grad(theta, diff2, yn, mu_d, sig0 * sig0)
    assert math.isfinite(val0) and np.all(np.isfinite(grad_a))

    eps = 1e-6
    grad_fd = np.zeros_like(theta)
    for j in range(len(theta)):
        tp = theta.copy(); tp[j] += eps
        tm = theta.copy(); tm[j] -= eps
        vp, _ = DimScaledARDGP._neg_log_posterior_and_grad(tp, diff2, yn, mu_d, sig0 * sig0)
        vm, _ = DimScaledARDGP._neg_log_posterior_and_grad(tm, diff2, yn, mu_d, sig0 * sig0)
        grad_fd[j] = (vp - vm) / (2.0 * eps)

    rel_err = float(np.max(np.abs(grad_a - grad_fd)) / max(float(np.max(np.abs(grad_fd))), 1.0))
    assert rel_err < 1e-5, f"Analytic gradient mismatch: rel_err={rel_err:.2e}\nana={grad_a}\nfd ={grad_fd}"


def test_iter_decay_exact_degeneration_to_logcei_at_budget():
    """Verify IterDecay_Prior_LogCEI degenerates bit-for-bit to Two-Stage LogCEI at t = B."""
    rng = np.random.default_rng(42)
    d, kc, n_obs, B = 17, 4, 18, 48
    U_obs = rng.uniform(0, 1, size=(n_obs, d))
    G_obs = rng.normal(0.0, 0.4, size=(n_obs, kc))
    V_obs = np.maximum(0.0, np.max(G_obs, axis=1))
    Y_obs = np.where(V_obs <= 0.0, rng.uniform(10.0, 20.0, size=n_obs), np.nan)
    menu = rng.uniform(0, 1, size=(64, d))
    tau = rng.normal(0, 1, size=6)
    src = [dict(task_id=f"s{i}", tau_feat=rng.normal(0, 1, size=6), best_u=rng.uniform(0, 1, size=d)) for i in range(12)]

    pol = IterDecayPriorLogCEIPolicy(src, w_prior=1.25, p_decay=1.5, fit_hypers=False)

    # Monotonic decay over t = 0..B and exact 0 at t = B
    lams = [pol.lambda_iter(t, B) for t in (0, 6, 12, 24, 36, 48)]
    assert lams[0] == 1.0 and lams[-1] == 0.0
    for a, b in zip(lams[:-1], lams[1:]):
        assert a > b

    # At t = B: scores MUST equal cei_std_score bit-for-bit -> identical argmax to raw LogCEI!
    scores_end, info_end = pol.score_menu(U_obs, Y_obs, G_obs, V_obs, menu, tau, step=B, budget=B)
    atoms = compute_shared_scale_atoms(U_obs, Y_obs, G_obs, V_obs, menu, budget=B, fit_hypers=False)
    assert info_end["lambda_iter"] == 0.0
    assert np.allclose(scores_end, atoms["cei_std_score"], atol=1e-12)
    assert int(np.argmax(scores_end)) == int(np.argmax(atoms["cei_raw_score"]))


@pytest.mark.parametrize("dim,kc,tau_dim", [(6, 4, 6), (10, 4, 6), (12, 4, 6), (17, 4, 6), (19, 5, 5)])
def test_cross_dimensional_modern_baselines_and_nan_safety(dim: int, kc: int, tau_dim: int):
    """Verify all three 2024-2026 arms run cleanly across D in {6,10,12,17,19} with NaN constraints."""
    rng = np.random.default_rng(100 + dim)
    U_obs = rng.uniform(0, 1, size=(10, dim))
    G_obs = rng.normal(0.05, 0.3, size=(10, kc))
    G_obs[0, :] = np.nan  # simulate failed evaluation
    V_obs = np.nanmax(np.maximum(0.0, G_obs), axis=1)
    V_obs[0] = np.nan
    Y_obs = np.where(np.isfinite(V_obs) & (V_obs <= 0.0), rng.uniform(5.0, 15.0, size=10), np.nan)
    menu = rng.uniform(0, 1, size=(48, dim))
    tau = rng.normal(0, 1, size=tau_dim)
    src = [dict(task_id=f"s{i}", tau_feat=rng.normal(0, 1, size=tau_dim), best_u=rng.uniform(0, 1, size=dim)) for i in range(10)]

    u1, info1 = LogCEIDimScaledPolicy(fit_hypers=True).select(U_obs, Y_obs, G_obs, V_obs, menu, tau, step=10, budget=40)
    assert u1.shape == (dim,) and np.all(np.isfinite(u1))

    u2, info2 = IterDecayPriorLogCEIPolicy(src, w_prior=0.85, fit_hypers=False).select(U_obs, Y_obs, G_obs, V_obs, menu, tau, step=10, budget=40)
    assert u2.shape == (dim,) and np.all(np.isfinite(u2)) and info2["lambda_iter"] > 0.0

    model = MSCAUnifiedModule(tau_dim=tau_dim, n_constraints=kc, use_anneal=True, use_kernel_prior=True)
    model.eval()
    u3, info3 = MSCAUnifiedDimScaledPolicy(model, source_bank=src, k_steps=2, fit_hypers=True).select(
        U_obs, Y_obs, G_obs, V_obs, menu, tau, step=10, budget=40
    )
    assert u3.shape == (dim,) and np.all(np.isfinite(u3))
    assert "lambda_ann" in info3
