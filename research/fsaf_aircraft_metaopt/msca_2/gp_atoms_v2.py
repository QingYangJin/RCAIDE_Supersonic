# -*- coding: utf-8 -*-
"""MSCA-2 Stage 0: Shared Single-Scale Log-Atom GP Primitives, Physics Task Augmentation,
Thread-Safe Sobol Sampling, and Universal Continuous Dynamic Candidate Menu.

Strictly read-only access to upstream msca_1 / transport_p6 assets.
Uses only NumPy + SciPy (zero external GP library dependencies).
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

from datetime import datetime
import hashlib
import math
from pathlib import Path
import threading
import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.optimize import minimize
from scipy.spatial.distance import cdist
from scipy.special import log_ndtr, ndtri
from scipy.stats import norm, rankdata
from scipy.stats.qmc import Sobol

SQRT5 = math.sqrt(5.0)
LOG_SQRT_2PI = 0.5 * math.log(2.0 * math.pi)
_SOBOL_LOCK = threading.Lock()

HERE = Path(__file__).resolve().parent
METAOPT_ROOT = HERE.parent
MSCA1_DIR = METAOPT_ROOT / 'msca_1'
MSCA1_WORKTREE_CACHE = Path(r'D:\RCAIDE\.worktrees\msca1-workstation\research\fsaf_aircraft_metaopt\msca_1\runs\stage3\cache')
MSCA1_WORKTREE_EPISODES = Path(r'D:\RCAIDE\.worktrees\msca1-workstation\research\fsaf_aircraft_metaopt\msca_1\runs\stage3\episodes')
VAL_DIR = HERE / 'validation'
FIG_DIR = HERE / 'figures'
RUNS_DIR = HERE / 'runs'

CONSTRAINT_NAMES = ('throttle', 'mass', 'tank', 'stall_thrust')
TASK_MAIN_BOUNDS = np.array(
    [[0.60, 0.85], [350.0, 6500.0], [7000.0, 55000.0], [8000.0, 13000.0]],
    dtype=np.float64,
)
X_BOUNDS = np.array(
    [
        [400.0, 850.0], [6.5, 12.0], [0.35, 0.70], [0.30, 0.70], [0.25, 0.75],
        [15.0, 40.0], [10.0, 40.0], [0.20, 0.50], [-3.0, 3.0], [-4.0, 2.0],
        [0.0, 6.0], [0.0, 9.0], [0.85, 1.20], [0.85, 1.20], [0.22, 0.40],
        [7.0, 13.0], [0.65, 1.15],
    ],
    dtype=np.float64,
)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


def sha_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def safe_sobol_random(dim: int, n: int, seed: int) -> np.ndarray:
    """Thread-safe scrambled Sobol generator in [0, 1]^dim."""
    m = 1 << max(0, (int(n) - 1)).bit_length()
    with _SOBOL_LOCK:
        pts = Sobol(d=int(dim), scramble=True, seed=int(seed) & 0x7FFFFFFF).random(m)
    return pts[:int(n)]


def make_initial_lhs(n_init: int, dim: int, seed: int) -> np.ndarray:
    """Exact deterministic stratified LHS initial prefix matching MSCA-1 (enables 100% cache reuse)."""
    rng = np.random.default_rng(int(seed))
    u = np.empty((int(n_init), int(dim)), dtype=np.float64)
    for j in range(int(dim)):
        perm = rng.permutation(int(n_init))
        u[:, j] = (perm + rng.uniform(0.05, 0.95, size=int(n_init))) / float(n_init)
    return u


def make_initial_sobol(n_init: int, dim: int, seed: int) -> np.ndarray:
    """Deterministic scrambled Sobol initial prefix for Level 1 math benchmarks."""
    return np.clip(safe_sobol_random(dim, n_init, seed), 1e-6, 1.0 - 1e-6)


def isa_atmosphere(alt_m: float):
    """Standard 1976 US/ISA troposphere + lower stratosphere (density kg/m^3, speed of sound m/s)."""
    h = float(np.clip(alt_m, 0.0, 20000.0))
    T0, P0, R, g0, gamma = 288.15, 101325.0, 287.05287, 9.80665, 1.4
    if h <= 11000.0:
        T = T0 - 0.0065 * h
        P = P0 * (T / T0) ** (g0 / (0.0065 * R))
    else:
        T11 = T0 - 0.0065 * 11000.0
        P11 = P0 * (T11 / T0) ** (g0 / (0.0065 * R))
        T = T11
        P = P11 * math.exp(-g0 * (h - 11000.0) / (R * T11))
    rho = P / (R * T)
    a = math.sqrt(gamma * R * T)
    return rho, a


def normalize_aircraft_task_4d(tau_raw: np.ndarray) -> np.ndarray:
    tau_raw = np.asarray(tau_raw, dtype=np.float64)
    lo = TASK_MAIN_BOUNDS[:, 0]
    span = TASK_MAIN_BOUNDS[:, 1] - TASK_MAIN_BOUNDS[:, 0]
    return 2.0 * (tau_raw - lo) / span - 1.0


# Precompute main-domain min/max for derived dimensionless aircraft physics features (q_cr, payload*range)
_Q_MIN = 0.5 * isa_atmosphere(13000.0)[0] * (0.60 * isa_atmosphere(13000.0)[1]) ** 2
_Q_MAX = 0.5 * isa_atmosphere(8000.0)[0] * (0.85 * isa_atmosphere(8000.0)[1]) ** 2
_PR_MIN = 7000.0 * 350.0
_PR_MAX = 55000.0 * 6500.0


def augment_aircraft_task(tau_raw: np.ndarray) -> np.ndarray:
    """6D physics-augmented task feature vector tilde_tau:
    [M_norm, R_norm, Pay_norm, H_norm, q_cr_norm, (Pay*R)_norm].
    Preserves OOD extrapolation values outside [-1, 1] without clipping.
    """
    t = np.asarray(tau_raw, dtype=np.float64).reshape(4)
    t4 = normalize_aircraft_task_4d(t)
    rho, a = isa_atmosphere(t[3])
    q_cr = 0.5 * rho * (t[0] * a) ** 2
    q_norm = 2.0 * (q_cr - _Q_MIN) / (_Q_MAX - _Q_MIN) - 1.0
    pr = t[2] * t[1]
    pr_norm = 2.0 * (pr - _PR_MIN) / (_PR_MAX - _PR_MIN) - 1.0
    return np.array([t4[0], t4[1], t4[2], t4[3], q_norm, pr_norm], dtype=np.float64)


def augment_math_task(tau_4d: np.ndarray) -> np.ndarray:
    """6D task feature vector for Level 1 math benchmarks:
    [tau_0, tau_1, tau_2, tau_3, ||tau||_2 - 1.0, (tau_0 * tau_1 + tau_2 * tau_3)/2].
    """
    t = np.asarray(tau_4d, dtype=np.float64).reshape(4)
    nrm = float(np.linalg.norm(t)) - 1.0
    interact = 0.5 * (t[0] * t[1] + t[2] * t[3])
    return np.array([t[0], t[1], t[2], t[3], nrm, interact], dtype=np.float64)


def matern52(x1: np.ndarray, x2: np.ndarray, lengthscale: float, outputscale: float = 1.0) -> np.ndarray:
    r = SQRT5 * cdist(x1, x2, metric='euclidean') / max(float(lengthscale), 1e-4)
    return float(outputscale) * (1.0 + r + (r * r) / 3.0) * np.exp(-r)


def rank_normal_transform(y_feas: np.ndarray) -> np.ndarray:
    """Gaussian Copula / rank-normal transform Phi^{-1}((r_i - 0.5)/N) preserving minimization order."""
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
    """Numerically stable LogEI for minimization with smooth deep-tail asymptotic expansion."""
    mu = np.asarray(mu, dtype=np.float64)
    sig = np.maximum(np.asarray(sigma, dtype=np.float64), 1e-12)
    z = (float(best_y) - mu) / sig
    out = np.empty_like(z, dtype=np.float64)

    m_std = z >= -10.0
    if np.any(m_std):
        zs = z[m_std]
        h = np.maximum(zs * norm.cdf(zs) + norm.pdf(zs), 1e-300)
        out[m_std] = np.log(sig[m_std]) + np.log(h)

    m_tail = ~m_std
    if np.any(m_tail):
        zt = z[m_tail]
        inv_z2 = 1.0 / (zt * zt)
        corr = np.maximum(1.0 - 3.0 * inv_z2, 0.25)
        log_phi = -0.5 * zt * zt - LOG_SQRT_2PI
        out[m_tail] = np.log(sig[m_tail]) + log_phi - 2.0 * np.log(-zt) + np.log(corr)

    return out


def log_pof_leq_zero(mu: np.ndarray, sigma: np.ndarray) -> np.ndarray:
    """Numerically stable log Phi(-mu / sigma) via scipy.special.log_ndtr."""
    mu = np.asarray(mu, dtype=np.float64)
    sig = np.maximum(np.asarray(sigma, dtype=np.float64), 1e-12)
    z = np.clip(-mu / sig, -40.0, 40.0)
    return log_ndtr(z)


class FastGP:
    """Isotropic Matérn-5/2 GP with L-BFGS-B MLL fitting and exact joint posterior sampling."""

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
        return self.y_mean + self.y_std * mu_n, self.y_std * np.sqrt(var_n)

    def sample_posterior_joint(self, X_cand: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        """Draw one exact correlated posterior function sample over X_cand (for authentic SCBO)."""
        X_cand = np.asarray(X_cand, dtype=np.float64)
        m = len(X_cand)
        if self.n == 0 or self.X is None:
            K_cc = matern52(X_cand, X_cand, self.ls, self.os)
            L_c, _ = self._cholesky(K_cc + 1e-6 * np.eye(m))
            return self.y_mean + self.y_std * (L_c @ rng.standard_normal(m))
        K_star = matern52(self.X, X_cand, self.ls, self.os)
        mu_n = K_star.T @ self.alpha
        K_cc = matern52(X_cand, X_cand, self.ls, self.os)
        v = cho_solve(self.L, K_star, check_finite=False)
        cov_n = K_cc - K_star.T @ v
        cov_n = 0.5 * (cov_n + cov_n.T)
        L_c, _ = self._cholesky(cov_n + 1e-6 * np.eye(m))
        samp_n = mu_n + L_c @ rng.standard_normal(m)
        return self.y_mean + self.y_std * samp_n


def compute_shared_scale_atoms(
    U_obs: np.ndarray,
    Y_obs: np.ndarray,
    G_obs: np.ndarray,
    V_obs: np.ndarray,
    U_cand: np.ndarray,
    budget: int,
    fit_hypers: bool = True,
    eps: float = 1e-6,
) -> dict:
    """Compute MSCA-v2 analytical atoms with strict single-scale shared log-space standardization.

    Exact Degradation Theorem:
      Let L_CEI(x) = I_feas * log_EI(x) + (1 - I_feas) * log_EVR(x) + sum_k log_PoF_k(x).
      Unique shared scale S_t = std_{x in C_t}(L_CEI(x)) + eps.
      Centering each log atom and dividing ALL log atoms by S_t guarantees:
        1. Inactive constraints (tiny std) are NEVER amplified.
        2. At w_EI = w_EVR = gamma_k = 1, the log sum is an exact positive affine rescaling
           of raw Two-Stage LogCEI -> 100% identical argmax.
    """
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

    # 1. Context rank-normal objective GP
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

    # 2. K_c independent physical constraint GPs (NaN-safe, zero-fill forbidden)
    log_pof = np.zeros((M, K_c), dtype=np.float64)
    mu_g = np.zeros((M, K_c), dtype=np.float64)
    sig_g = np.ones((M, K_c), dtype=np.float64)
    a_viol = np.zeros(K_c, dtype=np.float64)
    for k in range(K_c):
        gk = G_obs[:, k]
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

    # 4. Exact single-scale shared log-space standardization
    sum_log_pof = np.sum(log_pof, axis=1)
    cei_raw_score = (log_ei + sum_log_pof) if i_feas > 0.5 else (log_evr + sum_log_pof)
    s_shared = float(np.std(cei_raw_score)) + float(eps)

    log_ei_std = ((log_ei - float(np.mean(log_ei))) / s_shared) if i_feas > 0.5 else np.zeros(M, dtype=np.float64)
    log_evr_std = (log_evr - float(np.mean(log_evr))) / s_shared
    log_pof_std = (log_pof - np.mean(log_pof, axis=0, keepdims=True)) / s_shared

    # Independent standardization for sigma_F
    if i_feas > 0.5:
        sf_sd = float(np.std(sig_f))
        sig_f_std = (sig_f - float(np.mean(sig_f))) / max(sf_sd, 1e-6) if sf_sd > 1e-8 else np.zeros(M, dtype=np.float64)
    else:
        sig_f_std = np.zeros(M, dtype=np.float64)

    # Exact standardized LogCEI (strict positive affine rescaling of cei_raw_score!)
    cei_std_score = (log_ei_std + np.sum(log_pof_std, axis=1)) if i_feas > 0.5 else (log_evr_std + np.sum(log_pof_std, axis=1))

    # Global optimization state vector s_glob [4 + K_c] (8D for K_c=4)
    progress = float(t) / max(float(budget), 1.0)
    feas_ratio = float(n_feas) / max(float(t), 1.0)
    min_v_feat = math.log1p(max(0.0, v_min)) / 2.0
    s_glob = np.concatenate(
        [np.array([i_feas, progress, feas_ratio, min_v_feat], dtype=np.float64), a_viol]
    )

    # Compact per-candidate descriptor (kept for MSCA-v1 comparison compatibility)
    def _z(arr):
        sd = float(np.std(arr))
        return (arr - float(np.mean(arr))) / max(sd, 1e-6) if sd > 1e-8 else np.zeros_like(arr)

    min_dist = np.min(cdist(U_cand, U_obs, metric='euclidean'), axis=1) if t > 0 else np.ones(M)
    psi = np.column_stack([
        log_ei_std, sig_f_std, log_evr_std, log_pof_std,
        _z(min_dist), np.full(M, i_feas, dtype=np.float64),
    ])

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
        psi=psi,
    )


class CandidateMenu:
    """Universal continuous dynamic hybrid candidate menu (M=256: 128 global Sobol + 128 local adaptive)."""

    def __init__(self, dim: int = 17, n_global: int = 128, n_local: int = 128, seed: int = 0):
        self.dim = int(dim)
        self.n_global = int(n_global)
        self.n_local = int(n_local)
        self.size = self.n_global + self.n_local
        self.seed = int(seed)
        self.rng = np.random.default_rng(int(seed))
        self.global_pool = safe_sobol_random(self.dim, 512, int(seed) + 17)
        self.no_improve_steps = 0
        self.last_best_metric = None

    def _dedup_against(self, cands: np.ndarray, existing: np.ndarray, tol: float = 1e-6) -> np.ndarray:
        if len(existing) == 0 or len(cands) == 0:
            return cands
        d = cdist(cands, existing, metric='euclidean')
        return cands[np.min(d, axis=1) > tol]

    def generate(self, U_obs: np.ndarray, Y_obs: np.ndarray, V_obs: np.ndarray, step: int, budget: int) -> np.ndarray:
        U_obs = np.asarray(U_obs, dtype=np.float64)
        feas = np.isfinite(Y_obs)
        if np.any(feas):
            f_idx = np.where(feas)[0]
            best_i = int(f_idx[np.argmin(Y_obs[f_idx])])
            anchor = U_obs[best_i]
            cur_metric = (0, float(Y_obs[best_i]))
        else:
            v_safe = np.where(np.isfinite(V_obs), V_obs, 1e9)
            best_i = int(np.argmin(v_safe))
            anchor = U_obs[best_i]
            cur_metric = (1, float(v_safe[best_i]))

        if self.last_best_metric is not None:
            improved = (
                (cur_metric[0] < self.last_best_metric[0])
                or (cur_metric[0] == self.last_best_metric[0] and cur_metric[1] < self.last_best_metric[1] - 1e-9)
            )
            self.no_improve_steps = 0 if improved else (self.no_improve_steps + 1)
        self.last_best_metric = cur_metric

        # Preserve exact MSCA-1 17D CandidateMenu behavior for 100% Stage 3 cache reuse;
        # for Level 1 math benchmarks (dim != 17), draw fresh scrambled Sobol global points per step
        # (matching SCBO's per-step fresh Sobol sampling across all menu-based arms equally!).
        if self.dim == 17:
            g_avail = self._dedup_against(self.global_pool, U_obs)
            if len(g_avail) >= self.n_global:
                g_part = g_avail[:self.n_global]
            else:
                extra = self.rng.uniform(0.0, 1.0, size=(self.n_global - len(g_avail), self.dim))
                g_part = np.vstack([g_avail, extra])
        else:
            fresh_g = safe_sobol_random(self.dim, self.n_global + 32, self.seed + 1009 * int(step) + 17)
            g_avail = self._dedup_against(fresh_g, U_obs)
            if len(g_avail) >= self.n_global:
                g_part = g_avail[:self.n_global]
            else:
                extra = self.rng.uniform(0.0, 1.0, size=(self.n_global - len(g_avail), self.dim))
                g_part = np.vstack([g_avail, extra])

        prog = float(step) / max(float(budget), 1.0)
        r_med = float(np.clip(0.24 * (1.0 - 0.55 * prog) * (0.90 ** min(self.no_improve_steps, 5)), 0.06, 0.28))
        r_tight = 0.35 * r_med

        existing = np.vstack([U_obs, g_part]) if len(U_obs) > 0 else g_part
        local_pts = []
        tries = 0
        p1 = min(0.50, max(3.0 / self.dim, 0.25))
        p2 = min(0.35, max(2.0 / self.dim, 0.20))
        while len(local_pts) < self.n_local and tries < 20:
            tries += 1
            need = self.n_local - len(local_pts)
            n1 = (need + 1) // 2
            n2 = need - n1
            batch1 = np.repeat(anchor[None, :], n1, axis=0)
            mask1 = self.rng.random((n1, self.dim)) < p1
            mask1[np.arange(n1), self.rng.integers(0, self.dim, size=n1)] = True
            batch1 = np.clip(batch1 + mask1 * self.rng.normal(0.0, r_med, size=(n1, self.dim)), 0.0, 1.0)

            batch2 = np.repeat(anchor[None, :], n2, axis=0)
            mask2 = self.rng.random((n2, self.dim)) < p2
            mask2[np.arange(n2), self.rng.integers(0, self.dim, size=n2)] = True
            batch2 = np.clip(batch2 + mask2 * self.rng.normal(0.0, r_tight, size=(n2, self.dim)), 0.0, 1.0)

            cand = self._dedup_against(np.vstack([batch1, batch2]), existing)
            for row in cand:
                if len(local_pts) >= self.n_local:
                    break
                local_pts.append(row)
            if len(cand) > 0:
                existing = np.vstack([existing, cand])

        while len(local_pts) < self.n_local:
            local_pts.append(self.rng.uniform(0.0, 1.0, size=(self.dim,)))

        return np.vstack([g_part, np.asarray(local_pts[:self.n_local], dtype=np.float64)])
