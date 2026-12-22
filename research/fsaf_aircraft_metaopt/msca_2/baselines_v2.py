# -*- coding: utf-8 -*-
"""MSCA-2 Stage 0: Equal-Budget Modern Baselines & MSCA-v1/v2 Policies
Shared 100% identically across Level 1 (Math Benchmarks), Level 2 (17D Hierarchical GP),
and Level 3 (Online Continuous 17D Real v0.3 RCAIDE):

  1. RandomSobolPolicy   : Uniform/Sobol selection on shared 256-pt CandidateMenu
  2. PSORunner           : Feasibility-first Constricted PSO from identical initial prefix
  3. SCBOPolicy          : Eriksson & Poloczek (AISTATS 2021) — Trust Region + Gaussian Copula
                           objective transform + Correlated Joint Thompson Sampling
  4. LogCEIPolicy        : Two-Stage analytical Log-Space Constrained EI (LogEI / LogEVR + sum log PoF_k)
  5. WarmStartCEIPolicy  : Feurer et al. (AAAI 2015) — Euclidean task-similarity Top-k source retrieval
                           billed strictly inside budget B, followed by Two-Stage LogCEI
  6. MSCAv1CompatModel & MSCAv1Policy : Reproduces MSCA-v1 (#31 Concat + full-param inner loop)
  7. MSCAv2Policy        : MSCA-v2 (Physics FiLM + CAVIA/iMAML/MAML++ + LOO rollback + weight trace)
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

from collections import OrderedDict
import math
import numpy as np
from scipy.spatial.distance import cdist
import torch
from torch import nn
from torch.nn import functional as F

from gp_atoms_v2 import (
    FastGP,
    compute_shared_scale_atoms,
    rank_normal_transform,
    safe_sobol_random,
)
from msca_v2 import (
    MSCAv2Module,
    adapt_phi_with_rollback,
    build_prefix_replay_splits,
    inner_adapt_phi,
)


class RandomSobolPolicy:
    """Deterministic Sobol/uniform menu baseline (bitwise identical on checkpoint resume)."""

    def __init__(self, seed: int = 0):
        self.seed = int(seed)

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        step_rng = np.random.default_rng(self.seed + 7919 * int(step) + 777)
        idx = int(step_rng.integers(0, len(menu)))
        return menu[idx], dict(selected_idx=idx)


class LogCEIPolicy:
    """Two-Stage analytical Log-Space Constrained EI on shared 256-point continuous CandidateMenu."""

    def __init__(self, fit_hypers: bool = True):
        self.fit_hypers = bool(fit_hypers)

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        atoms = compute_shared_scale_atoms(
            U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers,
        )
        idx = int(np.argmax(atoms['cei_raw_score']))
        return menu[idx], dict(selected_idx=idx, i_feas=float(atoms['i_feas']))


class WarmStartCEIPolicy:
    """Feurer et al. (AAAI 2015) meta-warm-start + Two-Stage LogCEI.

    Given a read-only `source_bank` of `(tau_feat, best_feasible_u)` strictly from training/source tasks:
    retrieves the Top-k nearest source tasks by Euclidean distance in task-feature space, evaluates
    their historical best designs first (billed strictly inside total budget B, skipping any duplicate
    already in U_obs), and then runs Two-Stage LogCEI for all remaining steps.
    100% deterministic & stateless across checkpoint resume.
    """

    def __init__(self, source_bank: list, top_k: int = 3, fit_hypers: bool = True):
        self.source_bank = list(source_bank)
        self.top_k = int(top_k)
        self.fit_hypers = bool(fit_hypers)

    def retrieve_warm_designs(self, tau_feat: np.ndarray) -> list:
        if not self.source_bank or self.top_k <= 0:
            return []
        tf = np.asarray(tau_feat, dtype=np.float64).ravel()
        scored = []
        for idx, item in enumerate(self.source_bank):
            s_tau = np.asarray(item['tau_feat'], dtype=np.float64).ravel()
            d = float(np.linalg.norm(tf - s_tau))
            scored.append((d, idx, np.clip(np.asarray(item['best_u'], dtype=np.float64), 0.0, 1.0), item.get('task_id', '')))
        scored.sort(key=lambda z: (z[0], z[1]))
        chosen = []
        for d, _, u, tid in scored:
            if len(chosen) >= self.top_k:
                break
            if all(float(np.linalg.norm(u - prev[0])) > 1e-6 for prev in chosen):
                chosen.append((u, tid, d))
        return chosen

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        warm_list = self.retrieve_warm_designs(tau_feat)
        U_obs = np.asarray(U_obs, dtype=np.float64)
        for rank_i, (u_ws, src_tid, dist) in enumerate(warm_list):
            if len(U_obs) == 0 or float(np.min(cdist(u_ws.reshape(1, -1), U_obs))) > 1e-6:
                return u_ws.copy(), dict(
                    phase='warm_start', warm_rank=rank_i + 1,
                    source_task=src_tid, task_dist=round(dist, 4),
                )
        atoms = compute_shared_scale_atoms(
            U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers,
        )
        idx = int(np.argmax(atoms['cei_raw_score']))
        return menu[idx], dict(phase='log_cei', selected_idx=idx, i_feas=float(atoms['i_feas']))


class SCBOPolicy:
    """Scalable Constrained Bayesian Optimization (Eriksson & Poloczek, AISTATS 2021).

    Key authentic SCBO ingredients:
      - Adaptive single trust region centered at best feasible (or min-violation) incumbent
      - Gaussian Copula (rank-normal) transform on feasible objective values
      - Exact correlated joint posterior Thompson Sampling (Cholesky of posterior covariance)
        over 256 Sobol trust-region candidates with coordinate perturbation mask
      - Strict feasibility-first TS selection + deterministic per-step RNG for exact resume.
    """

    def __init__(self, dim: int = 17, seed: int = 0, fit_hypers: bool = True, n_tr_cands: int = 256):
        self.dim = int(dim)
        self.seed = int(seed)
        self.fit_hypers = bool(fit_hypers)
        self.n_tr_cands = int(n_tr_cands)
        self.length = 0.8
        self.length_min = 0.5 ** 7
        self.length_max = 1.6
        self.succ_tol = 3
        self.fail_tol = max(4, int(math.ceil(self.dim / 4.0)))
        self.succ_cnt = 0
        self.fail_cnt = 0
        self.last_best = None
        self.restarts = 0

    def _update_tr(self, Y_obs, V_obs):
        feas = np.isfinite(Y_obs)
        if np.any(feas):
            cur = (0, float(np.nanmin(Y_obs[feas])))
        else:
            v_fin = V_obs[np.isfinite(V_obs)]
            cur = (1, float(np.min(v_fin)) if len(v_fin) > 0 else 1e9)
        if self.last_best is not None:
            improved = (
                (cur[0] < self.last_best[0])
                or (
                    cur[0] == self.last_best[0]
                    and cur[1] < self.last_best[1] - 1e-4 * max(abs(self.last_best[1]), 1.0)
                )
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
                self.length = self.length * 0.5
                self.fail_cnt = 0
                if self.length < self.length_min:
                    self.length = 0.8
                    self.restarts += 1
        self.last_best = cur

    def fast_forward_from_history(self, Y_hist: np.ndarray, V_hist: np.ndarray, n_init: int):
        """Reconstruct exact trust-region state deterministically on checkpoint resume."""
        self.length = 0.8
        self.succ_cnt = 0
        self.fail_cnt = 0
        self.last_best = None
        self.restarts = 0
        for t in range(int(n_init), len(Y_hist)):
            self._update_tr(Y_hist[:t], V_hist[:t])

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        self._update_tr(Y_obs, V_obs)
        step_rng = np.random.default_rng(self.seed + 10007 * int(step) + 503)

        U_obs = np.asarray(U_obs, dtype=np.float64)
        feas = np.isfinite(Y_obs)
        if np.any(feas):
            f_idx = np.where(feas)[0]
            center = U_obs[int(f_idx[np.argmin(Y_obs[f_idx])])]
        else:
            v_safe = np.where(np.isfinite(V_obs), V_obs, 1e9)
            center = U_obs[int(np.argmin(v_safe))]

        # Build 256 Sobol candidates inside trust region with SCBO perturbation probability
        lb = np.clip(center - 0.5 * self.length, 0.0, 1.0)
        ub = np.clip(center + 0.5 * self.length, 0.0, 1.0)
        sob_pts = safe_sobol_random(self.dim, self.n_tr_cands, int(step_rng.integers(0, 2**30)))
        pert = lb + sob_pts * (ub - lb)
        prob_perturb = min(20.0 / float(self.dim), 1.0)
        mask = step_rng.random((self.n_tr_cands, self.dim)) < prob_perturb
        mask[np.arange(self.n_tr_cands), step_rng.integers(0, self.dim, size=self.n_tr_cands)] = True
        tr_cands = np.where(mask, pert, center[None, :])

        # Deduplicate against already evaluated observations
        d = np.min(cdist(tr_cands, U_obs), axis=1)
        valid = np.where(d > 1e-6)[0]
        if len(valid) >= 32:
            tr_cands = tr_cands[valid]

        M = len(tr_cands)
        K_c = G_obs.shape[1]
        g_samp = np.zeros((M, K_c), dtype=np.float64)
        for k in range(K_c):
            fin = np.isfinite(G_obs[:, k])
            if np.any(fin):
                gpk = FastGP(fit_hypers=self.fit_hypers).fit(U_obs[fin], G_obs[fin, k])
                g_samp[:, k] = gpk.sample_posterior_joint(tr_cands, step_rng)
            else:
                g_samp[:, k] = step_rng.standard_normal(M)

        max_g = np.max(g_samp, axis=1)
        samp_feas = max_g <= 0.0
        if np.any(samp_feas) and np.any(feas):
            # Gaussian Copula (rank-normal) transform + correlated joint TS
            y_copula = rank_normal_transform(Y_obs[feas])
            gpf = FastGP(fit_hypers=self.fit_hypers).fit(U_obs[feas], y_copula)
            f_samp = gpf.sample_posterior_joint(tr_cands, step_rng)
            f_idx = np.where(samp_feas)[0]
            best = int(f_idx[np.argmin(f_samp[f_idx])])
        elif np.any(samp_feas):
            f_idx = np.where(samp_feas)[0]
            best = int(f_idx[np.argmin(max_g[f_idx])])
        else:
            # SCBO infeasibility tie-breaker: minimize sum of positive sampled violations
            tot_v = np.sum(np.maximum(g_samp, 0.0), axis=1)
            best = int(np.argmin(tot_v))

        return np.clip(tr_cands[best], 0.0, 1.0), dict(
            tr_length=float(self.length),
            n_samp_feas=int(samp_feas.sum()),
            restarts=int(self.restarts),
        )


class PSORunner:
    """Feasibility-first Constricted PSO starting from identical initial prefix."""

    def __init__(self, dim: int = 17, swarm_size: int = 6, seed: int = 0):
        self.dim = int(dim)
        self.swarm_size = int(swarm_size)
        self.rng = np.random.default_rng(int(seed) + 907)

    @staticmethod
    def _better(y1, v1, f1, y2, v2, f2) -> bool:
        if f1 and not f2:
            return True
        if not f1 and f2:
            return False
        if f1 and f2:
            return float(y1) < float(y2)
        return float(v1) < float(v2)

    def run_episode(self, eval_fn, init_U, init_Y, init_G, init_V, budget: int):
        n_init = len(init_U)
        S = min(self.swarm_size, n_init)
        X = init_U[:S].copy()
        V = self.rng.uniform(-0.1, 0.1, size=(S, self.dim))
        pbest_X = X.copy()
        pbest_Y = init_Y[:S].copy()
        pbest_V = np.where(np.isfinite(init_V[:S]), init_V[:S], 1e9)
        pbest_F = np.isfinite(pbest_Y)

        g_idx = 0
        for i in range(1, S):
            if self._better(pbest_Y[i], pbest_V[i], pbest_F[i], pbest_Y[g_idx], pbest_V[g_idx], pbest_F[g_idx]):
                g_idx = i
        gbest_X = pbest_X[g_idx].copy()
        gbest_Y, gbest_V, gbest_F = float(pbest_Y[g_idx]), float(pbest_V[g_idx]), bool(pbest_F[g_idx])

        hist_U = list(init_U)
        hist_Y = list(init_Y)
        hist_G = list(init_G)
        hist_V = list(init_V)

        w, c1, c2 = 0.729, 1.494, 1.494
        evals = n_init
        p_i = 0
        while evals < budget:
            r1 = self.rng.random(self.dim)
            r2 = self.rng.random(self.dim)
            V[p_i] = np.clip(w * V[p_i] + c1 * r1 * (pbest_X[p_i] - X[p_i]) + c2 * r2 * (gbest_X - X[p_i]), -0.25, 0.25)
            X[p_i] = np.clip(X[p_i] + V[p_i], 0.0, 1.0)
            y, g, v, f = eval_fn(X[p_i])
            v_safe = float(v) if math.isfinite(v) else 1e9
            hist_U.append(X[p_i].copy())
            hist_Y.append(y)
            hist_G.append(g)
            hist_V.append(v)
            if self._better(y, v_safe, f, pbest_Y[p_i], pbest_V[p_i], pbest_F[p_i]):
                pbest_X[p_i] = X[p_i].copy()
                pbest_Y[p_i] = y
                pbest_V[p_i] = v_safe
                pbest_F[p_i] = f
                if self._better(y, v_safe, f, gbest_Y, gbest_V, gbest_F):
                    gbest_X = X[p_i].copy()
                    gbest_Y, gbest_V, gbest_F = float(y), v_safe, bool(f)
            evals += 1
            p_i = (p_i + 1) % S
        return np.array(hist_U), np.array(hist_Y), np.array(hist_G), np.array(hist_V)


class MSCAv1CompatModule(nn.Module):
    """Exact architectural reproduction of MSCA-v1 (#31: input Concat + [0.05,5.0] sigmoid + residual head
    + full-parameter inner loop) supporting any tau_dim (4 or 6) for clean v1 vs v2 head-to-head comparison."""

    W_MIN = 0.05
    W_MAX = 5.0
    W_SPAN = 4.95

    def __init__(self, tau_dim: int = 6, n_constraints: int = 4, lambda_res: float = 0.15):
        super().__init__()
        self.tau_dim = int(tau_dim)
        self.n_constraints = int(n_constraints)
        self.s_glob_dim = 4 + self.n_constraints
        self.n_out = 3 + self.n_constraints
        self.psi_dim = 5 + self.n_constraints
        self.lambda_res = float(lambda_res)

        self.task_fc1 = nn.Linear(self.tau_dim, 32)
        self.task_fc2 = nn.Linear(32, 16)
        self.task_fc3 = nn.Linear(16, 8)
        self.mod_fc1 = nn.Linear(8 + self.s_glob_dim, 48)
        self.mod_fc2 = nn.Linear(48, 48)
        self.mod_out = nn.Linear(48, self.n_out)
        self.res_fc1 = nn.Linear(self.psi_dim + 8, 32)
        self.res_fc2 = nn.Linear(32, 16)
        self.res_out = nn.Linear(16, 1)

        w0 = np.ones(self.n_out, dtype=np.float32)
        w0[1] = 0.1
        p = np.clip((w0 - self.W_MIN) / self.W_SPAN, 1e-5, 1.0 - 1e-5)
        self.register_buffer('w_init_bias', torch.tensor(np.log(p / (1.0 - p)), dtype=torch.float32))
        for m in (self.task_fc1, self.task_fc2, self.task_fc3, self.mod_fc1, self.mod_fc2, self.res_fc1, self.res_fc2):
            nn.init.kaiming_uniform_(m.weight, a=math.sqrt(5))
            nn.init.zeros_(m.bias)
        nn.init.zeros_(self.mod_out.weight)
        nn.init.zeros_(self.mod_out.bias)
        nn.init.zeros_(self.res_out.weight)
        nn.init.zeros_(self.res_out.bias)

    def named_param_dict(self):
        return OrderedDict((k, p) for k, p in self.named_parameters())

    def score_from_atoms(self, atoms: dict, tau_feat: np.ndarray, params: dict = None):
        if params is None:
            params = self.named_param_dict()
        dev = next(iter(params.values())).device
        dt = next(iter(params.values())).dtype
        t_tau = torch.as_tensor(tau_feat, dtype=dt, device=dev).reshape(self.tau_dim)
        t_sg = torch.as_tensor(atoms['s_glob'], dtype=dt, device=dev).reshape(self.s_glob_dim)
        t_psi = torch.as_tensor(atoms['psi'], dtype=dt, device=dev)
        z = F.silu(F.linear(t_tau, params['task_fc1.weight'], params['task_fc1.bias']))
        z = F.silu(F.linear(z, params['task_fc2.weight'], params['task_fc2.bias']))
        z = F.linear(z, params['task_fc3.weight'], params['task_fc3.bias'])
        h = F.silu(F.linear(torch.cat([z, t_sg], dim=-1), params['mod_fc1.weight'], params['mod_fc1.bias']))
        h = F.silu(F.linear(h, params['mod_fc2.weight'], params['mod_fc2.bias']))
        logits = F.linear(h, params['mod_out.weight'], params['mod_out.bias']) + self.w_init_bias
        weights = self.W_MIN + self.W_SPAN * torch.sigmoid(logits)
        r = torch.cat([t_psi, z.unsqueeze(0).expand(t_psi.shape[0], -1)], dim=-1)
        r = F.silu(F.linear(r, params['res_fc1.weight'], params['res_fc1.bias']))
        r = F.silu(F.linear(r, params['res_fc2.weight'], params['res_fc2.bias']))
        delta = torch.tanh(F.linear(r, params['res_out.weight'], params['res_out.bias'])).squeeze(-1)

        t_ei = torch.as_tensor(atoms['log_ei_std'], dtype=dt, device=dev)
        t_sf = torch.as_tensor(atoms['sig_f_std'], dtype=dt, device=dev)
        t_evr = torch.as_tensor(atoms['log_evr_std'], dtype=dt, device=dev)
        t_pof = torch.as_tensor(atoms['log_pof_std'], dtype=dt, device=dev)
        obj = (weights[0] * t_ei + weights[1] * t_sf) if float(atoms['i_feas']) > 0.5 else (weights[2] * t_evr)
        alpha = obj + torch.matmul(t_pof, weights[3:]) + self.lambda_res * delta
        return alpha, weights, delta


def v1_ranking_loss(model: MSCAv1CompatModule, params: dict, episodes: list, tau_feat: np.ndarray):
    losses = []
    for ep in episodes:
        alpha, _, _ = model.score_from_atoms(ep['atoms'], tau_feat, params=params)
        u_t = torch.as_tensor(ep['u_star'], dtype=alpha.dtype, device=alpha.device)
        q = F.softmax(u_t / 0.5, dim=0)
        lp = F.log_softmax(alpha, dim=0)
        losses.append(-(q * lp).sum())
    return torch.stack(losses).mean()


def v1_inner_adapt(model: MSCAv1CompatModule, params: dict, episodes: list, tau_feat: np.ndarray, steps: int = 3, inner_lr: float = 0.06):
    fast = OrderedDict((k, v) for k, v in params.items())
    keys = list(fast.keys())
    for _ in range(int(steps)):
        loss = v1_ranking_loss(model, fast, episodes, tau_feat)
        grads = torch.autograd.grad(loss, [fast[k] for k in keys], create_graph=False, allow_unused=True)
        vg = [g for g in grads if g is not None]
        norm = torch.sqrt(sum(g.detach().square().sum() for g in vg) + 1e-12) if vg else 1.0
        sc = min(1.0, 5.0 / float(norm))
        nf = OrderedDict(fast)
        for k, g in zip(keys, grads):
            if g is not None:
                nf[k] = fast[k] - inner_lr * sc * g.detach()
        fast = nf
    return fast


class MSCAv1Policy:
    """MSCA-v1 deployment policy (full-parameter FOMAML inner loop + LOO rollback)."""

    def __init__(self, model: MSCAv1CompatModule, adapt_steps: int = 3, inner_lr: float = 0.06, fit_hypers: bool = True, seed: int = 0):
        self.model = model
        self.adapt_steps = int(adapt_steps)
        self.inner_lr = float(inner_lr)
        self.fit_hypers = bool(fit_hypers)
        self.seed = int(seed)

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        atoms = compute_shared_scale_atoms(U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers)
        base = OrderedDict((k, p.detach().clone().requires_grad_(True)) for k, p in self.model.named_parameters())
        with torch.no_grad():
            a0, w0, _ = self.model.score_from_atoms(atoms, tau_feat, params=base)
            idx0 = int(torch.argmax(a0).item())
        active = base
        adapted = False
        if self.adapt_steps > 0 and len(U_obs) >= 6:
            tr, va = build_prefix_replay_splits(U_obs, Y_obs, G_obs, V_obs, budget=budget, seed=self.seed + 31 * len(U_obs), n_train_splits=5, for_validation_split=True, fit_hypers=False)
            if tr and va:
                with torch.no_grad():
                    vb = float(v1_ranking_loss(self.model, base, va, tau_feat).item())
                cand = v1_inner_adapt(self.model, base, tr, tau_feat, steps=self.adapt_steps, inner_lr=self.inner_lr)
                with torch.no_grad():
                    va_after = float(v1_ranking_loss(self.model, cand, va, tau_feat).item())
                if math.isfinite(va_after) and va_after < vb - 1e-4:
                    active = OrderedDict((k, v.detach()) for k, v in cand.items())
                    adapted = True
        with torch.no_grad():
            a_act, w_act, _ = self.model.score_from_atoms(atoms, tau_feat, params=active)
            idx = int(torch.argmax(a_act).item())
        return menu[idx], dict(selected_idx=idx, frozen_idx=idx0, flipped=bool(idx != idx0), adapted=adapted, weights_active=[float(x) for x in w_act.cpu().numpy()])


class MSCAv2Policy:
    """MSCA-v2 deployment policy (Physics FiLM + CAVIA/iMAML/MAML++ low-dim inner loop + LOO rollback)."""

    def __init__(
        self,
        model: MSCAv2Module,
        k_steps: int = 4,
        use_rollback: bool = True,
        min_obs_adapt: int = 6,
        fit_hypers: bool = True,
        seed: int = 0,
        log_weights: bool = False,
        shuffled_tau_override: np.ndarray = None,
    ):
        self.model = model
        self.k_steps = int(k_steps)
        self.use_rollback = bool(use_rollback)
        self.min_obs_adapt = int(min_obs_adapt)
        self.fit_hypers = bool(fit_hypers)
        self.seed = int(seed)
        self.log_weights = bool(log_weights)
        self.shuffled_tau_override = shuffled_tau_override
        self.weight_trace = []

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        tau_eff = self.shuffled_tau_override if self.shuffled_tau_override is not None else tau_feat
        atoms = compute_shared_scale_atoms(
            U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers,
        )
        self.model.eval()
        zero_phi = self.model.zero_phi().detach()
        with torch.no_grad():
            alpha_frozen, w_frozen, _ = self.model.score_from_atoms(atoms, tau_eff, phi=zero_phi, apply_tau_reg=False)
            idx_frozen = int(torch.argmax(alpha_frozen).item())

        if self.k_steps > 0 and len(U_obs) >= self.min_obs_adapt:
            if self.use_rollback:
                phi_act, adapt_info = adapt_phi_with_rollback(
                    self.model, U_obs, Y_obs, G_obs, V_obs, tau_eff,
                    budget=budget, k_steps=self.k_steps, seed=self.seed,
                    min_obs=self.min_obs_adapt, fit_hypers=False,
                )
            else:
                eps = build_prefix_replay_splits(
                    U_obs, Y_obs, G_obs, V_obs, budget=budget,
                    seed=self.seed + 31 * len(U_obs), n_train_splits=6,
                    for_validation_split=False, fit_hypers=False,
                )
                phi_c, _ = inner_adapt_phi(
                    self.model, eps, tau_eff, k_steps=self.k_steps,
                    second_order=False, apply_tau_reg=False,
                )
                phi_act = phi_c.detach()
                adapt_info = dict(adapted=True, reason='no_rollback', phi_norm=float(torch.linalg.norm(phi_act).item()))
        else:
            phi_act = zero_phi
            adapt_info = dict(adapted=False, reason='frozen_or_cold_start', phi_norm=0.0)

        with torch.no_grad():
            alpha_act, w_act, _ = self.model.score_from_atoms(atoms, tau_eff, phi=phi_act, apply_tau_reg=False)
            idx = int(torch.argmax(alpha_act).item())

        flipped = bool(idx != idx_frozen)
        trace_row = dict(
            step=int(step),
            n_obs=int(len(U_obs)),
            i_feas=float(atoms['i_feas']),
            a_viol=[float(x) for x in atoms['s_glob'][4:]],
            w_frozen=[float(x) for x in w_frozen.detach().cpu().numpy()],
            w_active=[float(x) for x in w_act.detach().cpu().numpy()],
            adapted=bool(adapt_info['adapted']),
            flipped=flipped,
            phi_norm=float(adapt_info.get('phi_norm', 0.0)),
        )
        if self.log_weights:
            self.weight_trace.append(trace_row)
        return menu[idx], dict(
            selected_idx=idx,
            frozen_idx=idx_frozen,
            flipped=flipped,
            adapt_info=adapt_info,
            weights_active=trace_row['w_active'],
            weights_frozen=trace_row['w_frozen'],
            phi_norm=trace_row['phi_norm'],
        )
