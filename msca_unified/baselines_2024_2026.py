# -*- coding: utf-8 -*-
"""Stage 1b: 2024-2026 Modern BO SOTA Baselines & Orthogonal DimScaled GP Compatibility.

Implements three modern 2024-2026 baselines for fair, zero-leakage comparison on identical
(task, seed, n_0=6) prefixes and budgets B across Level 1 (6D/10D/12D Math), Level 2 (17D HGP),
and Level 3 (19D Equal-Area Concorde):

1. `LogCEI_DimScaled` (Hvarfner, Hellsten & Nardi, ICML 2024, arXiv:2402.02229; BoTorch v0.12+ default):
   - ARD Matérn-5/2 GP with sqrt(D)-scaled LogNormal lengthscale prior:
       log(l_i) ~ N(mu_0 + 0.5 * ln(D), sigma_0^2), mu_0 = sqrt(2), sigma_0 = sqrt(3)
     evaluated in lengthscale space (exact BoTorch LogNormalPrior MAP objective with analytic gradients),
     so the prior mode scales strictly as exp(sqrt(2) - 3) * sqrt(D) ~= 0.2048 * sqrt(D).
   - Paired with exact Two-Stage LogCEI (LogEI + sum LogPoF when feasible; LogEVR + sum LogPoF otherwise).

2. `IterDecay_Prior_LogCEI` (piBO / DynMeanBO Qu et al., ICLR 2026 style fixed-step prior decay):
   - Uses the EXACT SAME Train-only kernel design prior Phi_prior(x | tau) as MSCA_Unified,
   - Decays strictly by fixed iteration schedule lambda_iter(t) = max(0, 1 - t / B)^1.5
     directly added onto standardized Two-Stage LogCEI:
       alpha(x) = cei_std_score(x) + lambda_iter(t) * w_prior * Phi_prior_std(x | tau)
     (NO feasibility-saturation trigger N_sat, NO shift-guard eta_prior, NO FiLM/CAVIA/multi-constraint weights).
   - Exact degeneration theorem: at t = B, lambda_iter(B) = 0 -> alpha === LogCEI (identical argmax).

3. `MSCA_Unified_DimScaled` (Orthogonal Surrogate-Policy Compatibility Check):
   - Plugs Hvarfner (ICML 2024) DimScaledARDGP underneath the frozen MSCAUnifiedModule without
     re-training, testing whether MSCA's acquisition-policy innovations stack orthogonally with
     2024-2026 high-dimensional GP surrogate advances.
"""
from __future__ import annotations

import math
from pathlib import Path
import sys
from typing import Any

import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.optimize import minimize
from scipy.spatial.distance import cdist
import torch

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from msca_core import (
    MSCAUnifiedModule,
    adapt_phi_with_rollback,
    build_prefix_replay_splits,
    compute_feasibility_anneal_state,
    compute_kernel_design_prior,
    compute_shared_scale_atoms,
    compute_shift_guard_eta,
    gpa,
)

SQRT5 = math.sqrt(5.0)
HVARFNER_MU0 = math.sqrt(2.0)      # ICML 2024 exact default: sqrt(2)
HVARFNER_SIGMA0 = math.sqrt(3.0)   # ICML 2024 exact default: sqrt(3)


def hvarfner_prior_params(dim: int) -> tuple[float, float, float]:
    """Return (mu_D, sigma_0, mode_l) for Hvarfner et al. (ICML 2024) LogNormal(mu_D, sigma_0^2).

    In lengthscale space l_i > 0:
      -log p(l_i) = log(l_i) + (log(l_i) - mu_D)^2 / (2 * sigma_0^2) + const
    MAP mode in l_i is exp(mu_D - sigma_0^2) = exp(sqrt(2) - 3) * sqrt(D) ~= 0.20477 * sqrt(D).
    """
    d = max(int(dim), 1)
    mu_d = HVARFNER_MU0 + 0.5 * math.log(float(d))
    mode_l = math.exp(mu_d - HVARFNER_SIGMA0 ** 2)
    return mu_d, HVARFNER_SIGMA0, mode_l


