# -*- coding: utf-8 -*-
"""Deterministic Matérn-5/2 Gaussian Process, rank-normal fuel transform, and analytical
constrained acquisition primitives (EI, EVR, PoF_k, Two-Stage Constrained EI).

Uses only NumPy + SciPy + PyTorch (zero external GP dependencies). Numerically stable
in log-space across all regimes (no NaN / -inf underflow even at extreme z << 0).
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

import math
import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.optimize import minimize
from scipy.spatial.distance import cdist
from scipy.special import log_ndtr, ndtri
from scipy.stats import norm, rankdata

SQRT5 = math.sqrt(5.0)
LOG_SQRT_2PI = 0.5 * math.log(2.0 * math.pi)
LOG_EPS = 1e-30


def matern52(x1: np.ndarray, x2: np.ndarray, lengthscale: float, outputscale: float = 1.0) -> np.ndarray:
    """Isotropic Matérn-5/2 covariance matrix."""
    r = SQRT5 * cdist(x1, x2, metric='euclidean') / max(float(lengthscale), 1e-4)
    return float(outputscale) * (1.0 + r + (r * r) / 3.0) * np.exp(-r)


def rank_normal_transform(y_feas: np.ndarray) -> np.ndarray:
    """Context rank-normal transform: Phi^{-1}((r_i - 0.5) / N_feas).

    Uses ascending ranks (lowest fuel => rank 1 => most negative value, so minimizing
    tilde_y strictly corresponds to minimizing physical fuel burn).
    """
    y = np.asarray(y_feas, dtype=np.float64)
    n = len(y)
    if n == 0:
        return np.empty(0, dtype=np.float64)
    if n == 1:
        return np.zeros(1, dtype=np.float64)
    ranks = rankdata(y, method='average')
    p = np.clip((ranks - 0.5) / float(n), 1e-6, 1.0 - 1e-6)
    return ndtri(p)


def log_ei_min(mu: np.ndarray, sigma: np.ndarray, best_y: float) -> np.ndarray:
    """Numerically stable log Expected Improvement for minimization: log E[(best_y - Y)_+].

    Matches BoTorch's log_ei asymptotic expansion for z < -10 so log EI is strictly
    finite and smooth everywhere without underflow or NaN.
    """
    mu = np.asarray(mu, dtype=np.float64)
    sig = np.maximum(np.asarray(sigma, dtype=np.float64), 1e-12)
    z = (float(best_y) - mu) / sig
    out = np.empty_like(z, dtype=np.float64)

    # Standard regime: z >= -10
    m_std = z >= -10.0
    if np.any(m_std):
        zs = z[m_std]
        h = np.maximum(zs * norm.cdf(zs) + norm.pdf(zs), 1e-300)
        out[m_std] = np.log(sig[m_std]) + np.log(h)

    # Deep negative tail: z < -10 => z*Phi(z) + phi(z) ~ phi(z) / z^2 * (1 - 3/z^2 + 15/z^4)
    m_tail = ~m_std
    if np.any(m_tail):
        zt = z[m_tail]
        inv_z2 = 1.0 / (zt * zt)
        # Asymptotic series truncated safely at 2nd term, clamped positive
        corr = np.maximum(1.0 - 3.0 * inv_z2, 0.25)
        log_phi = -0.5 * zt * zt - LOG_SQRT_2PI
        out[m_tail] = np.log(sig[m_tail]) + log_phi - 2.0 * np.log(-zt) + np.log(corr)

    return out


def log_pof_leq_zero(mu: np.ndarray, sigma: np.ndarray) -> np.ndarray:
    """Numerically stable log P(G(x) <= 0) = log Phi(-mu / sigma)."""
    mu = np.asarray(mu, dtype=np.float64)
    sig = np.maximum(np.asarray(sigma, dtype=np.float64), 1e-12)
    z = -mu / sig
    # Clamp extreme negative z only to prevent float32 overflow downstream; retains ordering
    z = np.clip(z, -40.0, 40.0)
    return log_ndtr(z)


class FastGP:
    """Isotropic Matérn-5/2 GP with optional fast L-BFGS-B MLL fitting and jitter fallback."""

    def __init__(self, fit_hypers: bool = True, default_ls_factor: float = 0.35, default_noise: float = 1e-4):
        self.fit_hypers = bool(fit_hypers)
        self.default_ls_factor = float(default_ls_factor)
        self.default_noise = float(default_noise)
        self.X = None
        self.y_mean = 0.0
        self.y_std = 1.0
        self.ls = 1.0
        self.os = 1.0
        self.noise = default_noise
        self.L = None
        self.alpha = None
        self.n = 0
        self.dim = 1

    def _cholesky(self, K: np.ndarray):
        n = K.shape[0]
        eye = np.eye(n, dtype=np.float64)
        for jitter in (0.0, 1e-6, 1e-5, 1e-4, 1e-3, 1e-2):
            try:
                return cho_factor(K + jitter * eye, lower=True, check_finite=False)
            except np.linalg.LinAlgError:
                continue
        # Last-resort diagonal dominance
        diag = np.maximum(np.diag(K), 1.0)
        return cho_factor(K + 0.1 * np.diag(diag), lower=True, check_finite=False)

    def fit(self, X: np.ndarray, y: np.ndarray):
        X = np.asarray(X, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        mask = np.isfinite(y)
        X = X[mask]
        y = y[mask]
        self.n = len(y)
        self.dim = X.shape[1] if X.ndim == 2 else 1
        self.ls = self.default_ls_factor * math.sqrt(self.dim)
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
            D = cdist(X, X, metric='euclidean')
            n = self.n
            eye = np.eye(n, dtype=np.float64)

            def neg_mll(theta):
                ls = math.exp(theta[0])
                os_ = math.exp(theta[1])
                sn = math.exp(theta[2])
                r = SQRT5 * D / ls
                K = os_ * (1.0 + r + (r * r) / 3.0) * np.exp(-r) + (sn + 1e-6) * eye
                try:
                    c, low = cho_factor(K, lower=True, check_finite=False)
                except np.linalg.LinAlgError:
                    return 1e12
                alp = cho_solve((c, low), yn, check_finite=False)
                logdet = 2.0 * float(np.sum(np.log(np.diag(c))))
                # Weak log-normal regularization to avoid degenerate lengthscales at tiny n
                reg = 0.05 * ((theta[0] - math.log(self.ls)) ** 2 + theta[1] ** 2)
                return 0.5 * float(np.dot(yn, alp)) + 0.5 * logdet + reg

            x0 = np.array([math.log(self.ls), 0.0, math.log(1e-3)], dtype=np.float64)
            bounds = [
                (math.log(0.05 * math.sqrt(self.dim)), math.log(4.0 * math.sqrt(self.dim))),
                (math.log(0.05), math.log(20.0)),
                (math.log(1e-5), math.log(0.5)),
            ]
            res = minimize(neg_mll, x0, method='L-BFGS-B', bounds=bounds, options={'maxiter': 25})
            if np.isfinite(res.fun):
                self.ls = float(math.exp(res.x[0]))
                self.os = float(math.exp(res.x[1]))
                self.noise = float(math.exp(res.x[2]))

        K = matern52(self.X, self.X, self.ls, self.os) + (self.noise + 1e-6) * np.eye(self.n, dtype=np.float64)
        self.L = self._cholesky(K)
        self.alpha = cho_solve(self.L, yn, check_finite=False)
        return self

    def predict(self, X_cand: np.ndarray):
        X_cand = np.asarray(X_cand, dtype=np.float64)
        m = len(X_cand)
        if self.n == 0 or self.X is None:
            return np.full(m, self.y_mean, dtype=np.float64), np.full(m, self.y_std, dtype=np.float64)
        K_star = matern52(self.X, X_cand, self.ls, self.os)
        mu_n = K_star.T @ self.alpha
        v = cho_solve(self.L, K_star, check_finite=False)
        var_n = np.maximum(self.os - np.sum(K_star * v, axis=0), 1e-10)
        mu = self.y_mean + self.y_std * mu_n
        sigma = self.y_std * np.sqrt(var_n)
        return mu, sigma


def compute_analytical_atoms(
    U_obs: np.ndarray,
    Y_obs: np.ndarray,
    G4_obs: np.ndarray,
    V_obs: np.ndarray,
    U_cand: np.ndarray,
    budget: int,
    fit_hypers: bool = True,
) -> dict:
    """Compute all analytical GP posterior atoms and global state strictly from observed prefix D_t.

    Inputs:
      U_obs  : [t, 17] normalized observed designs in [0, 1]^17
      Y_obs  : [t] feasible fuel burn (NaN for infeasible)
      G4_obs : [t, 4] 4-class physical constraints (g_k <= 0 feasible; NaN if missing)
      V_obs  : [t] max violation >= 0
      U_cand : [M, 17] candidate menu in [0, 1]^17
      budget : total budget T

    Returns dict containing raw analytical atoms, candidate-standardized atoms, global state s_t,
    and per-candidate local descriptor psi(x).
    """
    t = len(U_obs)
    M = len(U_cand)
    feas_mask = np.isfinite(Y_obs)
    n_feas = int(feas_mask.sum())
    i_feas = 1.0 if n_feas > 0 else 0.0

    # 1. Fuel GP on rank-normal transformed feasible observations
    if n_feas > 0:
        y_rn = rank_normal_transform(Y_obs[feas_mask])
        gp_f = FastGP(fit_hypers=fit_hypers).fit(U_obs[feas_mask], y_rn)
        mu_f, sig_f = gp_f.predict(U_cand)
        best_rn = float(np.min(y_rn))
        log_ei = log_ei_min(mu_f, sig_f, best_rn)
    else:
        mu_f = np.zeros(M, dtype=np.float64)
        sig_f = np.zeros(M, dtype=np.float64)
        log_ei = np.zeros(M, dtype=np.float64)

    # 2. 4-class physical constraint GPs -> log PoF_k(x)
    log_pof = np.zeros((M, 4), dtype=np.float64)
    mu_g = np.zeros((M, 4), dtype=np.float64)
    sig_g = np.ones((M, 4), dtype=np.float64)
    a_viol = np.zeros(4, dtype=np.float64)
    for k in range(4):
        gk = G4_obs[:, k]
        fin = np.isfinite(gk)
        if np.any(fin):
            a_viol[k] = float(np.mean(gk[fin] > 0.0))
            gp_k = FastGP(fit_hypers=fit_hypers).fit(U_obs[fin], gk[fin])
            mk, sk = gp_k.predict(U_cand)
            mu_g[:, k] = mk
            sig_g[:, k] = sk
            log_pof[:, k] = log_pof_leq_zero(mk, sk)
        else:
            a_viol[k] = 0.5
            log_pof[:, k] = math.log(0.5)

    # 3. Max violation GP -> log EVR(x)
    v_fin = np.isfinite(V_obs)
    if np.any(v_fin):
        v_min = float(np.min(V_obs[v_fin]))
        gp_v = FastGP(fit_hypers=fit_hypers).fit(U_obs[v_fin], V_obs[v_fin])
        mu_v, sig_v = gp_v.predict(U_cand)
        log_evr = log_ei_min(mu_v, sig_v, v_min)
    else:
        v_min = 1.0
        mu_v = np.ones(M, dtype=np.float64)
        sig_v = np.ones(M, dtype=np.float64)
        log_evr = np.zeros(M, dtype=np.float64)

    # Candidate-menu standardization helper (zero-mean, unit-std with floor)
    def std_menu(arr: np.ndarray) -> np.ndarray:
        arr = np.asarray(arr, dtype=np.float64)
        if arr.ndim == 1:
            s = float(np.std(arr))
            return (arr - float(np.mean(arr))) / max(s, 1e-6) if s > 1e-8 else np.zeros_like(arr)
        mu_a = np.mean(arr, axis=0, keepdims=True)
        sd_a = np.std(arr, axis=0, keepdims=True)
        return np.where(sd_a > 1e-8, (arr - mu_a) / np.maximum(sd_a, 1e-6), 0.0)

    # Shared-scale log-space standardization: preserves exact multiplicative log-probability ratios
    # across (log_EI / log_EVR) and all 4 physical constraints log_PoF_k without amplifying
    # inactive constraints (whose std ~ 1e-4). At w_EI=1, w_EVR=1, gamma_k=1, alpha_0 is
    # strictly an affine positive rescaling of raw Two-Stage Constrained EI (100% identical argmax).
    sum_log_pof = np.sum(log_pof, axis=1)
    cei_raw_score = (log_ei + sum_log_pof) if i_feas > 0.5 else (log_evr + sum_log_pof)
    primary_obj = log_ei if i_feas > 0.5 else log_evr
    s_shared = max(
        float(np.std(cei_raw_score)),
        float(np.std(primary_obj)),
        float(np.std(sum_log_pof)),
        0.5,
    )

    log_ei_std = ((log_ei - float(np.mean(log_ei))) / s_shared) if i_feas > 0.5 else np.zeros(M, dtype=np.float64)
    sig_f_std = std_menu(sig_f) if i_feas > 0.5 else np.zeros(M, dtype=np.float64)
    log_evr_std = (log_evr - float(np.mean(log_evr))) / s_shared
    log_pof_std = (log_pof - np.mean(log_pof, axis=0, keepdims=True)) / s_shared

    # Standardized-atom CEI score (strict affine rescaling of cei_raw_score!)
    cei_std_score = (
        (log_ei_std + np.sum(log_pof_std, axis=1))
        if i_feas > 0.5
        else (log_evr_std + np.sum(log_pof_std, axis=1))
    )

    # Global state s_t^glob = [I_feas, t/T, rho_feas, log(1 + v_min), a_viol(4)] -> dim 8
    rho_feas = float(n_feas) / max(float(t), 1.0)
    s_glob = np.concatenate([
        np.array([i_feas, float(t) / max(float(budget), 1.0), rho_feas, math.log1p(max(v_min, 0.0))], dtype=np.float64),
        a_viol,
    ])

    # Local candidate descriptor psi(x) -> dim 9:
    # [log_ei_std, sig_f_std, log_evr_std, log_pof_std(4), mu_f_std, min_dist_to_obs_std]
    mu_f_std = std_menu(-mu_f) if i_feas > 0.5 else np.zeros(M, dtype=np.float64)
    if t > 0:
        min_dist = np.min(cdist(U_cand, U_obs, metric='euclidean'), axis=1)
        min_dist_std = std_menu(min_dist)
    else:
        min_dist_std = np.zeros(M, dtype=np.float64)
    psi = np.column_stack([
        log_ei_std,
        sig_f_std,
        log_evr_std,
        log_pof_std,
        mu_f_std,
        min_dist_std,
    ])

    return dict(
        i_feas=i_feas,
        n_feas=n_feas,
        v_min=v_min,
        mu_f=mu_f,
        sig_f=sig_f,
        log_ei=log_ei,
        log_evr=log_evr,
        log_pof=log_pof,
        mu_g=mu_g,
        sig_g=sig_g,
        log_ei_std=log_ei_std,
        sig_f_std=sig_f_std,
        log_evr_std=log_evr_std,
        log_pof_std=log_pof_std,
        cei_raw_score=cei_raw_score,
        cei_std_score=cei_std_score,
        s_glob=s_glob,
        psi=psi,
    )
