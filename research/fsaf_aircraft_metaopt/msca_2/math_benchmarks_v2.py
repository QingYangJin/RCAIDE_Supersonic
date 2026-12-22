# -*- coding: utf-8 -*-
"""MSCA-2 Stage 1.1: Level 1 Controllable Multi-Task Active-Constraint-Drift Math Benchmarks.

Three families (all K_c = 4 nonlinear constraints g_1..g_4 <= 0, 4D task vector tau in [-1, 1]^4
controlling BOTH objective translation/rotation/scaling AND active-constraint tightness drift
across Tight [8%,25%], Medium [25%,45%], and Loose [45%,65%] feasibility regimes):
  1. MT-Constrained-Ellipsoid (10D)
  2. MT-Constrained-Hartmann  (6D)
  3. MT-Constrained-Ackley    (12D)

Splits per family (strict zero leakage):
  - 48 train tasks (ID)
  - 12 val tasks   (ID, strict hyperparameter & early-stopping selection)
  - 30 test tasks  (24 ID + 6 OOD with |tau_j| in [1.15, 1.45])
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

import math
import numpy as np
from scipy.optimize import minimize

from gp_atoms_v2 import augment_math_task, safe_sobol_random

# Standard Hartmann-6 constants
_HART_ALPHA = np.array([1.0, 1.2, 3.0, 3.2], dtype=np.float64)
_HART_A = np.array([
    [10.0, 3.0, 17.0, 3.5, 1.7, 8.0],
    [0.05, 10.0, 17.0, 0.1, 8.0, 14.0],
    [3.0, 3.5, 1.7, 10.0, 17.0, 8.0],
    [17.0, 8.0, 0.05, 10.0, 0.1, 14.0],
], dtype=np.float64)
_HART_P = 1e-4 * np.array([
    [1312, 1696, 5569, 124, 8283, 5886],
    [2329, 4135, 8307, 3736, 1004, 9991],
    [2348, 1451, 3522, 2883, 3047, 6650],
    [4047, 8828, 8732, 5743, 1091, 381],
], dtype=np.float64)


class MathTask:
    """One controllable multi-task constrained optimization problem in [0, 1]^d with K_c=4."""

    def __init__(
        self,
        family: str,
        task_id: str,
        split: str,
        dim: int,
        tau_4d: np.ndarray,
        regime: str,
        target_fr: float,
        seed: int,
        extrapolation: str = '',
    ):
        self.family = family
        self.task_id = task_id
        self.split = split
        self.dim = int(dim)
        self.tau_4d = np.asarray(tau_4d, dtype=np.float64).reshape(4)
        self.tau_feat = augment_math_task(self.tau_4d)
        self.regime = regime
        self.target_fr = float(target_fr)
        self.extrapolation = extrapolation
        self.seed = int(seed)

        rng = np.random.default_rng(self.seed)
        # Task-driven center shift & orthogonal Givens rotation (smooth function of tau_4d!)
        # Keep deterministic shared projection matrices per family so tau meaningfully maps to task physics!
        fam_rng = np.random.default_rng({'ellipsoid': 1001, 'hartmann': 2002, 'ackley': 3003}[family])
        self._proj_center = fam_rng.normal(0.0, 1.0, size=(4, self.dim))
        self._proj_center /= (np.linalg.norm(self._proj_center, axis=0, keepdims=True) + 1e-8)
        self._proj_cons = fam_rng.normal(0.0, 1.0, size=(4, self.dim))
        self._proj_cons /= (np.linalg.norm(self._proj_cons, axis=1, keepdims=True) + 1e-8)
        self._proj_quad = fam_rng.normal(0.0, 1.0, size=(4, self.dim))
        self._proj_quad /= (np.linalg.norm(self._proj_quad, axis=1, keepdims=True) + 1e-8)

        # Realistic per-task unobserved shift (mirrors real MDO where neighboring task designs fail active walls ~65-75%!)
        self._eps_c = rng.normal(0.0, 0.28, size=self.dim)
        self._eps_g = rng.normal(0.0, 0.10, size=4)

        # Push unconstrained objective center strongly across the active constraint boundary so the true
        # constrained optimum sits tightly on active constraint walls (matching real 17D RCAIDE ~73% transfer infeas!)
        active_dir = (
            max(0.0, self.tau_4d[0]) * self._proj_cons[0]
            + max(0.0, self.tau_4d[1]) * self._proj_cons[1]
            + max(0.0, -self.tau_4d[0]) * self._proj_cons[2]
            + max(0.0, -self.tau_4d[1]) * self._proj_cons[3]
        )
        ad_n = np.linalg.norm(active_dir)
        if ad_n > 1e-8:
            active_dir = active_dir / ad_n

        # Objective center x_star in [0.06, 0.94]^d shifted strongly along active constraint normal + task residual
        self.x_center = np.clip(
            0.5 + 0.32 * active_dir + 0.18 * (self.tau_4d @ self._proj_center) + self._eps_c,
            0.06, 0.94,
        )
        # Smooth Givens rotation on first 4 pairs controlled by tau[0], tau[1]
        self.rot = np.eye(self.dim, dtype=np.float64)
        for p_i in range(0, min(self.dim - 1, 8), 2):
            ang = 0.55 * self.tau_4d[p_i % 4] + 0.30 * self.tau_4d[(p_i + 1) % 4]
            ca, sa = math.cos(ang), math.sin(ang)
            self.rot[p_i, p_i] = ca
            self.rot[p_i, p_i + 1] = -sa
            self.rot[p_i + 1, p_i] = sa
            self.rot[p_i + 1, p_i + 1] = ca

        # Anisotropic scaling controlled by tau[2]
        idx = np.linspace(0.0, 1.0, self.dim)
        self.ellip_weights = np.power(10.0, (1.2 + 0.5 * np.tanh(self.tau_4d[2])) * idx)

        # Hartmann task-shifted multimodal basins (smooth large basin shift along active walls + task residual)
        self.hart_alpha = _HART_ALPHA * (1.0 + 0.35 * np.tanh(self.tau_4d) + rng.normal(0.0, 0.15, size=4))
        if self.family == 'hartmann':
            p_shift = 0.28 * active_dir + 0.16 * np.tanh(self.tau_4d @ self._proj_center) + self._eps_c
            self.hart_P = np.clip(_HART_P + p_shift[None, :], 0.05, 0.95)
        else:
            self.hart_P = None

        # Standardize each raw constraint to zero-mean, unit-std on probe grid FIRST so NO constraint
        # holds an artificial constant positive bias; THEN apply strong symmetric tau-driven active-constraint drift!
        probe_u = safe_sobol_random(self.dim, 2048, self.seed + 9999)
        g_raw = self._raw_constraints_unnorm(probe_u)
        self._g_mean = np.mean(g_raw, axis=0)
        self._g_std = np.maximum(np.std(g_raw, axis=0), 1e-6)
        g_norm = (g_raw - self._g_mean[None, :]) / self._g_std[None, :]

        # Symmetric task-driven active-constraint drift: every constraint g0..g3 rotates between active & slack with tau!
        self.regime_bias = np.array([
            +1.35 * self.tau_4d[0] + 0.45 * self.tau_4d[2],
            +1.35 * self.tau_4d[1] + 0.45 * self.tau_4d[3],
            -1.35 * self.tau_4d[0] + 0.45 * self.tau_4d[3],
            -1.35 * self.tau_4d[1] + 0.45 * self.tau_4d[2],
        ], dtype=np.float64) + self._eps_g

        g_biased = g_norm + self.regime_bias[None, :]
        # Calibrate global scalar threshold delta_0 so exact probe feasible fraction equals target_fr
        max_g = np.max(g_biased, axis=1)
        q_val = float(np.quantile(max_g, self.target_fr))
        self.g_shift = self.regime_bias - q_val

        # Compute accurate reference optimum f_opt & f_worst on dense probe + local refinement
        y_p, g_p, v_p, f_p = self.evaluate_batch(probe_u)
        feas_idx = np.where(f_p)[0]
        if len(feas_idx) == 0:
            # Safety nudge to ensure >= 2% feasibility on probe
            q_val2 = float(np.quantile(max_g, max(self.target_fr, 0.06)))
            self.g_shift = self.regime_bias - q_val2
            y_p, g_p, v_p, f_p = self.evaluate_batch(probe_u)
            feas_idx = np.where(f_p)[0]

        self.probe_feas_rate = float(f_p.mean())
        best_i = int(feas_idx[np.argmin(y_p[feas_idx])])
        best_u = probe_u[best_i].copy()
        best_y = float(y_p[best_i])
        self.f_worst_feas = float(np.max(y_p[feas_idx]))
        self.f_median_feas = float(np.median(y_p[feas_idx]))

        # Local feasible coordinate / Nelder-Mead polish around top-3 feasible probe points for crisp f_opt
        top3 = feas_idx[np.argsort(y_p[feas_idx])[:3]]
        for idx0 in top3:
            u0 = probe_u[int(idx0)].copy()
            def pen_obj(u):
                uc = np.clip(u, 0.0, 1.0)
                fval = float(self._raw_objective(uc.reshape(1, -1))[0])
                gv = self._raw_constraints(uc.reshape(1, -1))[0] + self.g_shift
                viol = max(0.0, float(np.max(gv)))
                return fval + 1e4 * viol * viol + 1e2 * viol
            res = minimize(pen_obj, u0, method='Nelder-Mead', options={'maxiter': 250, 'xatol': 1e-4, 'fatol': 1e-4})
            uc = np.clip(res.x, 0.0, 1.0)
            yc, _, _, fc = self.evaluate_one(uc)
            if fc and yc < best_y:
                best_y = yc
                best_u = uc.copy()

        self.f_opt = float(best_y)
        self.u_opt = best_u
        self.regret_scale = max(self.f_median_feas - self.f_opt, 1e-3)
        self.infeas_penalty_regret = max(self.f_worst_feas - self.f_opt, 1.5 * self.regret_scale)

        # Record dominant infeasible constraint distribution for diagnostics
        inf_mask = ~f_p
        self.dom_counts = [0, 0, 0, 0]
        if np.any(inf_mask):
            worst_k = np.argmax(g_p[inf_mask], axis=1)
            for k in range(4):
                self.dom_counts[k] = int(np.sum(worst_k == k))

    def _raw_objective(self, U: np.ndarray) -> np.ndarray:
        U = np.asarray(U, dtype=np.float64)
        if self.family == 'ellipsoid':
            # Rotated anisotropic ellipsoid with task-driven scale
            z = (U - self.x_center[None, :]) @ self.rot.T
            scale = 1.0 + 0.3 * np.tanh(self.tau_4d[3])
            val = scale * np.sum(self.ellip_weights[None, :] * (z ** 2), axis=1)
            return val
        elif self.family == 'hartmann':
            # Perturbed multimodal Hartmann-6 with task-shifted basins & smooth rotation (minimization; shift +4.5)
            X = np.clip(0.5 + (U - 0.5) @ self.rot.T, 0.0, 1.0)
            diff = X[:, None, :] - self.hart_P[None, :, :]  # [M, 4, 6]
            inner = np.sum(_HART_A[None, :, :] * (diff ** 2), axis=2)  # [M, 4]
            val = -np.sum(self.hart_alpha[None, :] * np.exp(-inner), axis=1) + 4.5
            return val
        elif self.family == 'ackley':
            # Shifted rotated Ackley-12 scaled to [-3, 3]^12 around x_center
            z = 6.0 * ((U - self.x_center[None, :]) @ self.rot.T)
            d = float(self.dim)
            t1 = -20.0 * np.exp(-0.2 * np.sqrt(np.sum(z ** 2, axis=1) / d))
            freq = 2.0 * math.pi * (1.0 + 0.12 * np.tanh(self.tau_4d[3]))
            t2 = -np.exp(np.sum(np.cos(freq * z), axis=1) / d)
            return t1 + t2 + 20.0 + math.e
        raise ValueError(f'Unknown family: {self.family}')

    def _raw_constraints_unnorm(self, U: np.ndarray) -> np.ndarray:
        """4 coupled nonlinear constraints whose active boundaries cut near the unconstrained optimum
        so the constrained optimum sits on active constraint walls that rotate/drift strongly with tau."""
        U = np.asarray(U, dtype=np.float64)
        M = len(U)
        d = self.dim
        z = U - self.x_center[None, :]  # [M, d]
        G = np.empty((M, 4), dtype=np.float64)

        # g0: linear-quadratic half-space along direction p0
        p0 = self._proj_cons[0]
        G[:, 0] = (U - 0.5) @ p0 + 0.35 * np.mean(z ** 2, axis=1) + 0.15 * np.sin(math.pi * U[:, 0])

        # g1: coupled hypersphere + linear tilt (mimics structural/mass envelope)
        c1 = np.clip(self.x_center + 0.25 * self._proj_cons[1], 0.05, 0.95)
        G[:, 1] = np.sqrt(np.mean((U - c1[None, :]) ** 2, axis=1) + 1e-8) + 0.30 * ((U - 0.5) @ self._proj_quad[1])

        # g2: nonlinear sinusoidal corridor (mimics aerodynamic/stall margin)
        p2 = self._proj_cons[2]
        G[:, 2] = 0.70 * ((U - 0.5) @ p2) + 0.25 * np.cos(2.0 * math.pi * (U[:, 0] - U[:, min(1, d - 1)])) + 0.20 * (U[:, min(2, d - 1)] ** 2)

        # g3: opposite-direction quadratic coupling (mimics tank/range volume trade-off against g0)
        p3 = self._proj_cons[3]
        G[:, 3] = 0.65 * ((U - 0.5) @ p3) + 0.45 * np.mean((U[:, :min(4, d)] - 0.5) ** 2, axis=1) - 0.25 * ((U - 0.5) @ p0)
        return G

    def _raw_constraints(self, U: np.ndarray) -> np.ndarray:
        g_raw = self._raw_constraints_unnorm(U)
        return (g_raw - self._g_mean[None, :]) / self._g_std[None, :]

    def evaluate_batch(self, U: np.ndarray):
        U = np.clip(np.asarray(U, dtype=np.float64), 0.0, 1.0)
        if U.ndim == 1:
            U = U.reshape(1, -1)
        G = self._raw_constraints(U) + self.g_shift[None, :]
        V = np.maximum(0.0, np.max(G, axis=1))
        feas = np.max(G, axis=1) <= 0.0
        f_all = self._raw_objective(U)
        Y = np.where(feas, f_all, np.nan)
        return Y, G, V, feas

    def evaluate_one(self, u: np.ndarray):
        Y, G, V, F = self.evaluate_batch(np.asarray(u, dtype=np.float64).reshape(1, -1))
        return float(Y[0]), G[0].copy(), float(V[0]), bool(F[0])


def build_math_family(family: str, seed: int = 20261222) -> dict:
    """Build 48 train / 12 val / 30 test (24 ID + 6 OOD) tasks for one benchmark family."""
    dim_map = {'ellipsoid': 10, 'hartmann': 6, 'ackley': 12}
    dim = dim_map[family]
    fam_off = {'ellipsoid': 100, 'hartmann': 200, 'ackley': 300}[family]
    rng = np.random.default_rng(seed + fam_off)

    # Stratified target feasibility rates correlated with physical task severity (tau2 + tau3 + 0.35*||tau||)
    # so tau meaningfully informs BOTH active-constraint identity AND global feasibility tightness!
    def draw_regimes(taus_arr, ood: bool = False):
        taus_np = np.asarray(taus_arr, dtype=np.float64)
        n = len(taus_np)
        sev = 0.55 * taus_np[:, 2] + 0.55 * taus_np[:, 3] + 0.25 * np.linalg.norm(taus_np, axis=1) + rng.normal(0.0, 0.15, size=n)
        order = np.argsort(sev)  # ascending: mildest (loose) -> harshest (tight)
        out = [None] * n
        n_loose = n // 3
        n_med = n // 3
        for rank_i, idx in enumerate(order):
            if ood:
                if rank_i < n_loose:
                    out[int(idx)] = ('loose', float(rng.uniform(0.45, 0.62)))
                elif rank_i < n_loose + n_med:
                    out[int(idx)] = ('medium', float(rng.uniform(0.25, 0.42)))
                else:
                    out[int(idx)] = ('tight', float(rng.uniform(0.08, 0.22)))
            else:
                if rank_i < n_loose:
                    out[int(idx)] = ('loose', float(rng.uniform(0.45, 0.65)))
                elif rank_i < n_loose + n_med:
                    out[int(idx)] = ('medium', float(rng.uniform(0.25, 0.45)))
                else:
                    out[int(idx)] = ('tight', float(rng.uniform(0.08, 0.25)))
        return out

    def sample_id_taus(n: int, s: int):
        u = safe_sobol_random(4, n, s)
        return 2.0 * u - 1.0

    def sample_ood_taus(n: int, s: int):
        r = np.random.default_rng(s)
        taus = []
        tags = []
        for i in range(n):
            t = r.uniform(-0.85, 0.85, size=4)
            coord = i % 4
            sgn = 1.0 if (i % 2 == 0) else -1.0
            t[coord] = sgn * float(r.uniform(1.18, 1.45))
            if i >= 4:
                c2 = (coord + 1) % 4
                t[c2] = -sgn * float(r.uniform(1.15, 1.38))
                tags.append(f'ood_2d_c{coord}_c{c2}')
            else:
                tags.append(f'ood_1d_c{coord}')
            taus.append(t)
        return taus, tags

    splits = {'train': [], 'val': [], 'test_id': [], 'test_ood': []}

    for sp_name, n_cnt, s_off in [('train', 48, 11), ('val', 12, 22), ('test_id', 24, 33)]:
        taus = sample_id_taus(n_cnt, seed + fam_off + s_off)
        regs = draw_regimes(taus, ood=False)
        for i, (t4, (reg, fr)) in enumerate(zip(taus, regs)):
            tid = f'{family}_{sp_name}_{i+1:02d}'
            splits[sp_name].append(
                MathTask(family, tid, sp_name, dim, t4, reg, fr, seed=seed + fam_off * 100 + s_off * 100 + i)
            )

    ood_taus, ood_tags = sample_ood_taus(6, seed + fam_off + 44)
    ood_regs = draw_regimes(ood_taus, ood=True)
    for i, (t4, tag, (reg, fr)) in enumerate(zip(ood_taus, ood_tags, ood_regs)):
        tid = f'{family}_test_ood_{i+1:02d}'
        splits['test_ood'].append(
            MathTask(family, tid, 'test_ood', dim, t4, reg, fr, seed=seed + fam_off * 100 + 4400 + i, extrapolation=tag)
        )

    # Compute cross-task Top-1 transfer infeasibility diagnostic on test30
    test30 = splits['test_id'] + splits['test_ood']
    x_infeas = 0
    x_total = 0
    for i, ti in enumerate(test30):
        for j, tj in enumerate(test30):
            if i == j:
                continue
            _, _, _, fj = tj.evaluate_one(ti.u_opt)
            x_total += 1
            if not fj:
                x_infeas += 1

    meta = dict(
        family=family,
        dim=dim,
        counts={k: len(v) for k, v in splits.items()},
        test30_cross_transfer_infeas_rate=float(x_infeas / max(x_total, 1)),
        feas_rate_summary={
            k: dict(
                min=round(min(t.probe_feas_rate for t in v), 4),
                mean=round(float(np.mean([t.probe_feas_rate for t in v])), 4),
                max=round(max(t.probe_feas_rate for t in v), 4),
            )
            for k, v in splits.items()
        },
    )
    return dict(splits=splits, meta=meta)
