# -*- coding: utf-8 -*-
"""MSCA-1 Equal-Budget Baselines (shared identically across Stage 2 practice env & Stage 3 online RCAIDE):
- Random / Sobol
- Two-Stage Constrained EI (analytic log-space EI*prod(PoF_k) / EVR*prod(PoF_k))
- TuRBO / SCBO (Constrained Trust-Region BO with Thompson Sampling)
- PSO (Feasibility-First Constricted Particle Swarm Optimization)
- Repaired TC-FSAF (Chaser + CEI Demo Prior + Rank-Normal Fuel + 4-Class Constraints; Stage 2 Ablation 1)
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

import copy
import math
import numpy as np
from scipy.spatial.distance import cdist
from scipy.stats.qmc import Sobol
import torch
from torch import nn
from torch.nn import functional as F

from gp_utils import FastGP, compute_analytical_atoms, rank_normal_transform
from hier_gp_env import CandidateMenu
from msca_model import MSCAModule, adapt_with_rollback


def make_initial_lhs(n_init: int, dim: int, seed: int) -> np.ndarray:
    """Deterministic stratified LHS initial prefix in [0, 1]^dim shared identically by all arms."""
    rng = np.random.default_rng(seed)
    u = np.empty((n_init, dim), dtype=np.float64)
    for j in range(dim):
        perm = rng.permutation(n_init)
        u[:, j] = (perm + rng.uniform(0.05, 0.95, size=n_init)) / float(n_init)
    return u


class RandomPolicy:
    def __init__(self, seed: int = 0):
        self.rng = np.random.default_rng(seed + 777)

    def select(self, U_obs, Y_obs, G4_obs, V_obs, menu, tau_norm, step, budget):
        idx = int(self.rng.integers(0, len(menu)))
        return menu[idx], dict(selected_idx=idx)


class ConstrainedEIPolicy:
    """Two-Stage analytical Constrained EI on the shared 256-point continuous CandidateMenu."""

    def __init__(self, fit_hypers: bool = True):
        self.fit_hypers = bool(fit_hypers)

    def select(self, U_obs, Y_obs, G4_obs, V_obs, menu, tau_norm, step, budget):
        atoms = compute_analytical_atoms(
            U_obs, Y_obs, G4_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers
        )
        idx = int(np.argmax(atoms['cei_raw_score']))
        return menu[idx], dict(selected_idx=idx, i_feas=atoms['i_feas'])


class MSCAPolicy:
    """MSCA acquisition policy (Frozen / Adapted / ANIL / Pretrain-FT) with optional rollback."""

    def __init__(
        self,
        model: MSCAModule,
        adapt_steps: int = 3,
        inner_lr: float = 0.05,
        anil: bool = False,
        use_rollback: bool = True,
        min_obs_adapt: int = 6,
        fit_hypers: bool = True,
        seed: int = 0,
        log_weights: bool = False,
    ):
        self.model = model
        self.adapt_steps = int(adapt_steps)
        self.inner_lr = float(inner_lr)
        self.anil = bool(anil)
        self.use_rollback = bool(use_rollback)
        self.min_obs_adapt = int(min_obs_adapt)
        self.fit_hypers = bool(fit_hypers)
        self.seed = int(seed)
        self.log_weights = bool(log_weights)
        self.weight_trace = []

    def select(self, U_obs, Y_obs, G4_obs, V_obs, menu, tau_norm, step, budget):
        atoms = compute_analytical_atoms(
            U_obs, Y_obs, G4_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers
        )
        # Base (Frozen) score for flip-rate diagnostics
        with torch.no_grad():
            alpha_frozen, w_frozen, _ = self.model.score_from_atoms(atoms, tau_norm)
            idx_frozen = int(torch.argmax(alpha_frozen).item())

        adapt_info = dict(adapted=False, reason='frozen', val_before=None, val_after=None)
        active_params = None
        if self.adapt_steps > 0 and len(U_obs) >= self.min_obs_adapt:
            if self.use_rollback:
                active_params, adapt_info = adapt_with_rollback(
                    self.model, U_obs, Y_obs, G4_obs, V_obs, tau_norm,
                    budget=budget, steps=self.adapt_steps, inner_lr=self.inner_lr,
                    anil=self.anil, seed=self.seed, min_obs=self.min_obs_adapt,
                    fit_hypers=False,
                )
            else:
                from msca_model import build_prefix_replay_splits, inner_adapt
                eps = build_prefix_replay_splits(
                    U_obs, Y_obs, G4_obs, V_obs, budget=budget,
                    seed=self.seed + 31 * len(U_obs), n_train_splits=5,
                    for_validation_split=False, fit_hypers=False,
                )
                base_p = {k: p.detach().clone().requires_grad_(True) for k, p in self.model.named_parameters()}
                active_params = inner_adapt(
                    self.model, base_p, eps, tau_norm,
                    steps=self.adapt_steps, inner_lr=self.inner_lr,
                    second_order=False, anil=self.anil,
                )
                active_params = {k: v.detach() for k, v in active_params.items()}
                adapt_info = dict(adapted=True, reason='no_rollback')

        with torch.no_grad():
            alpha_act, w_act, _ = self.model.score_from_atoms(atoms, tau_norm, params=active_params)
            idx = int(torch.argmax(alpha_act).item())

        flipped = bool(idx != idx_frozen)
        if self.log_weights:
            self.weight_trace.append(dict(
                step=int(step),
                n_obs=int(len(U_obs)),
                i_feas=float(atoms['i_feas']),
                a_viol=[float(x) for x in atoms['s_glob'][4:8]],
                w_frozen=[float(x) for x in w_frozen.detach().cpu().numpy()],
                w_active=[float(x) for x in w_act.detach().cpu().numpy()],
                adapted=bool(adapt_info['adapted']),
                flipped=flipped,
            ))
        return menu[idx], dict(
            selected_idx=idx,
            frozen_idx=idx_frozen,
            flipped=flipped,
            adapt_info=adapt_info,
            weights_active=[float(x) for x in w_act.detach().cpu().numpy()],
        )


class TuRBOPolicy:
    """Scalable Constrained BO (SCBO / TuRBO-1) with Trust-Region Thompson Sampling."""

    def __init__(self, dim: int = 17, seed: int = 0, fit_hypers: bool = True):
        self.dim = int(dim)
        self.rng = np.random.default_rng(seed + 503)
        self.fit_hypers = bool(fit_hypers)
        self.length = 0.8
        self.length_min = 0.8 * (0.5 ** 5)
        self.length_max = 1.6
        self.succ_tol = 3
        self.fail_tol = 4
        self.succ_cnt = 0
        self.fail_cnt = 0
        self.last_best = None  # (0 if feas else 1, value)

    def _update_tr(self, Y_obs, V_obs):
        feas = np.isfinite(Y_obs)
        if np.any(feas):
            cur = (0, float(np.nanmin(Y_obs[feas])))
        else:
            cur = (1, float(np.min(V_obs)))
        if self.last_best is not None:
            improved = (
                (cur[0] < self.last_best[0])
                or (cur[0] == self.last_best[0] and cur[1] < self.last_best[1] - 1e-4 * max(abs(self.last_best[1]), 1.0))
            )
            if improved:
                self.succ_cnt += 1
                self.fail_cnt = 0
            else:
                self.fail_cnt += 1
                self.succ_cnt = 0
            if self.succ_cnt >= self.succ_tol:
                self.length = min(self.length * 2.0, self.length_max)
                self.succ_cnt = 0
            elif self.fail_cnt >= self.fail_tol:
                self.length = max(self.length * 0.5, self.length_min)
                self.fail_cnt = 0
                if self.length <= self.length_min + 1e-9:
                    self.length = 0.8
        self.last_best = cur

    def select(self, U_obs, Y_obs, G4_obs, V_obs, menu, tau_norm, step, budget):
        self._update_tr(Y_obs, V_obs)
        feas = np.isfinite(Y_obs)
        if np.any(feas):
            f_idx = np.where(feas)[0]
            center = U_obs[int(f_idx[np.argmin(Y_obs[f_idx])])]
        else:
            center = U_obs[int(np.argmin(V_obs))]

        # Build 256 TR candidates (Sobol inside trust region + coordinate perturbation mask)
        lb = np.clip(center - 0.5 * self.length, 0.0, 1.0)
        ub = np.clip(center + 0.5 * self.length, 0.0, 1.0)
        sob = Sobol(d=self.dim, scramble=True, seed=int(self.rng.integers(0, 2**31 - 1)))
        pert = lb + sob.random(256) * (ub - lb)
        prob_perturb = min(20.0 / self.dim, 1.0)
        mask = self.rng.random((256, self.dim)) < prob_perturb
        mask[np.arange(256), self.rng.integers(0, self.dim, size=256)] = True
        tr_cands = np.where(mask, pert, center[None, :])
        # Deduplicate against U_obs
        d = np.min(cdist(tr_cands, U_obs), axis=1)
        valid = np.where(d > 1e-6)[0]
        if len(valid) >= 32:
            tr_cands = tr_cands[valid]

        # Independent Thompson sample from 4 constraint GPs + fuel GP (diagonal/posterior approximation)
        M = len(tr_cands)
        g_samp = np.zeros((M, 4), dtype=np.float64)
        for k in range(4):
            fin = np.isfinite(G4_obs[:, k])
            if np.any(fin):
                gpk = FastGP(fit_hypers=self.fit_hypers).fit(U_obs[fin], G4_obs[fin, k])
                mk, sk = gpk.predict(tr_cands)
                g_samp[:, k] = mk + sk * self.rng.standard_normal(M)
            else:
                g_samp[:, k] = self.rng.standard_normal(M)

        max_g = np.max(g_samp, axis=1)
        samp_feas = max_g <= 0.0
        if np.any(samp_feas) and np.any(feas):
            y_rn = rank_normal_transform(Y_obs[feas])
            gpf = FastGP(fit_hypers=self.fit_hypers).fit(U_obs[feas], y_rn)
            mf, sf = gpf.predict(tr_cands)
            f_samp = mf + sf * self.rng.standard_normal(M)
            f_idx = np.where(samp_feas)[0]
            best = int(f_idx[np.argmin(f_samp[f_idx])])
        elif np.any(samp_feas):
            f_idx = np.where(samp_feas)[0]
            # Pick most deeply feasible sample when fuel GP has no feasible points yet
            best = int(f_idx[np.argmin(max_g[f_idx])])
        else:
            best = int(np.argmin(max_g))

        return np.clip(tr_cands[best], 0.0, 1.0), dict(tr_length=float(self.length), n_samp_feas=int(samp_feas.sum()))


class PSORunner:
    """Feasibility-first Constricted PSO evaluated point-by-point starting from the exact same initial prefix."""

    def __init__(self, dim: int = 17, swarm_size: int = 6, seed: int = 0):
        self.dim = int(dim)
        self.swarm_size = int(swarm_size)
        self.rng = np.random.default_rng(seed + 907)
        self.w = 0.729
        self.c1 = 1.49445
        self.c2 = 1.49445

    @staticmethod
    def _better(y_a, v_a, y_b, v_b) -> bool:
        fa, fb = math.isfinite(y_a), math.isfinite(y_b)
        if fa and not fb:
            return True
        if fb and not fa:
            return False
        if fa and fb:
            return y_a < y_b
        return v_a < v_b

    def run_episode(self, eval_fn, init_U: np.ndarray, init_Y: np.ndarray, init_G4: np.ndarray, init_V: np.ndarray, budget: int):
        """Run PSO from the exact shared initial prefix up to `budget` total evaluations."""
        U_list = [u.copy() for u in init_U]
        Y_list = [float(y) for y in init_Y]
        G4_list = [g.copy() for g in init_G4]
        V_list = [float(v) for v in init_V]

        n0 = len(init_U)
        # Initialize swarm from init_U (padding with random particles if swarm_size > n0)
        pos = np.empty((self.swarm_size, self.dim), dtype=np.float64)
        pbest_pos = np.empty_like(pos)
        pbest_y = np.full(self.swarm_size, math.nan)
        pbest_v = np.full(self.swarm_size, math.inf)
        vel = self.rng.uniform(-0.15, 0.15, size=(self.swarm_size, self.dim))

        for i in range(min(n0, self.swarm_size)):
            pos[i] = init_U[i].copy()
            pbest_pos[i] = init_U[i].copy()
            pbest_y[i] = float(init_Y[i])
            pbest_v[i] = float(init_V[i])

        # Global best across all initial points
        g_idx = 0
        for i in range(1, n0):
            if self._better(init_Y[i], init_V[i], init_Y[g_idx], init_V[g_idx]):
                g_idx = i
        gbest_pos = init_U[g_idx].copy()
        gbest_y = float(init_Y[g_idx])
        gbest_v = float(init_V[g_idx])

        # If swarm_size > n0, evaluate remaining swarm slots first
        for i in range(n0, self.swarm_size):
            if len(U_list) >= budget:
                break
            u = self.rng.uniform(0.0, 1.0, size=self.dim)
            y, g4, v, _ = eval_fn(u)
            U_list.append(u); Y_list.append(y); G4_list.append(g4); V_list.append(v)
            pos[i] = u; pbest_pos[i] = u.copy(); pbest_y[i] = y; pbest_v[i] = v
            if self._better(y, v, gbest_y, gbest_v):
                gbest_pos = u.copy(); gbest_y = y; gbest_v = v

        # Main PSO loop
        ptr = 0
        while len(U_list) < budget:
            i = ptr % self.swarm_size
            ptr += 1
            r1 = self.rng.random(self.dim)
            r2 = self.rng.random(self.dim)
            vel[i] = (
                self.w * vel[i]
                + self.c1 * r1 * (pbest_pos[i] - pos[i])
                + self.c2 * r2 * (gbest_pos - pos[i])
            )
            vel[i] = np.clip(vel[i], -0.35, 0.35)
            cand = pos[i] + vel[i]
            # Reflecting boundary handling
            lo_mask = cand < 0.0
            hi_mask = cand > 1.0
            cand = np.clip(cand, 0.0, 1.0)
            vel[i][lo_mask | hi_mask] *= -0.5
            # Avoid exact duplicate with existing points
            if np.min(cdist(cand[None, :], np.asarray(U_list))) < 1e-6:
                cand = np.clip(cand + self.rng.normal(0.0, 0.02, size=self.dim), 0.0, 1.0)
            pos[i] = cand
            y, g4, v, _ = eval_fn(cand)
            U_list.append(cand); Y_list.append(y); G4_list.append(g4); V_list.append(v)
            if self._better(y, v, pbest_y[i], pbest_v[i]):
                pbest_pos[i] = cand.copy(); pbest_y[i] = y; pbest_v[i] = v
            if self._better(y, v, gbest_y, gbest_v):
                gbest_pos = cand.copy(); gbest_y = y; gbest_v = v

        return np.asarray(U_list), np.asarray(Y_list), np.asarray(G4_list), np.asarray(V_list)


class RepairedTCFSAF(nn.Module):
    """Repaired TC-FSAF baseline for Stage 2 Ablation 1:
    5-particle task-conditioned ensemble over rich analytical 10D features (rank-normal fuel GP
    + 4-class PoF + EVR + stage + progress), initialized via CEI demo behavioral cloning prior,
    and trained with Chaser + SVGD meta-updates.
    """

    def __init__(self, particles: int = 5, hidden: int = 48, latent: int = 8):
        super().__init__()
        self.particles = int(particles)
        self.hidden = int(hidden)
        self.latent = int(latent)
        self.in_dim = 10  # [log_ei_std, sig_f_std, log_evr_std, log_pof_std(4), i_feas, t/T, cei_std]
        self.enc = nn.Sequential(nn.Linear(4, 24), nn.SiLU(), nn.Linear(24, latent))
        # Per-particle 2-layer MLP flattened into [P, D] for SVGD
        d_in = self.in_dim + latent
        self.shapes = [(hidden, d_in), (hidden,), (1, hidden), (1,)]
        rows = []
        for _ in range(particles):
            parts = []
            for a, b in ((d_in, hidden), (hidden, 1)):
                lin = nn.Linear(a, b)
                parts.extend([lin.weight.detach().flatten(), lin.bias.detach().flatten()])
            rows.append(torch.cat(parts))
        self.theta = nn.Parameter(torch.stack(rows))

    @staticmethod
    def features_from_atoms(atoms: dict) -> np.ndarray:
        M = len(atoms['log_ei_std'])
        return np.column_stack([
            atoms['log_ei_std'],
            atoms['sig_f_std'],
            atoms['log_evr_std'],
            atoms['log_pof_std'],
            np.full(M, atoms['i_feas']),
            np.full(M, atoms['s_glob'][1]),
            atoms['cei_std_score'] / 4.0,
        ]).astype(np.float32)

    def forward_scores(self, feat: torch.Tensor, tau_norm: torch.Tensor, theta=None) -> torch.Tensor:
        """Returns [particles, M] scores."""
        w = self.theta if theta is None else theta
        z = self.enc(tau_norm.reshape(1, 4)).expand(feat.shape[0], -1)
        x = torch.cat([feat, z], dim=-1)  # [M, in_dim+latent]
        x = x.unsqueeze(0).expand(self.particles, -1, -1)  # [P, M, D]
        off = 0
        for idx, (r, c) in enumerate(((self.hidden, self.in_dim + self.latent), (1, self.hidden))):
            end_w = off + r * c
            W = w[:, off:end_w].reshape(self.particles, r, c)
            b = w[:, end_w:end_w + r].unsqueeze(1)
            x = torch.bmm(x, W.transpose(1, 2)) + b
            if idx == 0:
                x = F.silu(x)
            off = end_w + r
        return x.squeeze(-1)  # [P, M]

    def svgd_adapt(self, theta: torch.Tensor, episodes: list, tau_norm: np.ndarray, steps: int = 3, lr: float = 0.05):
        t_tau = torch.as_tensor(tau_norm, dtype=theta.dtype, device=theta.device)
        q = theta.detach()
        for _ in range(steps):
            q = q.detach().requires_grad_(True)
            losses = []
            for ep in episodes:
                feat = torch.as_tensor(self.features_from_atoms(ep['atoms']), dtype=theta.dtype, device=theta.device)
                sc = self.forward_scores(feat, t_tau, q)  # [P, M]
                u_t = torch.as_tensor(ep['u_star'], dtype=theta.dtype, device=theta.device)
                q_star = F.softmax(u_t / 0.5, dim=0).unsqueeze(0)
                log_p = F.log_softmax(sc, dim=-1)
                losses.append(-(q_star * log_p).sum(dim=-1))  # [P]
            loss_p = torch.stack(losses).mean(dim=0)  # [P]
            grad, = torch.autograd.grad(loss_p.sum(), q)
            # SVGD direction
            with torch.no_grad():
                p = len(q)
                dist = F.pdist(q)
                h = max(float(dist.mean().square().item()) / math.log(p), 1e-4)
                i_idx, j_idx = torch.triu_indices(p, p, 1)
                dmat = q.new_zeros((p, p))
                dmat[i_idx, j_idx] = dist
                kmat = torch.exp(-(dmat + dmat.T) / (h + 1.0))
                repulse = (q * kmat.sum(1, keepdim=True) - kmat @ q) / h
                upd = (kmat @ grad - repulse) / float(p)
                gnorm = upd.norm().clamp_min(1e-8)
                if gnorm > 5.0:
                    upd = upd * (5.0 / gnorm)
                q = q - lr * upd
        return q.detach()

    def select(self, U_obs, Y_obs, G4_obs, V_obs, menu, tau_norm, step, budget, adapt_steps: int = 3):
        atoms = compute_analytical_atoms(U_obs, Y_obs, G4_obs, V_obs, menu, budget=budget, fit_hypers=True)
        feat = torch.as_tensor(self.features_from_atoms(atoms), dtype=torch.float32)
        t_tau = torch.as_tensor(tau_norm, dtype=torch.float32)
        active_theta = self.theta.detach()
        if adapt_steps > 0 and len(U_obs) >= 6:
            from msca_model import build_prefix_replay_splits
            eps = build_prefix_replay_splits(
                U_obs, Y_obs, G4_obs, V_obs, budget=budget,
                seed=700 + 19 * len(U_obs), n_train_splits=4,
                for_validation_split=False, fit_hypers=False,
            )
            if eps:
                active_theta = self.svgd_adapt(self.theta, eps, tau_norm, steps=adapt_steps)
        with torch.no_grad():
            sc = self.forward_scores(feat, t_tau, active_theta).mean(dim=0)
            idx = int(torch.argmax(sc).item())
        return menu[idx], dict(selected_idx=idx)
