# -*- coding: utf-8 -*-
"""MSCA-2 Stage 0: MSCA-v2 Core Architecture
(Physics-Augmented MMAML Bounded Residual FiLM + Log-Symmetric Weights w/ Low-Dim Skip Bypass
 + CAVIA/iMAML/MAML++ Proximal 8D Inner Loop + Exact 2nd-Order Outer Loop w/ MSL
 + Cold-Start Protection & Leave-One-Out Validation Rollback).
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

import hashlib
import math
from pathlib import Path
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from gp_atoms_v2 import compute_shared_scale_atoms

C_MAX_DEFAULT = math.log(4.0)  # Log-symmetric weight range [0.25, 4.0]


def _inv_softplus(val: float) -> float:
    v = max(float(val), 1e-4)
    return math.log(math.expm1(v))


class MSCAv2Module(nn.Module):
    """MSCA-v2: Physics FiLM + Log-Symmetric Modulation + CAVIA/iMAML/MAML++ low-dim inner loop.

    All shared weights `theta` are frozen during inner-loop adaptation; ONLY the low-dimensional
    task latent vector `phi in R^p` (p=8, starting from 0) is adapted with proximal trust-region
    regularization (lambda/2)||phi||^2 and learnable per-step MAML++ step sizes alpha_k.
    """

    def __init__(
        self,
        tau_dim: int = 6,
        n_constraints: int = 4,
        phi_dim: int = 8,
        z_dim: int = 16,
        hidden_dim: int = 48,
        max_k: int = 5,
        init_alpha: float = 0.35,
        prox_lambda: float = 0.05,
        c_max: float = C_MAX_DEFAULT,
        use_film: bool = True,
        task_mode: str = 'normal',
        constraint_mode: str = 'four_class',
        tau_dropout: float = 0.20,
        tau_noise_std: float = 0.05,
    ):
        super().__init__()
        if task_mode not in ('normal', 'constant', 'shuffled'):
            raise ValueError(f'Unknown task_mode: {task_mode}')
        if constraint_mode not in ('four_class', 'scalar_feas'):
            raise ValueError(f'Unknown constraint_mode: {constraint_mode}')

        self.tau_dim = int(tau_dim)
        self.n_constraints = int(n_constraints)
        self.s_glob_dim = 4 + self.n_constraints
        self.phi_dim = int(phi_dim)
        self.z_dim = int(z_dim)
        self.hidden_dim = int(hidden_dim)
        self.max_k = int(max_k)
        self.prox_lambda = float(prox_lambda)
        self.c_max = float(c_max)
        self.use_film = bool(use_film)
        self.task_mode = task_mode
        self.constraint_mode = constraint_mode
        self.tau_dropout = float(tau_dropout)
        self.tau_noise_std = float(tau_noise_std)
        self.n_out = 3 + self.n_constraints  # [delta_EI, delta_exp, delta_EVR, delta_gamma_1..K_c]

        # Physics task encoder: tilde_tau -> z_tau in R^16
        self.task_enc = nn.Sequential(
            nn.Linear(self.tau_dim, 32),
            nn.SiLU(),
            nn.Linear(32, self.z_dim),
            nn.SiLU(),
        )

        # Backbone layers (LayerNorm without affine stabilizes pre-FiLM scale so FiLM & W_head wake up immediately)
        in_dim = (self.s_glob_dim + self.phi_dim) if self.use_film else (self.s_glob_dim + self.phi_dim + self.z_dim)
        self.fc1 = nn.Linear(in_dim, self.hidden_dim)
        self.ln1 = nn.LayerNorm(self.hidden_dim, elementwise_affine=False)
        self.fc2 = nn.Linear(self.hidden_dim, self.hidden_dim)
        self.ln2 = nn.LayerNorm(self.hidden_dim, elementwise_affine=False)

        # MMAML bounded residual FiLM generators (last layer strictly zero-initialized)
        if self.use_film:
            self.film1_gamma = nn.Linear(self.z_dim, self.hidden_dim)
            self.film1_beta = nn.Linear(self.z_dim, self.hidden_dim)
            self.film2_gamma = nn.Linear(self.z_dim, self.hidden_dim)
            self.film2_beta = nn.Linear(self.z_dim, self.hidden_dim)

        # Zero-init readout head + small-scale orthogonal low-dim skip bypass U_skip
        self.w_head = nn.Linear(self.hidden_dim, self.n_out)
        self.u_skip = nn.Linear(self.phi_dim, self.n_out, bias=False)

        # Learnable MAML++ per-step inner learning rates: alpha_k = softplus(raw_alphas[k])
        self.raw_alphas = nn.Parameter(
            torch.full((self.max_k,), _inv_softplus(init_alpha), dtype=torch.float32)
        )

        self._init_weights()

    def _init_weights(self):
        for m in self.task_enc:
            if isinstance(m, nn.Linear):
                nn.init.kaiming_uniform_(m.weight, a=math.sqrt(5))
                nn.init.zeros_(m.bias)
        for m in (self.fc1, self.fc2):
            nn.init.kaiming_uniform_(m.weight, a=math.sqrt(5))
            nn.init.zeros_(m.bias)
        if self.use_film:
            for fm in (self.film1_gamma, self.film1_beta, self.film2_gamma, self.film2_beta):
                nn.init.zeros_(fm.weight)
                nn.init.zeros_(fm.bias)
        # Strict zero-init on W_head so theta_0 & phi=0 => delta == 0 identically (even for extreme OOD tau!)
        nn.init.zeros_(self.w_head.weight)
        nn.init.zeros_(self.w_head.bias)
        # Well-conditioned small-scale orthogonal U_skip so d(delta)/d(phi) != 0 at step 0 while U_skip @ 0 == 0
        nn.init.orthogonal_(self.u_skip.weight, gain=0.50)

    def n_params(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def get_alphas(self, k_steps: int) -> torch.Tensor:
        return F.softplus(self.raw_alphas[:int(k_steps)])

    def zero_phi(self, device=None, dtype=None) -> torch.Tensor:
        p0 = self.w_head.weight
        return torch.zeros(
            self.phi_dim,
            device=device or p0.device,
            dtype=dtype or p0.dtype,
        )

    def _prepare_tau(self, tau_feat: torch.Tensor, apply_reg: bool = False) -> torch.Tensor:
        if self.task_mode == 'constant':
            return torch.zeros_like(tau_feat)
        t = tau_feat
        if apply_reg and self.training:
            if self.tau_dropout > 0.0:
                keep = (torch.rand_like(t) >= self.tau_dropout).to(t.dtype)
                t = t * keep / max(1.0 - self.tau_dropout, 0.2)
            if self.tau_noise_std > 0.0:
                t = t + torch.randn_like(t) * self.tau_noise_std
        return t

    def compute_weights(
        self,
        tau_feat: torch.Tensor,
        s_glob: torch.Tensor,
        phi: torch.Tensor = None,
        apply_tau_reg: bool = False,
    ):
        """Map (tilde_tau, s_glob, phi) -> (weights [3+K_c], delta [3+K_c])."""
        if phi is None:
            phi = self.zero_phi(device=s_glob.device, dtype=s_glob.dtype)
        t_in = self._prepare_tau(tau_feat, apply_reg=apply_tau_reg)
        z_tau = self.task_enc(t_in)  # [z_dim]

        if self.use_film:
            h0 = torch.cat([s_glob, phi], dim=-1)
            u1 = self.ln1(self.fc1(h0))
            g1 = 1.0 + torch.tanh(self.film1_gamma(z_tau))
            b1 = self.film1_beta(z_tau)
            h1 = F.silu(g1 * u1 + b1)

            u2 = self.ln2(self.fc2(h1))
            g2 = 1.0 + torch.tanh(self.film2_gamma(z_tau))
            b2 = self.film2_beta(z_tau)
            h2 = F.silu(g2 * u2 + b2)
        else:
            h0 = torch.cat([s_glob, phi, z_tau], dim=-1)
            h1 = F.silu(self.ln1(self.fc1(h0)))
            h2 = F.silu(self.ln2(self.fc2(h1)))

        delta = self.w_head(h2) + self.u_skip(phi)  # [3 + K_c]

        # Log-symmetric bounded weights in [exp(-c_max), exp(c_max)] = [0.25, 4.0]
        w_ei = torch.exp(self.c_max * torch.tanh(delta[0]))
        w_exp = 1.5 * torch.sigmoid(delta[1] - 4.0)
        w_evr = torch.exp(self.c_max * torch.tanh(delta[2]))
        gammas = torch.exp(self.c_max * torch.tanh(delta[3:]))
        weights = torch.cat([w_ei.unsqueeze(0), w_exp.unsqueeze(0), w_evr.unsqueeze(0), gammas], dim=0)
        return weights, delta

    def score_from_atoms(
        self,
        atoms: dict,
        tau_feat: np.ndarray,
        phi: torch.Tensor = None,
        apply_tau_reg: bool = False,
    ):
        """Differentiably compute strictly monotonic interpretable acquisition alpha(x | D_t, tau, phi)."""
        device = self.w_head.weight.device
        dtype = self.w_head.weight.dtype

        t_tau = torch.as_tensor(tau_feat, dtype=dtype, device=device).reshape(self.tau_dim)
        s_glob_np = atoms['s_glob'].copy()
        log_pof_std_np = atoms['log_pof_std'].copy()

        # Component ablation: scalar_feas collapses K_c constraint groups into one joint scalar log-PoF
        if self.constraint_mode == 'scalar_feas':
            joint = np.sum(atoms['log_pof'], axis=1)
            joint_std = (joint - float(np.mean(joint))) / max(float(atoms['s_shared']), 1e-6)
            log_pof_std_np = np.repeat((joint_std / float(self.n_constraints))[:, None], self.n_constraints, axis=1)
            infeas_rate = 1.0 - s_glob_np[2]
            s_glob_np[4:] = infeas_rate

        t_sglob = torch.as_tensor(s_glob_np, dtype=dtype, device=device).reshape(self.s_glob_dim)
        t_log_ei = torch.as_tensor(atoms['log_ei_std'], dtype=dtype, device=device)
        t_sig_f = torch.as_tensor(atoms['sig_f_std'], dtype=dtype, device=device)
        t_log_evr = torch.as_tensor(atoms['log_evr_std'], dtype=dtype, device=device)
        t_log_pof = torch.as_tensor(log_pof_std_np, dtype=dtype, device=device)

        weights, delta = self.compute_weights(t_tau, t_sglob, phi=phi, apply_tau_reg=apply_tau_reg)
        w_ei, w_exp, w_evr = weights[0], weights[1], weights[2]
        gammas = weights[3:]

        i_feas = float(atoms['i_feas'])
        if i_feas > 0.5:
            obj_term = w_ei * t_log_ei + w_exp * t_sig_f
        else:
            obj_term = w_evr * t_log_evr

        cons_term = torch.matmul(t_log_pof, gammas)
        alpha = obj_term + cons_term
        return alpha, weights, delta


def compute_heldout_utility(
    Y_ctx: np.ndarray,
    V_ctx: np.ndarray,
    Y_held: np.ndarray,
    V_held: np.ndarray,
) -> np.ndarray:
    """State-adaptive true utility u*(x) for held-out paid observations C_held given context D_ctx."""
    feas_ctx = np.isfinite(Y_ctx)
    feas_held = np.isfinite(Y_held)
    m = len(Y_held)
    u = np.zeros(m, dtype=np.float64)

    if np.any(feas_ctx):
        y_best = float(np.nanmin(Y_ctx[feas_ctx]))
        if int(np.sum(feas_ctx)) >= 4:
            iqr = float(np.subtract(*np.percentile(Y_ctx[feas_ctx], [75, 25])))
        else:
            iqr = float(np.ptp(Y_ctx[feas_ctx])) if int(np.sum(feas_ctx)) >= 2 else 0.0
        scale = max(0.35 * iqr, 0.03 * max(abs(y_best), 1.0), 1e-3)
        for i in range(m):
            if feas_held[i]:
                u[i] = float(np.clip((y_best - Y_held[i]) / scale, -1.2, 3.5))
            else:
                v_i = float(V_held[i]) if math.isfinite(V_held[i]) else 1.0
                u[i] = -1.2 - float(np.clip(v_i / 0.25, 0.0, 1.3))
    else:
        v_fin = V_ctx[np.isfinite(V_ctx)]
        v_min = float(np.min(v_fin)) if len(v_fin) > 0 else 1.0
        v_scale = max(v_min, 0.05)
        if np.any(feas_held):
            fh_vals = Y_held[feas_held]
            fh_min = float(np.min(fh_vals))
            fh_span = max(float(np.ptp(fh_vals)), 0.05 * max(abs(fh_min), 1.0), 1e-3)
        else:
            fh_min, fh_span = 0.0, 1.0
        for i in range(m):
            if feas_held[i]:
                bonus = 1.0 - float(np.clip((Y_held[i] - fh_min) / fh_span, 0.0, 1.0))
                u[i] = 1.8 + bonus
            else:
                v_i = float(V_held[i]) if math.isfinite(V_held[i]) else (v_min + 1.0)
                u[i] = float(np.clip((v_min - v_i) / v_scale, -2.0, 1.2))
    return u


def build_prefix_replay_splits(
    U_obs: np.ndarray,
    Y_obs: np.ndarray,
    G_obs: np.ndarray,
    V_obs: np.ndarray,
    budget: int,
    seed: int = 0,
    n_train_splits: int = 6,
    for_validation_split: bool = False,
    fit_hypers: bool = False,
):
    """Build zero-leakage prefix replay ranking episodes strictly inside paid prefix D_m."""
    m = len(U_obs)
    if m < 4:
        return ([], []) if for_validation_split else []
    rng = np.random.default_rng(int(seed))

    def make_ep(ctx_idx, held_idx):
        atoms = compute_shared_scale_atoms(
            U_obs[ctx_idx], Y_obs[ctx_idx], G_obs[ctx_idx], V_obs[ctx_idx],
            U_obs[held_idx], budget=budget, fit_hypers=fit_hypers,
        )
        u_star = compute_heldout_utility(Y_obs[ctx_idx], V_obs[ctx_idx], Y_obs[held_idx], V_obs[held_idx])
        return dict(atoms=atoms, u_star=u_star, feas_q=np.isfinite(Y_obs[held_idx]))

    if for_validation_split:
        # Strict disjoint holdout / chronological LOO validation inside paid prefix D_m (m >= 6)
        n_val = min(4, max(2, m // 3))
        inner_idx = np.arange(0, m - n_val)
        val_idx = np.arange(m - n_val, m)
        val_eps = [make_ep(inner_idx, val_idx)]
        if m >= 9:
            half = max(3, m - n_val - 2)
            val_eps.append(make_ep(np.arange(0, half), val_idx))

        train_eps = []
        n_in = len(inner_idx)
        if n_in >= 4:
            c0 = max(2, n_in // 2)
            train_eps.append(make_ep(inner_idx[:c0], inner_idx[c0:]))
        for _ in range(max(1, n_train_splits - len(train_eps))):
            if n_in < 4:
                break
            perm = rng.permutation(inner_idx)
            c = int(rng.integers(max(2, n_in // 2), max(3, n_in - 1)))
            if n_in - c < 2:
                c = n_in - 2
            train_eps.append(make_ep(perm[:c], perm[c:]))
        return train_eps, val_eps

    # General support/query splits strictly inside D_m
    eps = []
    cut_points = sorted({max(2, m // 2), max(3, int(round(0.7 * m)))})
    for c in cut_points:
        if 2 <= c <= m - 2:
            eps.append(make_ep(np.arange(0, c), np.arange(c, m)))
    while len(eps) < n_train_splits:
        perm = rng.permutation(m)
        c = int(rng.integers(max(2, m // 2), max(3, m - 1)))
        if m - c < 2:
            c = m - 2
        eps.append(make_ep(perm[:c], perm[c:]))
    return eps


def listwise_ranking_loss(
    model: MSCAv2Module,
    episodes: list,
    tau_feat: np.ndarray,
    phi: torch.Tensor = None,
    tau_u: float = 0.45,
    tau_pi: float = 1.0,
    apply_tau_reg: bool = False,
    delta_reg: float = 0.0,
    exp_reg: float = 0.0,
) -> torch.Tensor:
    """Listwise softmax cross-entropy ranking loss over prefix replay episodes.

    Uses direct log-softmax over the single-scale standardized acquisition alpha(x)
    (preventing w_EI collapse while preserving exact argmax alignment with LogCEI at delta=0),
    with optional quadratic logit centering (delta_reg) and exploration regularization (exp_reg).
    """
    losses = []
    for ep in episodes:
        alpha, _, delta = model.score_from_atoms(ep['atoms'], tau_feat, phi=phi, apply_tau_reg=apply_tau_reg)
        u_t = torch.as_tensor(ep['u_star'], dtype=alpha.dtype, device=alpha.device)
        q_star = F.softmax(u_t / tau_u, dim=0)
        log_p = F.log_softmax(alpha / tau_pi, dim=0)
        loss_i = -(q_star * log_p).sum()
        if delta_reg > 0.0:
            loss_i = loss_i + float(delta_reg) * delta.square().mean()
        if exp_reg > 0.0:
            loss_i = loss_i + float(exp_reg) * delta[1].square()
        losses.append(loss_i)
    return torch.stack(losses).mean()


def inner_adapt_phi(
    model: MSCAv2Module,
    support_eps: list,
    tau_feat: np.ndarray,
    k_steps: int = 4,
    prox_lambda: float = None,
    second_order: bool = True,
    grad_clip: float = 5.0,
    tau_u: float = 0.45,
    tau_pi: float = 1.0,
    apply_tau_reg: bool = False,
):
    """CAVIA + iMAML + MAML++ low-dimensional proximal inner loop over phi in R^p (theta frozen!).

    Returns (phi_final, phi_trajectory [phi_1, ..., phi_K]).
    """
    lam = model.prox_lambda if prox_lambda is None else float(prox_lambda)
    phi = model.zero_phi().requires_grad_(True)
    if k_steps <= 0 or not support_eps:
        return phi, []

    alphas = model.get_alphas(k_steps)
    traj = []
    for step_idx in range(int(k_steps)):
        rank_loss = listwise_ranking_loss(
            model, support_eps, tau_feat, phi=phi,
            tau_u=tau_u, tau_pi=tau_pi, apply_tau_reg=apply_tau_reg,
        )
        j_in = rank_loss + 0.5 * lam * (phi.square().sum())
        (g_phi,) = torch.autograd.grad(j_in, (phi,), create_graph=second_order)
        if not torch.isfinite(g_phi).all():
            raise FloatingPointError('Non-finite inner gradient in phi')
        # Smooth differentiable norm clipping (preserves exact 2nd-order graph!)
        g_norm = torch.sqrt(g_phi.square().sum() + 1e-12)
        clip_coef = torch.clamp(float(grad_clip) / g_norm, max=1.0)
        step_g = (g_phi * clip_coef) if second_order else (g_phi * clip_coef).detach()
        alpha_k = alphas[step_idx] if second_order else alphas[step_idx].detach()
        phi = phi - alpha_k * step_g
        traj.append(phi)
    return phi, traj


def outer_meta_loss_task(
    model: MSCAv2Module,
    support_eps: list,
    query_eps: list,
    tau_feat: np.ndarray,
    k_steps: int = 4,
    use_msl: bool = True,
    second_order: bool = True,
    tau_u: float = 0.45,
    tau_pi: float = 1.0,
    delta_reg: float = 0.03,
    exp_reg: float = 0.15,
    target_delta: np.ndarray = None,
    cl_weight: float = 0.0,
) -> torch.Tensor:
    """Exact 2nd-order outer meta-loss with MAML++ Multi-Step Loss (MSL) weighting.

    Supports optional closed-loop regret-aligned logit distillation (`target_delta`, computed
    strictly on offline training tasks) flowing through exact 2nd-order CAVIA trajectories so
    Physics FiLM and CAVIA align with 48-step closed-loop BO performance instead of myopic
    1-step ranking alone.
    """
    phi_final, phi_traj = inner_adapt_phi(
        model, support_eps, tau_feat,
        k_steps=k_steps, second_order=second_order,
        tau_u=tau_u, tau_pi=tau_pi, apply_tau_reg=True,
    )
    loss_0 = listwise_ranking_loss(
        model, query_eps, tau_feat, phi=model.zero_phi(),
        tau_u=tau_u, tau_pi=tau_pi, apply_tau_reg=True, delta_reg=delta_reg, exp_reg=exp_reg,
    )
    if not phi_traj:
        total = loss_0
    else:
        if use_msl and len(phi_traj) > 1:
            K = len(phi_traj)
            w_steps = np.arange(1, K + 1, dtype=np.float64)
            w_steps = w_steps / np.sum(w_steps)
            step_losses = [
                float(w_steps[i]) * listwise_ranking_loss(
                    model, query_eps, tau_feat, phi=phi_traj[i],
                    tau_u=tau_u, tau_pi=tau_pi, apply_tau_reg=True, delta_reg=delta_reg, exp_reg=exp_reg,
                )
                for i in range(K)
            ]
            loss_adapted = torch.stack(step_losses).sum()
        else:
            loss_adapted = listwise_ranking_loss(
                model, query_eps, tau_feat, phi=phi_final,
                tau_u=tau_u, tau_pi=tau_pi, apply_tau_reg=True, delta_reg=delta_reg, exp_reg=exp_reg,
            )
        total = 0.80 * loss_adapted + 0.20 * loss_0

    if target_delta is not None and cl_weight > 0.0 and query_eps:
        dev = model.w_head.weight.device
        dt = model.w_head.weight.dtype
        td = torch.as_tensor(target_delta, dtype=dt, device=dev).reshape(model.n_out)
        t_tau = torch.as_tensor(tau_feat, dtype=dt, device=dev).reshape(model.tau_dim)
        t_sg = torch.as_tensor(query_eps[0]['atoms']['s_glob'], dtype=dt, device=dev).reshape(model.s_glob_dim)
        _, d0 = model.compute_weights(t_tau, t_sg, phi=model.zero_phi(), apply_tau_reg=True)
        cl_0 = F.mse_loss(d0, td)
        if phi_traj:
            K = len(phi_traj)
            w_steps = np.arange(1, K + 1, dtype=np.float64)
            w_steps = w_steps / np.sum(w_steps)
            cl_steps = []
            for i in range(K):
                _, di = model.compute_weights(t_tau, t_sg, phi=phi_traj[i], apply_tau_reg=True)
                cl_steps.append(float(w_steps[i]) * F.mse_loss(di, td))
            cl_loss = 0.70 * torch.stack(cl_steps).sum() + 0.30 * cl_0
        else:
            cl_loss = cl_0
        total = total + float(cl_weight) * cl_loss
    return total


def adapt_phi_with_rollback(
    model: MSCAv2Module,
    U_obs: np.ndarray,
    Y_obs: np.ndarray,
    G_obs: np.ndarray,
    V_obs: np.ndarray,
    tau_feat: np.ndarray,
    budget: int,
    k_steps: int = 4,
    seed: int = 0,
    min_obs: int = 6,
    rollback_tol: float = 5e-4,
    fit_hypers: bool = False,
):
    """Online deployment dual guardrail:
      - t < min_obs (6): returns phi = 0 (pure physics FiLM zero-shot start).
      - t >= min_obs: runs low-dim proximal CAVIA inner loop to get phi^(K) and accepts ONLY
        if LOO/holdout validation ranking loss strictly decreases; otherwise rolls back to 0.
    """
    t = len(U_obs)
    zero = model.zero_phi().detach()
    if t < min_obs or k_steps <= 0:
        return zero, dict(
            adapted=False, reason='cold_start_or_frozen', t=t,
            val_before=None, val_after=None, phi_norm=0.0,
        )

    train_eps, val_eps = build_prefix_replay_splits(
        U_obs, Y_obs, G_obs, V_obs, budget=budget,
        seed=int(seed) + 31 * t, n_train_splits=6,
        for_validation_split=True, fit_hypers=fit_hypers,
    )
    if not train_eps or not val_eps:
        return zero, dict(
            adapted=False, reason='insufficient_splits', t=t,
            val_before=None, val_after=None, phi_norm=0.0,
        )

    with torch.no_grad():
        val_before = float(listwise_ranking_loss(model, val_eps, tau_feat, phi=zero, apply_tau_reg=False).item())

    try:
        phi_cand, _ = inner_adapt_phi(
            model, train_eps, tau_feat,
            k_steps=k_steps, second_order=False, apply_tau_reg=False,
        )
        phi_cand = phi_cand.detach()
        with torch.no_grad():
            val_after = float(listwise_ranking_loss(model, val_eps, tau_feat, phi=phi_cand, apply_tau_reg=False).item())
    except Exception as exc:
        return zero, dict(
            adapted=False, reason=f'inner_error:{exc}', t=t,
            val_before=val_before, val_after=None, phi_norm=0.0,
        )

    phi_norm = float(torch.linalg.norm(phi_cand).item())
    if math.isfinite(val_after) and (val_after < val_before - rollback_tol):
        return phi_cand, dict(
            adapted=True, reason='accepted', t=t,
            val_before=val_before, val_after=val_after,
            val_delta=val_after - val_before, phi_norm=phi_norm,
        )
    return zero, dict(
        adapted=False, reason='rollback', t=t,
        val_before=val_before, val_after=val_after,
        val_delta=(val_after - val_before) if math.isfinite(val_after) else None,
        phi_norm=0.0,
    )


def save_v2_checkpoint(path: Path, step: int, model: MSCAv2Module, optimizer, config: dict, extra: dict = None) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(
        step=int(step),
        model=model.state_dict(),
        optimizer=optimizer.state_dict() if optimizer is not None else None,
        config=config,
        extra=extra or {},
    )
    tmp = path.with_suffix(path.suffix + '.tmp')
    torch.save(payload, tmp)
    tmp.replace(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_v2_checkpoint(path: Path, model: MSCAv2Module, optimizer=None, expected_config: dict = None):
    ck = torch.load(Path(path), map_location='cpu', weights_only=False)
    if expected_config is not None and ck.get('config') != expected_config:
        raise ValueError('Checkpoint config mismatch')
    model.load_state_dict(ck['model'])
    if optimizer is not None and ck.get('optimizer') is not None:
        optimizer.load_state_dict(ck['optimizer'])
    return int(ck['step']), ck
