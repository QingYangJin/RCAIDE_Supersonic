# -*- coding: utf-8 -*-
"""MSCA-1 Stage 2.1: Task-Conditioned Hierarchical GP Continuous Aircraft Practice Environment
and Continuous Dynamic Hybrid Candidate Menu (shared 100% identically with Stage 3 online RCAIDE).

Strictly fits ONLY on the 16 real RCAIDE source tasks (S4_01..S4_16, 1,100 records from
stage1_unified_dataset.npz). NEVER accesses D4/I4/O4 holdout/test tasks.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

import json
import math
import threading
import time
from pathlib import Path
import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.optimize import minimize
from scipy.spatial.distance import cdist
from scipy.stats.qmc import Sobol

_SOBOL_LOCK = threading.Lock()


def safe_sobol_random(dim: int, n: int, seed: int) -> np.ndarray:
    """Thread-safe wrapper around scipy.stats.qmc.Sobol (SciPy 1.10 Cython _initialize_v is not thread-safe)."""
    with _SOBOL_LOCK:
        return Sobol(d=int(dim), scramble=True, seed=int(seed)).random(int(n))

from msca_data import (
    CONSTRAINT_NAMES,
    TASK_ENVELOPE,
    TASK_MAIN_BOUNDS,
    VAL_DIR,
    denormalize_x,
    normalize_task,
    normalize_x,
    now_iso,
    sha_file,
)

SQRT5 = math.sqrt(5.0)


def _matern52_dist(D: np.ndarray, ls: float) -> np.ndarray:
    r = SQRT5 * D / max(float(ls), 1e-4)
    return (1.0 + r + (r * r) / 3.0) * np.exp(-r)


def _sample_matern52_rff(dim: int, lengthscale: float, n_features: int, rng: np.random.Generator):
    """Exact spectral Random Fourier Features for d-dimensional isotropic Matérn-5/2 kernel.

    Spectral density of Matérn-(nu=5/2) is multivariate Student-t with df = 2*nu = 5:
      omega = (sqrt(5) / ls) * z / sqrt(chi2(5) / 5), z ~ N(0, I_d).
    """
    z = rng.standard_normal((n_features, dim))
    chi = rng.chisquare(df=5.0, size=(n_features, 1))
    omega = (SQRT5 / max(float(lengthscale), 1e-4)) * z / np.sqrt(chi / 5.0)
    phase = rng.uniform(0.0, 2.0 * math.pi, size=(n_features,))
    weights = rng.standard_normal((n_features,)) * math.sqrt(2.0 / n_features)
    return omega, phase, weights


class JointSurfaceGP:
    """Separable + interaction Matérn-5/2 GP over (u in [0,1]^17, tau_norm in [-1,1]^4)."""

    def __init__(self, name: str):
        self.name = name
        self.U = None
        self.T = None
        self.y_mean = 0.0
        self.y_std = 1.0
        self.params = {}
        self.L = None
        self.alpha = None
        self.resid_std = 0.1

    def fit(self, U: np.ndarray, T_norm: np.ndarray, y: np.ndarray, maxiter: int = 35):
        mask = np.isfinite(y)
        U = np.asarray(U[mask], dtype=np.float64)
        T = np.asarray(T_norm[mask], dtype=np.float64)
        yv = np.asarray(y[mask], dtype=np.float64)
        self.U = U.copy()
        self.T = T.copy()
        self.y_mean = float(np.mean(yv))
        self.y_std = float(np.std(yv))
        if self.y_std < 1e-8:
            self.y_std = 1.0
        yn = (yv - self.y_mean) / self.y_std

        Du = cdist(U, U, metric='euclidean')
        Dt = cdist(T, T, metric='euclidean')
        n = len(yn)
        eye = np.eye(n, dtype=np.float64)

        def build_K(theta):
            ls_u = math.exp(theta[0])
            ls_t = math.exp(theta[1])
            os_int = math.exp(theta[2])
            os_u = math.exp(theta[3])
            os_t = math.exp(theta[4])
            sn = math.exp(theta[5])
            Ku = _matern52_dist(Du, ls_u)
            Kt = _matern52_dist(Dt, ls_t)
            return os_int * (Ku * Kt) + os_u * Ku + os_t * Kt + (sn + 1e-5) * eye

        def neg_mll(theta):
            K = build_K(theta)
            try:
                c, low = cho_factor(K, lower=True, check_finite=False)
            except np.linalg.LinAlgError:
                return 1e12
            alp = cho_solve((c, low), yn, check_finite=False)
            logdet = 2.0 * float(np.sum(np.log(np.diag(c))))
            reg = 0.02 * float(np.sum(theta[:5] ** 2))
            return 0.5 * float(np.dot(yn, alp)) + 0.5 * logdet + reg

        x0 = np.array([math.log(1.8), math.log(1.2), math.log(0.4), math.log(0.4), math.log(0.2), math.log(0.02)])
        bounds = [
            (math.log(0.25), math.log(8.0)),
            (math.log(0.20), math.log(6.0)),
            (math.log(1e-3), math.log(5.0)),
            (math.log(1e-3), math.log(5.0)),
            (math.log(1e-3), math.log(5.0)),
            (math.log(1e-4), math.log(0.5)),
        ]
        res = minimize(neg_mll, x0, method='L-BFGS-B', bounds=bounds, options={'maxiter': maxiter})
        th = res.x if np.isfinite(res.fun) else x0
        self.params = dict(
            ls_u=float(math.exp(th[0])),
            ls_t=float(math.exp(th[1])),
            os_int=float(math.exp(th[2])),
            os_u=float(math.exp(th[3])),
            os_t=float(math.exp(th[4])),
            noise=float(math.exp(th[5])),
            mll=float(-res.fun) if np.isfinite(res.fun) else None,
            n_obs=int(n),
        )
        K = build_K(th)
        for jit in (0.0, 1e-5, 1e-4, 1e-3):
            try:
                self.L = cho_factor(K + jit * eye, lower=True, check_finite=False)
                break
            except np.linalg.LinAlgError:
                continue
        self.alpha = cho_solve(self.L, yn, check_finite=False)
        # Empirical residual std (leave-one-out shortcut via diagonal of K^{-1})
        K_inv_diag = np.sum(cho_solve(self.L, eye, check_finite=False) ** 2, axis=0)
        # Simpler & exact LOO residual: alpha_i / (K^{-1})_{ii}
        Kinv = cho_solve(self.L, eye, check_finite=False)
        loo_err = self.alpha / np.maximum(np.diag(Kinv), 1e-8)
        self.resid_std = float(np.clip(np.std(loo_err) * self.y_std, 0.02 * self.y_std, 0.6 * self.y_std))
        return self

    def predict_mean(self, U_cand: np.ndarray, tau_norm: np.ndarray) -> np.ndarray:
        """Exact posterior mean at candidates U_cand [M, 17] for fixed task tau_norm [4]."""
        U_cand = np.asarray(U_cand, dtype=np.float64)
        tau_norm = np.asarray(tau_norm, dtype=np.float64).reshape(1, 4)
        p = self.params
        Du = cdist(self.U, U_cand, metric='euclidean')
        Dt = cdist(self.T, tau_norm, metric='euclidean')  # [N, 1]
        Ku = _matern52_dist(Du, p['ls_u'])
        Kt = _matern52_dist(Dt, p['ls_t'])  # [N, 1]
        K_star = p['os_int'] * (Ku * Kt) + p['os_u'] * Ku + p['os_t'] * Kt
        mu_n = K_star.T @ self.alpha
        return self.y_mean + self.y_std * mu_n

    def to_dict(self) -> dict:
        return dict(
            name=self.name,
            y_mean=self.y_mean,
            y_std=self.y_std,
            params=self.params,
            resid_std=self.resid_std,
        )


class PracticeTask:
    """One continuous 17D aerospace practice task sampled from the Hierarchical GP generator.

    Supports instant evaluation at ANY continuous u in [0, 1]^17 with:
      - exact log-fuel mean + task-specific smooth Matérn-5/2 RFF path -> fuel_kg (NaN if infeasible)
      - exact 4-class physical constraint surfaces g_k(u) <= 0 feasible + task-specific RFF paths
      - violation v(u) = max(0, max_k g_k(u))
    """

    def __init__(
        self,
        task_id: str,
        split: str,
        tau_raw: np.ndarray,
        surfaces: dict,
        rff_bank: dict,
        g_shift: np.ndarray,
        extrapolation: str = '',
    ):
        self.task_id = task_id
        self.split = split
        self.extrapolation = extrapolation
        self.tau_raw = np.asarray(tau_raw, dtype=np.float64)
        self.tau_norm = normalize_task(self.tau_raw)
        self.surfaces = surfaces
        self.rff_bank = rff_bank  # {name: (omega, phase, weights, scale)}
        self.g_shift = np.asarray(g_shift, dtype=np.float64)  # [4]

    def _rff_eval(self, name: str, U: np.ndarray) -> np.ndarray:
        omega, phase, weights, scale = self.rff_bank[name]
        return float(scale) * (np.cos(U @ omega.T + phase) @ weights)

    def evaluate_batch(self, U: np.ndarray):
        """Evaluate [M, 17] normalized designs u in [0,1]^17.

        Returns (fuel_kg [M] with NaN for infeasible, G4 [M, 4], V [M], feasible [M] bool).
        """
        U = np.clip(np.asarray(U, dtype=np.float64), 0.0, 1.0)
        if U.ndim == 1:
            U = U.reshape(1, -1)
        M = len(U)
        G4 = np.empty((M, 4), dtype=np.float64)
        for k, cname in enumerate(CONSTRAINT_NAMES):
            mu = self.surfaces[cname].predict_mean(U, self.tau_norm)
            dev = self._rff_eval(cname, U)
            G4[:, k] = mu + dev + self.g_shift[k]

        V = np.maximum(0.0, np.max(G4, axis=1))
        feas = np.max(G4, axis=1) <= 0.0

        log_f = self.surfaces['log_fuel'].predict_mean(U, self.tau_norm) + self._rff_eval('log_fuel', U)
        fuel_all = np.exp(np.clip(log_f, math.log(500.0), math.log(250000.0)))
        Y = np.where(feas, fuel_all, np.nan)
        return Y, G4, V, feas

    def evaluate_one(self, u: np.ndarray):
        Y, G4, V, F = self.evaluate_batch(np.asarray(u, dtype=np.float64).reshape(1, -1))
        return float(Y[0]), G4[0].copy(), float(V[0]), bool(F[0])


class CandidateMenu:
    """Continuous dynamic hybrid candidate menu (M=256: 128 persistent global Sobol + 128 local adaptive).

    Shared identically between Stage 2 (Hierarchical GP continuous env) and Stage 3 (online RCAIDE).
    Guarantees zero duplicates against already-evaluated D_t and within the menu.
    """

    def __init__(self, dim: int = 17, n_global: int = 128, n_local: int = 128, seed: int = 0):
        self.dim = int(dim)
        self.n_global = int(n_global)
        self.n_local = int(n_local)
        self.size = self.n_global + self.n_local
        self.rng = np.random.default_rng(seed)
        # Pre-generate 512 scrambled Sobol points so we always have 128 fresh global points after masking
        self.global_pool = safe_sobol_random(self.dim, 512, int(seed) + 17)
        self.no_improve_steps = 0
        self.last_best_metric = None

    def _dedup_against(self, cands: np.ndarray, existing: np.ndarray, tol: float = 1e-6) -> np.ndarray:
        if len(existing) == 0 or len(cands) == 0:
            return cands
        d = cdist(cands, existing, metric='euclidean')
        keep = np.min(d, axis=1) > tol
        return cands[keep]

    def generate(self, U_obs: np.ndarray, Y_obs: np.ndarray, V_obs: np.ndarray, step: int, budget: int) -> np.ndarray:
        """Build [256, 17] hybrid candidate menu strictly from observed prefix D_t."""
        U_obs = np.asarray(U_obs, dtype=np.float64)
        feas = np.isfinite(Y_obs)
        if np.any(feas):
            f_idx = np.where(feas)[0]
            best_i = int(f_idx[np.argmin(Y_obs[f_idx])])
            anchor = U_obs[best_i]
            cur_metric = (0, float(Y_obs[best_i]))
        else:
            best_i = int(np.argmin(V_obs))
            anchor = U_obs[best_i]
            cur_metric = (1, float(V_obs[best_i]))

        if self.last_best_metric is not None:
            improved = (
                (cur_metric[0] < self.last_best_metric[0])
                or (cur_metric[0] == self.last_best_metric[0] and cur_metric[1] < self.last_best_metric[1] - 1e-9)
            )
            self.no_improve_steps = 0 if improved else (self.no_improve_steps + 1)
        self.last_best_metric = cur_metric

        # 1. Persistent global Sobol (128 points not in U_obs)
        g_avail = self._dedup_against(self.global_pool, U_obs)
        if len(g_avail) >= self.n_global:
            g_part = g_avail[:self.n_global]
        else:
            extra = self.rng.uniform(0.0, 1.0, size=(self.n_global - len(g_avail), self.dim))
            g_part = np.vstack([g_avail, extra])

        # 2. Local adaptive-radius candidates around anchor (128 points: 64 medium + 64 tight)
        prog = float(step) / max(float(budget), 1.0)
        # Shrink smoothly with progress, widen slightly if stuck
        r_med = float(np.clip(0.24 * (1.0 - 0.55 * prog) * (0.90 ** min(self.no_improve_steps, 5)), 0.06, 0.28))
        r_tight = 0.35 * r_med

        existing = np.vstack([U_obs, g_part]) if len(U_obs) > 0 else g_part
        local_pts = []
        tries = 0
        while len(local_pts) < self.n_local and tries < 20:
            tries += 1
            need = self.n_local - len(local_pts)
            n1 = (need + 1) // 2
            n2 = need - n1
            # Sparse coordinate perturbations (TuRBO-style partial dim mask) + full local Gaussian
            # ensures high-D 17D local search stays close in L2 without exploding to corners!
            batch1 = np.repeat(anchor[None, :], n1, axis=0)
            mask1 = self.rng.random((n1, self.dim)) < 0.50
            mask1[np.arange(n1), self.rng.integers(0, self.dim, size=n1)] = True
            batch1 = np.clip(batch1 + mask1 * self.rng.normal(0.0, r_med, size=(n1, self.dim)), 0.0, 1.0)

            batch2 = np.repeat(anchor[None, :], n2, axis=0)
            mask2 = self.rng.random((n2, self.dim)) < 0.35
            mask2[np.arange(n2), self.rng.integers(0, self.dim, size=n2)] = True
            batch2 = np.clip(batch2 + mask2 * self.rng.normal(0.0, r_tight, size=(n2, self.dim)), 0.0, 1.0)

            cand = np.vstack([batch1, batch2])
            cand = self._dedup_against(cand, existing)
            for row in cand:
                if len(local_pts) >= self.n_local:
                    break
                local_pts.append(row)
            if len(cand) > 0:
                existing = np.vstack([existing, cand])

        while len(local_pts) < self.n_local:
            local_pts.append(self.rng.uniform(0.0, 1.0, size=(self.dim,)))

        menu = np.vstack([g_part, np.asarray(local_pts[:self.n_local], dtype=np.float64)])
        return menu


class HierarchicalGPEnvSuite:
    """Fits 5 Hierarchical GP surfaces from the 16 real RCAIDE source tasks and generates
    96 continuous 17D aircraft practice tasks: 64 train / 16 val / 16 test (12 ID + 4 OOD).
    """

    def __init__(self, n_train: int = 64, n_val: int = 16, n_test_id: int = 12, n_test_ood: int = 4, seed: int = 20261220):
        self.n_train = n_train
        self.n_val = n_val
        self.n_test_id = n_test_id
        self.n_test_ood = n_test_ood
        self.seed = seed
        self.surfaces = {}
        self.tasks = {'train': [], 'val': [], 'test_id': [], 'test_ood': []}
        self.summary = {}

    def build(self, npz_path: Path = VAL_DIR / 'stage1_unified_dataset.npz'):
        t0 = time.perf_counter()
        d = np.load(npz_path, allow_pickle=False)
        U = normalize_x(d['X'])          # [1100, 17]
        T_norm = normalize_task(d['T'])  # [1100, 4]
        Y = d['Y']                       # [1100] (NaN if infeasible)
        G4 = d['G4']                     # [1100, 4]

        # Fit 5 joint surfaces on real source data ONLY (S4_01..S4_16)
        log_y = np.where(np.isfinite(Y), np.log(np.maximum(Y, 1.0)), np.nan)
        self.surfaces['log_fuel'] = JointSurfaceGP('log_fuel').fit(U, T_norm, log_y)
        for k, cname in enumerate(CONSTRAINT_NAMES):
            self.surfaces[cname] = JointSurfaceGP(cname).fit(U, T_norm, G4[:, k])

        # Generate task 4-tuples via independent scrambled Sobol / LHS per split
        def sample_taus_in_domain(n: int, s: int) -> np.ndarray:
            m = 1 << (n - 1).bit_length()
            u4 = safe_sobol_random(4, m, s)[:n]
            lo = TASK_MAIN_BOUNDS[:, 0]
            hi = TASK_MAIN_BOUNDS[:, 1]
            return lo + u4 * (hi - lo)

        def sample_taus_ood(n: int, s: int) -> list:
            rng = np.random.default_rng(s)
            lo = TASK_MAIN_BOUNDS[:, 0]
            hi = TASK_MAIN_BOUNDS[:, 1]
            out = []
            for i in range(n):
                u4 = rng.uniform(0.1, 0.9, size=4)
                tau = lo + u4 * (hi - lo)
                if i < n // 2:
                    # Low-Mach mild OOD: [0.51, 0.59]
                    tau[0] = 0.51 + 0.08 * rng.random()
                    tag = 'mach_low'
                else:
                    # High-altitude mild OOD: [13100, 14800] m
                    tau[3] = 13100.0 + 1700.0 * rng.random()
                    tag = 'alt_high'
                out.append((tau, tag))
            return out

        # Reference probe grid (512 Sobol points in [0,1]^17) to calibrate & verify realistic feasibility
        probe_u = safe_sobol_random(17, 512, self.seed + 999)

        def make_task(tid: str, split: str, tau_raw: np.ndarray, rng: np.random.Generator, extrap: str = ''):
            # Draw task-specific smooth Matérn-5/2 RFF paths per surface
            rff_bank = {}
            for sname, gp in self.surfaces.items():
                ls = gp.params['ls_u']
                # Scale task-specific smooth variation realistically from empirical residual std
                scale = (0.45 if sname == 'log_fuel' else 0.55) * gp.resid_std
                om, ph, wt = _sample_matern52_rff(17, ls, n_features=192, rng=rng)
                rff_bank[sname] = (om, ph, wt, scale)

            # Sample a realistic constraint-regime balance shift so different practice tasks
            # exhibit diverse active constraint regimes (throttle-limited, tank/mass-limited, mixed),
            # calibrated to keep global feasibility rate in a realistic [6%, 45%] range (never 0% or 100%).
            # Target feasible rate drawn across hard-to-moderate aerospace tasks:
            if split == 'test_ood':
                target_fr = float(rng.uniform(0.08, 0.25))
            else:
                target_fr = float(rng.uniform(0.08, 0.40))

            # Evaluate raw unshifted constraints on 512 global probe points
            g_raw = np.empty((len(probe_u), 4), dtype=np.float64)
            for k, cname in enumerate(CONSTRAINT_NAMES):
                om, ph, wt, sc = rff_bank[cname]
                g_raw[:, k] = self.surfaces[cname].predict_mean(probe_u, normalize_task(tau_raw)) + sc * (np.cos(probe_u @ om.T + ph) @ wt)

            # Add mild regime-dependent offset per constraint class (preserves physical correlation with tau:
            # high alt/Mach stresses throttle; long range/high payload stresses tank & mass)
            tn = normalize_task(tau_raw)
            regime_bias = np.array([
                0.04 * tn[3] + 0.02 * tn[0] + rng.normal(0.0, 0.03),   # throttle
                0.06 * tn[2] + 0.03 * tn[1] + rng.normal(0.0, 0.04),   # mass
                0.08 * tn[1] + 0.04 * tn[2] + rng.normal(0.0, 0.05),   # tank
                0.03 * tn[3] - 0.03 * tn[0] + rng.normal(0.0, 0.03),   # stall_thrust
            ], dtype=np.float64)
            g_biased = g_raw + regime_bias[None, :]

            # Calibrate single scalar threshold shift delta_0 so max_k(g_biased + delta_0) <= 0
            # achieves target_fr on the 512 global probe grid.
            max_g = np.max(g_biased, axis=1)
            q_val = float(np.quantile(max_g, target_fr))
            g_shift = regime_bias - q_val

            task = PracticeTask(
                task_id=tid, split=split, tau_raw=tau_raw,
                surfaces=self.surfaces, rff_bank=rff_bank,
                g_shift=g_shift, extrapolation=extrap,
            )
            # Audit on probe grid
            yp, gp4, vp, fp = task.evaluate_batch(probe_u)
            inf_mask = ~fp
            dom = {c: 0 for c in CONSTRAINT_NAMES}
            if np.any(inf_mask):
                worst = np.argmax(gp4[inf_mask], axis=1)
                for ci in range(4):
                    dom[CONSTRAINT_NAMES[ci]] = int(np.sum(worst == ci))
            stats = dict(
                task_id=tid, split=split, extrapolation=extrap,
                tau=tau_raw.tolist(),
                probe_feasible_rate=float(fp.mean()),
                probe_best_fuel_kg=float(np.nanmin(yp)) if np.any(fp) else None,
                probe_median_fuel_kg=float(np.nanmedian(yp)) if np.any(fp) else None,
                dominant_infeasible=dom,
                best_probe_u=probe_u[int(np.nanargmin(yp))].tolist() if np.any(fp) else None,
            )
            return task, stats

        rng = np.random.default_rng(self.seed)
        all_stats = []

        for split, n_cnt, s_off in [
            ('train', self.n_train, 101),
            ('val', self.n_val, 202),
            ('test_id', self.n_test_id, 303),
        ]:
            taus = sample_taus_in_domain(n_cnt, self.seed + s_off)
            for i, tau in enumerate(taus):
                tid = f'HGP_{split}_{i+1:02d}'
                tk, st = make_task(tid, split, tau, rng)
                self.tasks[split].append(tk)
                all_stats.append(st)

        for i, (tau, tag) in enumerate(sample_taus_ood(self.n_test_ood, self.seed + 404)):
            tid = f'HGP_test_ood_{i+1:02d}'
            tk, st = make_task(tid, 'test_ood', tau, rng, extrap=tag)
            self.tasks['test_ood'].append(tk)
            all_stats.append(st)

        # Compute cross-task differentiation check on test_id+test_ood (16 tasks)
        test_tasks = self.tasks['test_id'] + self.tasks['test_ood']
        test_stats = [s for s in all_stats if s['split'] in ('test_id', 'test_ood')]
        top_us = np.array([s['best_probe_u'] for s in test_stats])
        x_infeas = 0
        x_degs = []
        for i, ti in enumerate(test_tasks):
            for j, tj in enumerate(test_tasks):
                if i == j:
                    continue
                yj, _, _, fj = tj.evaluate_one(top_us[i])
                if not fj:
                    x_infeas += 1
                else:
                    bj = test_stats[j]['probe_best_fuel_kg']
                    x_degs.append((yj - bj) / bj * 100.0)

        self.summary = dict(
            schema='msca1_hier_gp_env_v1',
            generated_at=now_iso(),
            source_npz=str(npz_path),
            source_npz_sha256=sha_file(npz_path),
            seed=self.seed,
            fit_seconds=round(time.perf_counter() - t0, 2),
            splits={k: len(v) for k, v in self.tasks.items()},
            surfaces={k: v.to_dict() for k, v in self.surfaces.items()},
            probe_feas_rate_summary={
                k: dict(
                    min=float(min(s['probe_feasible_rate'] for s in all_stats if s['split'] == k)),
                    mean=float(np.mean([s['probe_feasible_rate'] for s in all_stats if s['split'] == k])),
                    max=float(max(s['probe_feasible_rate'] for s in all_stats if s['split'] == k)),
                )
                for k in ('train', 'val', 'test_id', 'test_ood')
            },
            test16_cross_transfer=dict(
                off_diag_pairs=len(test_tasks) * (len(test_tasks) - 1),
                infeasible_count=x_infeas,
                infeasible_rate=x_infeas / (len(test_tasks) * (len(test_tasks) - 1)),
                mean_deg_pct_if_feas=(float(np.mean(x_degs)) if x_degs else None),
            ),
            dominant_constraint_totals={
                c: int(sum(s['dominant_infeasible'][c] for s in all_stats))
                for c in CONSTRAINT_NAMES
            },
        )
        return self


if __name__ == '__main__':
    suite = HierarchicalGPEnvSuite().build()
    print(json.dumps(suite.summary, ensure_ascii=False, indent=2))