def matern52_ard(x1: np.ndarray, x2: np.ndarray, lengthscales: np.ndarray, outputscale: float = 1.0) -> np.ndarray:
    ls = np.maximum(np.asarray(lengthscales, dtype=np.float64).reshape(1, -1), 1e-4)
    z1 = x1 / ls
    z2 = x2 / ls
    r = SQRT5 * cdist(z1, z2, metric="euclidean")
    return float(outputscale) * (1.0 + r + (r * r) / 3.0) * np.exp(-r)


class DimScaledARDGP:
    """ARD Matérn-5/2 GP with Hvarfner et al. (ICML 2024) sqrt(D)-scaled LogNormal lengthscale prior.

    Analytic L-BFGS-B MAP solver (exact negative log-marginal likelihood + LogNormal prior gradient).
    """

    def __init__(self, fit_hypers: bool = True, default_noise: float = 1e-4, maxiter: int = 25):
        self.fit_hypers = bool(fit_hypers)
        self.default_noise = float(default_noise)
        self.maxiter = int(maxiter)
        self.X: np.ndarray | None = None
        self.y_mean = 0.0
        self.y_std = 1.0
        self.ls: np.ndarray = np.ones(1, dtype=np.float64)
        self.os = 1.0
        self.noise = self.default_noise
        self.L = None
        self.alpha = None
        self.n = 0
        self.dim = 1

    @staticmethod
    def _cholesky(K: np.ndarray):
        n = K.shape[0]
        eye = np.eye(n, dtype=np.float64)
        for jitter in (0.0, 1e-6, 1e-5, 1e-4, 1e-3, 1e-2):
            try:
                return cho_factor(K + jitter * eye, lower=True, check_finite=False)
            except np.linalg.LinAlgError:
                continue
        diag = np.maximum(np.diag(K), 1.0)
        return cho_factor(K + 0.1 * np.diag(diag), lower=True, check_finite=False)

    @staticmethod
    def _neg_log_posterior_and_grad(
        theta: np.ndarray,
        diff2: np.ndarray,
        yn: np.ndarray,
        mu_d: float,
        sig0_sq: float,
    ) -> tuple[float, np.ndarray]:
        """Exact negative log posterior & analytic gradient w.r.t. theta = [log l_1..log l_D, log os, log noise]."""
        n, _, d = diff2.shape
        log_ls = theta[:d]
        log_os = float(theta[d])
        log_sn = float(theta[d + 1])

        inv_ls2 = np.exp(-2.0 * log_ls)
        os_ = math.exp(log_os)
        sn = math.exp(log_sn)

        # Scaled squared distances u_ij = sum_k diff2_ijk / l_k^2
        u_sum = np.tensordot(diff2, inv_ls2, axes=([2], [0]))  # (n, n)
        r = np.sqrt(np.maximum(5.0 * u_sum, 0.0))
        exp_mr = np.exp(-r)
        k_base = (1.0 + r + (r * r) / 3.0) * exp_mr
        K_sig = os_ * k_base
        K = K_sig + (sn + 1e-6) * np.eye(n, dtype=np.float64)

        try:
            c, low = cho_factor(K, lower=True, check_finite=False)
        except np.linalg.LinAlgError:
            return 1e12, np.zeros_like(theta)

        alp = cho_solve((c, low), yn, check_finite=False)
        logdet = 2.0 * float(np.sum(np.log(np.diag(c))))
        nll = 0.5 * float(np.dot(yn, alp)) + 0.5 * logdet

        # Exact Hvarfner (ICML 2024) LogNormal prior in lengthscale space + weak outputscale/noise priors
        # -log p(l_k) = log_ls_k + (log_ls_k - mu_d)^2 / (2 * sig0_sq)
        prior_ls = float(np.sum(log_ls + 0.5 * ((log_ls - mu_d) ** 2) / sig0_sq))
        # Weak outputscale prior log_os ~ N(0, 1.0) and weak noise prior toward 1e-3
        prior_os = 0.5 * (log_os ** 2)
        prior_sn = 0.1 * ((log_sn - math.log(1e-3)) ** 2)
        val = nll + prior_ls + prior_os + prior_sn

        # Analytic gradient: d(NLL)/d(theta) = -0.5 * tr((alp alp^T - K^-1) dK/dtheta)
        K_inv = cho_solve((c, low), np.eye(n, dtype=np.float64), check_finite=False)
        W = np.outer(alp, alp) - K_inv  # (n, n)

        # dK/d(log_ls_k) = os_ * (5/3) * (1 + r) * exp(-r) * (diff2_ijk / ls_k^2)
        C = os_ * (5.0 / 3.0) * (1.0 + r) * exp_mr
        WC = W * C  # (n, n)
        # sum_{i,j} WC_ij * diff2_ijk * inv_ls2_k
        grad_ls = -0.5 * np.tensordot(WC, diff2, axes=([0, 1], [0, 1])) * inv_ls2
        grad_ls += 1.0 + (log_ls - mu_d) / sig0_sq

        grad_os = -0.5 * float(np.sum(W * K_sig)) + log_os
        grad_sn = -0.5 * sn * float(np.trace(W)) + 0.2 * (log_sn - math.log(1e-3))

        grad = np.empty_like(theta)
        grad[:d] = grad_ls
        grad[d] = grad_os
        grad[d + 1] = grad_sn
        return float(val), grad

    def fit(self, X: np.ndarray, y: np.ndarray) -> "DimScaledARDGP":
        X = np.asarray(X, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        mask = np.isfinite(y)
        X = X[mask]
        y = y[mask]
        self.n = len(y)
        self.dim = X.shape[1] if X.ndim == 2 else 1
        mu_d, sig0, mode_l = hvarfner_prior_params(self.dim)
        self.ls = np.full(self.dim, mode_l, dtype=np.float64)
        self.os = 1.0
        self.noise = self.default_noise
        if self.n == 0:
            self.X = None
            self.y_mean = 0.0
            self.y_std = 1.0
            self.L = None
            self.alpha = None
            return self

        self.X = X.copy()
        self.y_mean = float(np.mean(y))
        std = float(np.std(y))
        self.y_std = std if std > 1e-8 else 1.0
        yn = (y - self.y_mean) / self.y_std

        if self.fit_hypers and self.n >= 4 and std > 1e-8:
            diff = self.X[:, None, :] - self.X[None, :, :]  # (n, n, d)
            diff2 = diff * diff
            d = self.dim
            sig0_sq = sig0 * sig0
            x0 = np.concatenate([
                np.full(d, math.log(mode_l), dtype=np.float64),
                np.array([0.0, math.log(1e-3)], dtype=np.float64),
            ])
            lo_ls = math.log(0.02 * math.sqrt(d))
            hi_ls = math.log(20.0 * math.sqrt(d))
            bounds = [(lo_ls, hi_ls)] * d + [
                (math.log(0.05), math.log(20.0)),
                (math.log(1e-5), math.log(0.5)),
            ]
            res = minimize(
                self._neg_log_posterior_and_grad,
                x0,
                args=(diff2, yn, mu_d, sig0_sq),
                jac=True,
                method="L-BFGS-B",
                bounds=bounds,
                options={"maxiter": self.maxiter},
            )
            if np.isfinite(res.fun) and np.all(np.isfinite(res.x)):
                self.ls = np.exp(res.x[:d])
                self.os = float(math.exp(res.x[d]))
                self.noise = float(math.exp(res.x[d + 1]))

        K = matern52_ard(self.X, self.X, self.ls, self.os) + (self.noise + 1e-6) * np.eye(self.n, dtype=np.float64)
        self.L = self._cholesky(K)
        self.alpha = cho_solve(self.L, yn, check_finite=False)
        return self

    def predict(self, X_cand: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        X_cand = np.asarray(X_cand, dtype=np.float64)
        m = len(X_cand)
        if self.n == 0 or self.X is None:
            return np.full(m, self.y_mean, dtype=np.float64), np.full(m, self.y_std, dtype=np.float64)
        K_star = matern52_ard(self.X, X_cand, self.ls, self.os)
        mu_n = K_star.T @ self.alpha
        v = cho_solve(self.L, K_star, check_finite=False)
        var_n = np.maximum(self.os - np.sum(K_star * v, axis=0), 1e-10)
        return self.y_mean + self.y_std * mu_n, self.y_std * np.sqrt(var_n)


def compute_shared_scale_atoms_dimscaled(
    U_obs: np.ndarray,
    Y_obs: np.ndarray,
    G_obs: np.ndarray,
    V_obs: np.ndarray,
    U_cand: np.ndarray,
    budget: int,
    fit_hypers: bool = True,
    eps: float = 1e-6,
) -> dict[str, Any]:
    """Exact mirror of `compute_shared_scale_atoms` using Hvarfner (ICML 2024) DimScaledARDGP."""
    U_obs = np.asarray(U_obs, dtype=np.float64)
    Y_obs = np.asarray(Y_obs, dtype=np.float64)
    G_obs = np.asarray(G_obs, dtype=np.float64)
    V_obs = np.asarray(V_obs, dtype=np.float64)
    U_cand = np.asarray(U_cand, dtype=np.float64)

    t = len(U_obs)
    M = len(U_cand)
    K_c = G_obs.shape[1]
    feas_mask = np.isfinite(Y_obs)
    n_feas = int(feas_mask.sum())
    i_feas = 1.0 if n_feas > 0 else 0.0

    # 1. Context rank-normal objective GP (Hvarfner DimScaled ARD)
    if n_feas > 0:
        y_rn = gpa.rank_normal_transform(Y_obs[feas_mask])
        gp_f = DimScaledARDGP(fit_hypers=fit_hypers).fit(U_obs[feas_mask], y_rn)
        mu_f, sig_f = gp_f.predict(U_cand)
        best_rn = float(np.min(y_rn))
        log_ei = gpa.log_ei_min(mu_f, sig_f, best_rn)
    else:
        mu_f = np.zeros(M, dtype=np.float64)
        sig_f = np.zeros(M, dtype=np.float64)
        log_ei = np.zeros(M, dtype=np.float64)

    # 2. K_c independent physical constraint GPs (NaN-safe, Hvarfner DimScaled ARD)
    log_pof = np.zeros((M, K_c), dtype=np.float64)
    a_viol = np.zeros(K_c, dtype=np.float64)
    for k in range(K_c):
        gk = G_obs[:, k]
        fin = np.isfinite(gk)
        if np.any(fin):
            a_viol[k] = float(np.mean(gk[fin] > 0.0))
            gp_k = DimScaledARDGP(fit_hypers=fit_hypers).fit(U_obs[fin], gk[fin])
            mk, sk = gp_k.predict(U_cand)
            log_pof[:, k] = gpa.log_pof_leq_zero(mk, sk)
        else:
            a_viol[k] = 0.5
            log_pof[:, k] = math.log(0.5)

    # 3. Max violation GP -> log EVR(x)
    v_fin = np.isfinite(V_obs)
    if np.any(v_fin):
        v_min = float(np.min(V_obs[v_fin]))
        gp_v = DimScaledARDGP(fit_hypers=fit_hypers).fit(U_obs[v_fin], V_obs[v_fin])
        mu_v, sig_v = gp_v.predict(U_cand)
        log_evr = gpa.log_ei_min(mu_v, sig_v, v_min)
    else:
        v_min = 1.0
        log_evr = np.zeros(M, dtype=np.float64)

    # 4. Exact single-scale shared log-space standardization
    sum_log_pof = np.sum(log_pof, axis=1)
    cei_raw_score = (log_ei + sum_log_pof) if i_feas > 0.5 else (log_evr + sum_log_pof)
    s_shared = float(np.std(cei_raw_score)) + float(eps)

    log_ei_std = ((log_ei - float(np.mean(log_ei))) / s_shared) if i_feas > 0.5 else np.zeros(M, dtype=np.float64)
    log_evr_std = (log_evr - float(np.mean(log_evr))) / s_shared
    log_pof_std = (log_pof - np.mean(log_pof, axis=0, keepdims=True)) / s_shared

    if i_feas > 0.5:
        sf_sd = float(np.std(sig_f))
        sig_f_std = (sig_f - float(np.mean(sig_f))) / max(sf_sd, 1e-6) if sf_sd > 1e-8 else np.zeros(M, dtype=np.float64)
    else:
        sig_f_std = np.zeros(M, dtype=np.float64)

    cei_std_score = (log_ei_std + np.sum(log_pof_std, axis=1)) if i_feas > 0.5 else (log_evr_std + np.sum(log_pof_std, axis=1))

    progress = float(t) / max(float(budget), 1.0)
    feas_ratio = float(n_feas) / max(float(t), 1.0)
    min_v_feat = math.log1p(max(0.0, v_min)) / 2.0
    s_glob = np.concatenate([np.array([i_feas, progress, feas_ratio, min_v_feat], dtype=np.float64), a_viol])

    return dict(
        i_feas=i_feas,
        n_feas=n_feas,
        k_constraints=K_c,
        s_shared=s_shared,
        cei_raw_score=cei_raw_score,
        cei_std_score=cei_std_score,
        log_ei=log_ei,
        log_evr=log_evr,
        log_pof=log_pof,
        sig_f=sig_f,
        log_ei_std=log_ei_std,
        sig_f_std=sig_f_std,
        log_evr_std=log_evr_std,
        log_pof_std=log_pof_std,
        s_glob=s_glob,
    )


class LogCEIDimScaledPolicy:
    """Hvarfner et al. (ICML 2024) sqrt(D)-DimScaled ARD GP + Two-Stage LogCEI."""

    def __init__(self, fit_hypers: bool = True):
        self.fit_hypers = bool(fit_hypers)

    def select(
        self,
        U_obs: np.ndarray,
        Y_obs: np.ndarray,
        G_obs: np.ndarray,
        V_obs: np.ndarray,
        menu: np.ndarray,
        tau_feat: np.ndarray,
        step: int,
        budget: int,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        atoms = compute_shared_scale_atoms_dimscaled(
            U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers
        )
        idx = int(np.argmax(atoms["cei_raw_score"]))
        return menu[idx].copy(), dict(phase="logcei_dimscaled", best_idx=idx)


class IterDecayPriorLogCEIPolicy:
    """piBO / DynMeanBO (ICLR 2026) style fixed-iteration-decay kernel prior + Two-Stage LogCEI.

    Uses the EXACT SAME Train-only kernel design prior Phi_prior(x | tau) as MSCA_Unified,
    decayed strictly by lambda_iter(t) = max(0, 1 - t / B)^p_decay (default p_decay=1.5),
    with NO feasibility saturation trigger, NO shift-guard eta_prior, and NO FiLM/CAVIA modulation.
    Exact degeneration: at t >= B, lambda_iter(t) = 0 -> exact argmax identity with LogCEI.
    """

    def __init__(
        self,
        source_bank: list[dict[str, Any]],
        w_prior: float = 0.85,
        p_decay: float = 1.5,
        m_nearest: int = 8,
        sigma_x: float = 0.20,
        fit_hypers: bool = True,
    ):
        self.source_bank = list(source_bank)
        self.w_prior = float(w_prior)
        self.p_decay = float(p_decay)
        self.m_nearest = int(m_nearest)
        self.sigma_x = float(sigma_x)
        self.fit_hypers = bool(fit_hypers)

    def lambda_iter(self, step: int, budget: int) -> float:
        frac = max(0.0, 1.0 - float(step) / max(float(budget), 1.0))
        return float(frac ** self.p_decay)

    def score_menu(
        self,
        U_obs: np.ndarray,
        Y_obs: np.ndarray,
        G_obs: np.ndarray,
        V_obs: np.ndarray,
        menu: np.ndarray,
        tau_feat: np.ndarray,
        step: int,
        budget: int,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        atoms = compute_shared_scale_atoms(
            U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers
        )
        lam = self.lambda_iter(step, budget)
        kp = compute_kernel_design_prior(
            menu, tau_feat, self.source_bank, m_nearest=self.m_nearest, sigma_x=self.sigma_x
        )
        phi_std = kp["phi_prior_std"]
        scores = atoms["cei_std_score"] + (lam * self.w_prior) * phi_std
        return scores, dict(phase="iter_decay_prior_logcei", lambda_iter=round(lam, 4), w_prior=self.w_prior)

    def select(
        self,
        U_obs: np.ndarray,
        Y_obs: np.ndarray,
        G_obs: np.ndarray,
        V_obs: np.ndarray,
        menu: np.ndarray,
        tau_feat: np.ndarray,
        step: int,
        budget: int,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        scores, info = self.score_menu(U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget)
        idx = int(np.argmax(scores))
        info["best_idx"] = idx
        return menu[idx].copy(), info


class MSCAUnifiedDimScaledPolicy:
    """Orthogonal compatibility wrapper: frozen MSCAUnifiedModule on top of Hvarfner (ICML 2024) DimScaledARDGP."""

    def __init__(
        self,
        model: MSCAUnifiedModule,
        source_bank: list[dict[str, Any]] | None = None,
        k_steps: int = 4,
        use_rollback: bool = True,
        min_obs_adapt: int = 6,
        fit_hypers: bool = True,
        sigma_x: float = 0.20,
        m_nearest: int = 8,
        seed: int = 0,
    ):
        self.model = model
        self.source_bank = source_bank
        self.k_steps = int(k_steps)
        self.use_rollback = bool(use_rollback)
        self.min_obs_adapt = int(min_obs_adapt)
        self.fit_hypers = bool(fit_hypers)
        self.sigma_x = float(sigma_x)
        self.m_nearest = int(m_nearest)
        self.seed = int(seed)
        self.first_sat_step: int | None = None

    def select(
        self,
        U_obs: np.ndarray,
        Y_obs: np.ndarray,
        G_obs: np.ndarray,
        V_obs: np.ndarray,
        menu: np.ndarray,
        tau_feat: np.ndarray,
        step: int,
        budget: int,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        atoms = compute_shared_scale_atoms_dimscaled(
            U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers
        )
        ann = compute_feasibility_anneal_state(
            Y_obs, budget=budget, n_sat=self.model.n_sat, step_now=len(U_obs)
        )
        s_tilde = float(ann["s_tilde"])

        phi_pri_std = None
        eta_pri = 1.0
        if self.model.use_kernel_prior and self.source_bank:
            kp = compute_kernel_design_prior(
                menu, tau_feat, self.source_bank, m_nearest=self.m_nearest, sigma_x=self.sigma_x
            )
            if kp["valid"]:
                phi_pri_std = kp["phi_prior_std"]
                if self.model.use_shift_guard:
                    sg = compute_shift_guard_eta(
                        U_obs, Y_obs, V_obs, tau_feat, self.source_bank, m_nearest=self.m_nearest, retrieval=kp["retrieval"]
                    )
                    eta_pri = float(sg["eta_prior"])

        self.model.eval()
        zero_phi = self.model.zero_phi().detach()
        with torch.no_grad():
            a_frz, _, _, aux_frz = self.model.score_from_atoms(
                atoms, tau_feat, phi=zero_phi, s_tilde=s_tilde,
                phi_prior_std=phi_pri_std, eta_prior=eta_pri, apply_tau_reg=False,
            )
            idx_frz = int(torch.argmax(a_frz).item())

        phi_adapt = zero_phi
        adapt_info: dict[str, Any] = dict(adapted=False, reason="k0")
        if self.k_steps > 0 and len(U_obs) >= self.min_obs_adapt and float(aux_frz["lam_ann"].item()) > 1e-6:
            phi_adapt, adapt_info = adapt_phi_with_rollback(
                self.model, U_obs, Y_obs, G_obs, V_obs, tau_feat,
                budget=budget, k_steps=self.k_steps, seed=self.seed,
                min_obs=self.min_obs_adapt, fit_hypers=False,
                source_bank=(self.source_bank if self.model.use_kernel_prior else None),
                sigma_x=self.sigma_x, m_nearest=self.m_nearest,
            )

        with torch.no_grad():
            sc_ad, _, _, aux_ad = self.model.score_from_atoms(
                atoms, tau_feat, phi=phi_adapt, s_tilde=s_tilde,
                phi_prior_std=phi_pri_std, eta_prior=eta_pri, apply_tau_reg=False,
            )
            idx_ad = int(torch.argmax(sc_ad).item())

        return menu[idx_ad].copy(), dict(
            phase="msca_unified_dimscaled",
            best_idx=idx_ad,
            frozen_idx=idx_frz,
            flipped=(idx_ad != idx_frz),
            adapt_info=adapt_info,
            lambda_ann=round(float(aux_ad["lam_ann"].item()), 4),
            eta_prior=round(float(eta_pri), 4),
        )
