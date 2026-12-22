# -*- coding: utf-8 -*-
"""MSCA-2 Stage 2.1: Wide-Spectrum Feasibility 17D Hierarchical GP Aircraft Practice Environment.

Strictly fits ONLY on the 16 real RCAIDE source tasks (S4_01..S4_16, 1,100 real records read-only
from msca_1/validation/stage1_unified_dataset.npz). NEVER accesses D4/I4/O4 holdout/test tasks.

Key upgrade over MSCA-1:
  - Uniformly covers THREE feasibility regimes across all 96 continuous 17D practice tasks
    (64 train / 16 val / 12 test_id / 4 test_ood):
      * Tight  : [5%, 25%]
      * Medium : [25%, 50%]
      * Loose  : [50%, 75%]
  - Eliminates the conservative bias caused by MSCA-1's narrow [8%, 40%] practice distribution.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

import json
import math
import time
from pathlib import Path
import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.optimize import minimize
from scipy.spatial.distance import cdist

from gp_atoms_v2 import (
    CONSTRAINT_NAMES,
    MSCA1_DIR,
    TASK_MAIN_BOUNDS,
    VAL_DIR,
    X_BOUNDS,
    augment_aircraft_task,
    normalize_aircraft_task_4d,
    now_iso,
    safe_sobol_random,
    sha_file,
)

SQRT5 = math.sqrt(5.0)
STAGE1_NPZ_RO = MSCA1_DIR / 'validation' / 'stage1_unified_dataset.npz'


def _normalize_x(x_raw: np.ndarray) -> np.ndarray:
    x_raw = np.asarray(x_raw, dtype=np.float64)
    return (x_raw - X_BOUNDS[:, 0]) / (X_BOUNDS[:, 1] - X_BOUNDS[:, 0])


def _matern52_dist(D: np.ndarray, ls: float) -> np.ndarray:
    r = SQRT5 * D / max(float(ls), 1e-4)
    return (1.0 + r + (r * r) / 3.0) * np.exp(-r)


def _sample_matern52_rff(dim: int, lengthscale: float, n_features: int, rng: np.random.Generator):
    z = rng.standard_normal((n_features, dim))
    chi = rng.chisquare(df=5.0, size=(n_features, 1))
    omega = (SQRT5 / max(float(lengthscale), 1e-4)) * z / np.sqrt(chi / 5.0)
    phase = rng.uniform(0.0, 2.0 * math.pi, size=(n_features,))
    weights = rng.standard_normal((n_features,)) * math.sqrt(2.0 / n_features)
    return omega, phase, weights


class JointSurfaceGP:
    """Separable + interaction Matérn-5/2 GP over (u in [0,1]^17, tau_4d in [-1,1]^4)."""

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
            ls_u=float(math.exp(th[0])), ls_t=float(math.exp(th[1])),
            os_int=float(math.exp(th[2])), os_u=float(math.exp(th[3])),
            os_t=float(math.exp(th[4])), noise=float(math.exp(th[5])),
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
        Kinv = cho_solve(self.L, eye, check_finite=False)
        loo_err = self.alpha / np.maximum(np.diag(Kinv), 1e-8)
        self.resid_std = float(np.clip(np.std(loo_err) * self.y_std, 0.02 * self.y_std, 0.6 * self.y_std))
        return self

    def predict_mean(self, U_cand: np.ndarray, tau_norm_4d: np.ndarray) -> np.ndarray:
        U_cand = np.asarray(U_cand, dtype=np.float64)
        tau_norm_4d = np.asarray(tau_norm_4d, dtype=np.float64).reshape(1, 4)
        p = self.params
        Du = cdist(self.U, U_cand, metric='euclidean')
        Dt = cdist(self.T, tau_norm_4d, metric='euclidean')
        Ku = _matern52_dist(Du, p['ls_u'])
        Kt = _matern52_dist(Dt, p['ls_t'])
        K_star = p['os_int'] * (Ku * Kt) + p['os_u'] * Ku + p['os_t'] * Kt
        mu_n = K_star.T @ self.alpha
        return self.y_mean + self.y_std * mu_n

    def to_dict(self) -> dict:
        return dict(
            name=self.name, y_mean=self.y_mean, y_std=self.y_std,
            params=self.params, resid_std=self.resid_std,
        )


class WideSpectrumAircraftTask:
    """One 17D continuous aerospace practice task with 6D physics-augmented tau_feat & regime tag."""

    def __init__(
        self,
        task_id: str,
        split: str,
        regime: str,
        tau_raw: np.ndarray,
        surfaces: dict,
        rff_bank: dict,
        g_shift: np.ndarray,
        extrapolation: str = '',
    ):
        self.task_id = task_id
        self.split = split
        self.regime = regime
        self.extrapolation = extrapolation
        self.dim = 17
        self.tau_raw = np.asarray(tau_raw, dtype=np.float64).reshape(4)
        self.tau_norm_4d = normalize_aircraft_task_4d(self.tau_raw)
        self.tau_feat = augment_aircraft_task(self.tau_raw)  # 6D physics feature
        self.surfaces = surfaces
        self.rff_bank = rff_bank
        self.g_shift = np.asarray(g_shift, dtype=np.float64)
        self.probe_best_fuel = None
        self.probe_best_u = None
        self.probe_feas_rate = None

    def _rff_eval(self, name: str, U: np.ndarray) -> np.ndarray:
        omega, phase, weights, scale = self.rff_bank[name]
        return float(scale) * (np.cos(U @ omega.T + phase) @ weights)

    def evaluate_batch(self, U: np.ndarray):
        U = np.clip(np.asarray(U, dtype=np.float64), 0.0, 1.0)
        if U.ndim == 1:
            U = U.reshape(1, -1)
        M = len(U)
        G4 = np.empty((M, 4), dtype=np.float64)
        for k, cname in enumerate(CONSTRAINT_NAMES):
            mu = self.surfaces[cname].predict_mean(U, self.tau_norm_4d)
            dev = self._rff_eval(cname, U)
            G4[:, k] = mu + dev + self.g_shift[k]
        V = np.maximum(0.0, np.max(G4, axis=1))
        feas = np.max(G4, axis=1) <= 0.0
        log_f = self.surfaces['log_fuel'].predict_mean(U, self.tau_norm_4d) + self._rff_eval('log_fuel', U)
        fuel_all = np.exp(np.clip(log_f, math.log(500.0), math.log(250000.0)))
        Y = np.where(feas, fuel_all, np.nan)
        return Y, G4, V, feas

    def evaluate_one(self, u: np.ndarray):
        Y, G4, V, F = self.evaluate_batch(np.asarray(u, dtype=np.float64).reshape(1, -1))
        return float(Y[0]), G4[0].copy(), float(V[0]), bool(F[0])


class WideSpectrumHierGPEnv:
    """96 continuous 17D aerospace practice tasks uniformly spanning Tight [5%,25%], Medium [25%,50%],
    and Loose [50%,75%] feasibility regimes (64 train / 16 val / 12 test_id / 4 test_ood)."""

    def __init__(self, n_train: int = 64, n_val: int = 16, n_test_id: int = 12, n_test_ood: int = 4, seed: int = 20261222):
        self.n_train = n_train
        self.n_val = n_val
        self.n_test_id = n_test_id
        self.n_test_ood = n_test_ood
        self.seed = seed
        self.surfaces = {}
        self.tasks = {'train': [], 'val': [], 'test_id': [], 'test_ood': []}
        self.summary = {}

    def build(self, npz_path: Path = STAGE1_NPZ_RO):
        t0 = time.perf_counter()
        d = np.load(npz_path, allow_pickle=False)
        U = _normalize_x(d['X'])
        T_norm = normalize_aircraft_task_4d(d['T'])
        Y = d['Y']
        G4 = d['G4']

        log_y = np.where(np.isfinite(Y), np.log(np.maximum(Y, 1.0)), np.nan)
        self.surfaces['log_fuel'] = JointSurfaceGP('log_fuel').fit(U, T_norm, log_y)
        for k, cname in enumerate(CONSTRAINT_NAMES):
            self.surfaces[cname] = JointSurfaceGP(cname).fit(U, T_norm, G4[:, k])

        def sample_taus_in_domain(n: int, s: int) -> np.ndarray:
            u4 = safe_sobol_random(4, n, s)
            lo = TASK_MAIN_BOUNDS[:, 0]
            hi = TASK_MAIN_BOUNDS[:, 1]
            return lo + u4 * (hi - lo)

        def sample_taus_ood(n: int, s: int) -> list:
            r = np.random.default_rng(s)
            lo = TASK_MAIN_BOUNDS[:, 0]
            hi = TASK_MAIN_BOUNDS[:, 1]
            out = []
            for i in range(n):
                u4 = r.uniform(0.12, 0.88, size=4)
                tau = lo + u4 * (hi - lo)
                if i < n // 2:
                    tau[0] = 0.51 + 0.08 * r.random()
                    tag = 'mach_low'
                else:
                    tau[3] = 13050.0 + 1450.0 * r.random()
                    tag = 'alt_high'
                out.append((tau, tag))
            return out

        probe_u = safe_sobol_random(17, 1024, self.seed + 999)
        rng = np.random.default_rng(self.seed)

        # Assign balanced 3-regime feasibility targets correlated with physical task severity
        # (high altitude / long range naturally tilt tighter, low altitude / shorter range tilt looser,
        # while still stratifying each split evenly across tight/medium/loose!).
        def assign_regimes(taus_raw, is_ood=False):
            n = len(taus_raw)
            # Compute physical difficulty score from normalized (H, R, Pay)
            t4s = np.array([normalize_aircraft_task_4d(t) for t in taus_raw])
            sev = 0.45 * t4s[:, 3] + 0.30 * t4s[:, 1] + 0.25 * t4s[:, 2]
            order = np.argsort(sev)  # ascending: easiest -> hardest
            regimes = ['medium'] * n
            frs = [0.35] * n
            if is_ood:
                # 4 OOD tasks: 2 tight [6%, 22%], 1 medium [26%, 45%], 1 loose [50%, 68%]
                bands = [('loose', 0.50, 0.68), ('medium', 0.26, 0.45), ('tight', 0.08, 0.22), ('tight', 0.06, 0.18)]
                for rank_i, idx in enumerate(order):
                    reg, lo_fr, hi_fr = bands[rank_i % len(bands)]
                    regimes[int(idx)] = reg
                    frs[int(idx)] = float(rng.uniform(lo_fr, hi_fr))
            else:
                n_loose = n // 3
                n_med = n // 3
                for rank_i, idx in enumerate(order):
                    if rank_i < n_loose:
                        regimes[int(idx)] = 'loose'
                        frs[int(idx)] = float(rng.uniform(0.50, 0.75))
                    elif rank_i < n_loose + n_med:
                        regimes[int(idx)] = 'medium'
                        frs[int(idx)] = float(rng.uniform(0.25, 0.50))
                    else:
                        regimes[int(idx)] = 'tight'
                        frs[int(idx)] = float(rng.uniform(0.05, 0.25))
            return regimes, frs

        def make_task(tid: str, split: str, regime: str, target_fr: float, tau_raw: np.ndarray, extrap: str = ''):
            rff_bank = {}
            for sname, gp in self.surfaces.items():
                ls = gp.params['ls_u']
                scale = (0.45 if sname == 'log_fuel' else 0.55) * gp.resid_std
                om, ph, wt = _sample_matern52_rff(17, ls, n_features=192, rng=rng)
                rff_bank[sname] = (om, ph, wt, scale)

            tn = normalize_aircraft_task_4d(tau_raw)
            g_raw = np.empty((len(probe_u), 4), dtype=np.float64)
            for k, cname in enumerate(CONSTRAINT_NAMES):
                om, ph, wt, sc = rff_bank[cname]
                g_raw[:, k] = self.surfaces[cname].predict_mean(probe_u, tn) + sc * (np.cos(probe_u @ om.T + ph) @ wt)

            regime_bias = np.array([
                0.05 * tn[3] + 0.02 * tn[0] + rng.normal(0.0, 0.03),
                0.06 * tn[2] + 0.03 * tn[1] + rng.normal(0.0, 0.04),
                0.08 * tn[1] + 0.04 * tn[2] + rng.normal(0.0, 0.05),
                0.03 * tn[3] - 0.03 * tn[0] + rng.normal(0.0, 0.03),
            ], dtype=np.float64)
            g_biased = g_raw + regime_bias[None, :]
            max_g = np.max(g_biased, axis=1)
            q_val = float(np.quantile(max_g, target_fr))
            g_shift = regime_bias - q_val

            task = WideSpectrumAircraftTask(
                task_id=tid, split=split, regime=regime, tau_raw=tau_raw,
                surfaces=self.surfaces, rff_bank=rff_bank, g_shift=g_shift, extrapolation=extrap,
            )
            yp, gp4, vp, fp = task.evaluate_batch(probe_u)
            task.probe_feas_rate = float(fp.mean())
            if np.any(fp):
                bi = int(np.nanargmin(yp))
                task.probe_best_fuel = float(yp[bi])
                task.probe_best_u = probe_u[bi].copy()
            inf_mask = ~fp
            dom = {c: 0 for c in CONSTRAINT_NAMES}
            if np.any(inf_mask):
                worst = np.argmax(gp4[inf_mask], axis=1)
                for ci in range(4):
                    dom[CONSTRAINT_NAMES[ci]] = int(np.sum(worst == ci))
            stats = dict(
                task_id=tid, split=split, regime=regime, extrapolation=extrap,
                tau=tau_raw.tolist(), probe_feasible_rate=task.probe_feas_rate,
                probe_best_fuel_kg=task.probe_best_fuel, dominant_infeasible=dom,
            )
            return task, stats

        all_stats = []
        for sp_name, n_cnt, s_off in [('train', self.n_train, 101), ('val', self.n_val, 202), ('test_id', self.n_test_id, 303)]:
            taus = sample_taus_in_domain(n_cnt, self.seed + s_off)
            regs, frs = assign_regimes(taus, is_ood=False)
            for i, (tau, reg, fr) in enumerate(zip(taus, regs, frs)):
                tid = f'HGP2_{sp_name}_{i+1:02d}'
                tk, st = make_task(tid, sp_name, reg, fr, tau)
                self.tasks[sp_name].append(tk)
                all_stats.append(st)

        ood_pairs = sample_taus_ood(self.n_test_ood, self.seed + 404)
        ood_taus = [x[0] for x in ood_pairs]
        ood_regs, ood_frs = assign_regimes(ood_taus, is_ood=True)
        for i, ((tau, tag), reg, fr) in enumerate(zip(ood_pairs, ood_regs, ood_frs)):
            tid = f'HGP2_test_ood_{i+1:02d}'
            tk, st = make_task(tid, 'test_ood', reg, fr, tau, extrap=tag)
            self.tasks['test_ood'].append(tk)
            all_stats.append(st)

        # Cross-task Top-1 transfer check on test16
        test16 = self.tasks['test_id'] + self.tasks['test_ood']
        x_infeas = 0
        x_degs = []
        for i, ti in enumerate(test16):
            for j, tj in enumerate(test16):
                if i == j or ti.probe_best_u is None:
                    continue
                yj, _, _, fj = tj.evaluate_one(ti.probe_best_u)
                if not fj:
                    x_infeas += 1
                elif tj.probe_best_fuel:
                    x_degs.append((yj - tj.probe_best_fuel) / tj.probe_best_fuel * 100.0)

        self.summary = dict(
            schema='msca2_wide_hier_gp_env_v1',
            generated_at=now_iso(),
            source_npz=str(npz_path),
            source_npz_sha256=sha_file(npz_path),
            seed=self.seed,
            fit_seconds=round(time.perf_counter() - t0, 2),
            splits={k: len(v) for k, v in self.tasks.items()},
            regime_counts={
                sp: {reg: sum(1 for t in v if t.regime == reg) for reg in ('tight', 'medium', 'loose')}
                for sp, v in self.tasks.items()
            },
            probe_feas_rate_summary={
                k: dict(
                    min=round(min(s['probe_feasible_rate'] for s in all_stats if s['split'] == k), 4),
                    mean=round(float(np.mean([s['probe_feasible_rate'] for s in all_stats if s['split'] == k])), 4),
                    max=round(max(s['probe_feasible_rate'] for s in all_stats if s['split'] == k), 4),
                )
                for k in ('train', 'val', 'test_id', 'test_ood')
            },
            test16_cross_transfer=dict(
                off_diag_pairs=len(test16) * (len(test16) - 1),
                infeasible_count=x_infeas,
                infeasible_rate=round(x_infeas / max(len(test16) * (len(test16) - 1), 1), 4),
                mean_deg_pct_if_feas=(round(float(np.mean(x_degs)), 3) if x_degs else None),
            ),
            surfaces={k: v.to_dict() for k, v in self.surfaces.items()},
        )
        return self
