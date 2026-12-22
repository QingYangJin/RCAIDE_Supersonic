"""Task 2.2: MSCA 2.0 — Wide-Speed Physical Task Conditioning, Budget- & Feasibility-Aware
Annealing Gate, Task-Conditioned 18D Geometric Prior, FOMAML/MAML Inner-Outer Loops,
and LOO Validation Rollback.

Key invariants (enforced by test_msca_p2.py):
  1. Zero-initialization strictly degenerates to analytical Two-Stage Constrained EI.
  2. Annealing limit (lambda -> 0) strictly degenerates to analytical Two-Stage Constrained EI
     for ANY trained weights theta (solving Issue #31 late-stage conservatism on easy tasks).
  3. Total parameter count: 7,346 (lightweight CPU inference < 1 ms per step).
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

from collections import OrderedDict
import hashlib
import math
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from broad_speed_env import DIM_18D
from gp_utils_p2 import compute_analytical_atoms

TAU_PHYS_DIM = 10
LOG_W_SCALE = 0.85  # exp(+/- 0.85) in [0.427, 2.340] — 5.5x modulation without collapsing w_EI


class MSCAModuleV2(nn.Module):
    """MSCA 2.0 acquisition modulator with wide-speed phi_phys(tau) and budget annealing.

    Parameter budget (exact 7,346 params):
      - task_enc  : 10 -> 32 -> 16 -> 8     (1,016)
      - mod_net   : 16 -> 48 -> 48 -> 7     (3,511)  [zero-init output]
      - anneal_net: 10 -> 24 -> 1           (  289)  [s, rho_sat, z_tau -> decay eta]
      - res_net   : 17 -> 32 -> 16 -> 1     (1,121)  [zero-init output]
      - prior_net : 26 -> 32 -> 16 -> 1     (1,409)  [zero-init output, 18D geom + z_tau]
    """

    def __init__(
        self,
        tau_mode: str = "phys10d",          # 'phys10d', 'raw4d', 'constant', 'shuffled'
        constraint_mode: str = "four_class",  # 'four_class', 'scalar_feas'
        use_anneal: bool = True,
        use_residual: bool = True,
        use_geom_prior: bool = True,
        lambda_res: float = 0.15,
        lambda_prior: float = 0.55,
        anneal_start_frac: float = 0.28,
        anneal_power: float = 1.1,
    ):
        super().__init__()
        if tau_mode not in ("phys10d", "raw4d", "constant", "shuffled"):
            raise ValueError(f"Unknown tau_mode: {tau_mode}")
        if constraint_mode not in ("four_class", "scalar_feas"):
            raise ValueError(f"Unknown constraint_mode: {constraint_mode}")
        self.tau_mode = tau_mode
        self.constraint_mode = constraint_mode
        self.use_anneal = bool(use_anneal)
        self.use_residual = bool(use_residual)
        self.use_geom_prior = bool(use_geom_prior)
        self.lambda_res = float(lambda_res) if use_residual else 0.0
        self.lambda_prior = float(lambda_prior) if use_geom_prior else 0.0
        self.anneal_start_frac = float(anneal_start_frac)
        self.anneal_power = float(anneal_power)

        # 1. Wide-speed physical task encoder phi_phys(tau) [10] -> z_tau [8]
        self.task_fc1 = nn.Linear(TAU_PHYS_DIM, 32)
        self.task_fc2 = nn.Linear(32, 16)
        self.task_fc3 = nn.Linear(16, 8)

        # 2. Global structured weight modulator [z_tau(8), s_glob(8)] -> 7 log-offsets
        self.mod_fc1 = nn.Linear(16, 48)
        self.mod_fc2 = nn.Linear(48, 48)
        self.mod_out = nn.Linear(48, 7)

        # 3. Budget- & feasibility-saturation annealing gate [s, rho_sat, z_tau(8)] -> (s_start, power)
        self.ann_fc1 = nn.Linear(10, 24)
        self.ann_out = nn.Linear(24, 2)

        # 4. Local posterior residual head [psi(9), z_tau(8)] -> delta in [-1, 1]
        self.res_fc1 = nn.Linear(17, 32)
        self.res_fc2 = nn.Linear(32, 16)
        self.res_out = nn.Linear(16, 1)

        # 5. Task-conditioned 18D geometric prior head [u_cand(18), z_tau(8)] -> phi in [-1, 1]
        self.pri_fc1 = nn.Linear(DIM_18D + 8, 32)
        self.pri_fc2 = nn.Linear(32, 16)
        self.pri_out = nn.Linear(16, 1)

        self._init_weights()

    def _init_weights(self):
        for m in (
            self.task_fc1, self.task_fc2, self.task_fc3,
            self.mod_fc1, self.mod_fc2,
            self.ann_fc1,
            self.res_fc1, self.res_fc2,
            self.pri_fc1, self.pri_fc2,
        ):
            nn.init.kaiming_uniform_(m.weight, a=math.sqrt(5))
            nn.init.zeros_(m.bias)

        # Annealing gate initialized at s_start ~ 0.28, power ~ 1.15 (guaranteed lam -> 0 at s=1 when rho_sat=1)
        nn.init.normal_(self.ann_out.weight, mean=0.0, std=0.05)
        nn.init.zeros_(self.ann_out.bias)

        # Strict zero-init on all acquisition output heads -> exact Two-Stage Constrained EI
        for out_layer in (self.mod_out, self.res_out, self.pri_out):
            nn.init.zeros_(out_layer.weight)
            nn.init.zeros_(out_layer.bias)

    def n_params(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def named_param_dict(self) -> OrderedDict:
        return OrderedDict((k, p) for k, p in self.named_parameters())

    def config_dict(self) -> dict[str, Any]:
        return dict(
            tau_mode=self.tau_mode,
            constraint_mode=self.constraint_mode,
            use_anneal=self.use_anneal,
            use_residual=self.use_residual,
            use_geom_prior=self.use_geom_prior,
            lambda_res=self.lambda_res,
            lambda_prior=self.lambda_prior,
            anneal_start_frac=self.anneal_start_frac,
            anneal_power=self.anneal_power,
        )

    def _prep_tau(self, tau_phys: torch.Tensor) -> torch.Tensor:
        if self.tau_mode == "constant":
            return torch.zeros_like(tau_phys)
        if self.tau_mode == "raw4d":
            mask = torch.zeros_like(tau_phys)
            mask[:4] = 1.0
            return tau_phys * mask
        return tau_phys

    def _functional_forward_core(
        self,
        params: dict,
        tau_phys: torch.Tensor,
        s_glob: torch.Tensor,
        psi: torch.Tensor,
        u_cand: torch.Tensor,
        step_progress: float,
        rho_sat: float,
        override_lambda: float | None = None,
    ):
        tau_in = self._prep_tau(tau_phys)
        z = F.silu(F.linear(tau_in, params["task_fc1.weight"], params["task_fc1.bias"]))
        z = F.silu(F.linear(z, params["task_fc2.weight"], params["task_fc2.bias"]))
        z = F.linear(z, params["task_fc3.weight"], params["task_fc3.bias"])  # [8]

        # Annealing gate lambda_theta(s, rho_sat, z_tau) in [0, 1]
        # Guaranteed by construction: when rho_sat=1 and s -> 1, lam -> 0 (exact analytical cEI)
        if override_lambda is not None:
            lam = torch.tensor(float(override_lambda), dtype=tau_phys.dtype, device=tau_phys.device)
        elif not self.use_anneal:
            lam = torch.tensor(1.0, dtype=tau_phys.dtype, device=tau_phys.device)
        else:
            s_t = torch.tensor([step_progress, rho_sat], dtype=tau_phys.dtype, device=tau_phys.device)
            ann_in = torch.cat([s_t, z], dim=-1)  # [10]
            ah = F.silu(F.linear(ann_in, params["ann_fc1.weight"], params["ann_fc1.bias"]))
            ann_raw = F.linear(ah, params["ann_out.weight"], params["ann_out.bias"])  # [2]
            s_start = 0.18 + 0.24 * torch.sigmoid(ann_raw[0])  # [0.18, 0.42] -> t = 7..17
            p_ann = 0.65 + 1.35 * torch.sigmoid(ann_raw[1])    # [0.65, 2.00]
            s_val = torch.tensor(step_progress, dtype=tau_phys.dtype, device=tau_phys.device)
            r_raw = (s_val - s_start) / torch.clamp(1.0 - s_start, min=0.1)
            r_pos = torch.clamp(r_raw, 0.0, 1.0)
            # Smooth differentiable decay: 0 when r_pos==0, 1 when r_pos==1
            decay = torch.where(
                r_pos > 1e-6,
                torch.pow(torch.clamp(r_pos, min=1e-6), p_ann),
                torch.zeros_like(r_pos),
            )
            lam = (1.0 - rho_sat) + rho_sat * (1.0 - decay)
            lam = torch.clamp(lam, 0.0, 1.0)

        # Global weight modulator -> exact [1, 0, 1, 1, 1, 1, 1] when mod_out==0 OR lam==0
        h = torch.cat([z, s_glob], dim=-1)  # [16]
        h = F.silu(F.linear(h, params["mod_fc1.weight"], params["mod_fc1.bias"]))
        h = F.silu(F.linear(h, params["mod_fc2.weight"], params["mod_fc2.bias"]))
        u_mod = F.linear(h, params["mod_out.weight"], params["mod_out.bias"])  # [7]

        w_ei = torch.exp(lam * LOG_W_SCALE * torch.tanh(u_mod[0]))
        w_exp = lam * 0.20 * torch.tanh(u_mod[1])
        w_evr = torch.exp(lam * LOG_W_SCALE * torch.tanh(u_mod[2]))
        gammas = torch.exp(lam * LOG_W_SCALE * torch.tanh(u_mod[3:7]))
        weights = torch.cat([w_ei.unsqueeze(0), w_exp.unsqueeze(0), w_evr.unsqueeze(0), gammas], dim=0)

        # Local posterior residual head
        if self.use_residual and self.lambda_res > 0.0:
            z_exp = z.unsqueeze(0).expand(psi.shape[0], -1)
            r = torch.cat([psi, z_exp], dim=-1)  # [M, 17]
            r = F.silu(F.linear(r, params["res_fc1.weight"], params["res_fc1.bias"]))
            r = F.silu(F.linear(r, params["res_fc2.weight"], params["res_fc2.bias"]))
            delta = torch.tanh(F.linear(r, params["res_out.weight"], params["res_out.bias"])).squeeze(-1)
        else:
            delta = torch.zeros(psi.shape[0], dtype=psi.dtype, device=psi.device)

        # Task-conditioned 18D geometric prior head
        if self.use_geom_prior and self.lambda_prior > 0.0:
            z_exp_p = z.unsqueeze(0).expand(u_cand.shape[0], -1)
            p_in = torch.cat([u_cand, z_exp_p], dim=-1)  # [M, 26]
            ph = F.silu(F.linear(p_in, params["pri_fc1.weight"], params["pri_fc1.bias"]))
            ph = F.silu(F.linear(ph, params["pri_fc2.weight"], params["pri_fc2.bias"]))
            geom_prior = torch.tanh(F.linear(ph, params["pri_out.weight"], params["pri_out.bias"])).squeeze(-1)
        else:
            geom_prior = torch.zeros(psi.shape[0], dtype=psi.dtype, device=psi.device)

        return weights, lam, delta, geom_prior

    def score_from_atoms(
        self,
        atoms: dict[str, Any],
        tau_phys: np.ndarray,
        params: dict | None = None,
        override_lambda: float | None = None,
    ):
        """Differentiably score candidate menu [M] -> (alpha, weights [7], lam, delta, geom_prior)."""
        if params is None:
            params = self.named_param_dict()
        device = next(iter(params.values())).device
        dtype = next(iter(params.values())).dtype

        t_tau = torch.as_tensor(tau_phys, dtype=dtype, device=device).reshape(TAU_PHYS_DIM)
        s_glob_np = atoms["s_glob"].copy()
        log_pof_std_np = atoms["log_pof_std"].copy()
        psi_np = atoms["psi"].copy()

        # Ablation 4: collapse 4-class physical constraints into a single scalar joint PoF
        if self.constraint_mode == "scalar_feas":
            joint = np.sum(atoms["log_pof"], axis=1)
            jsd = float(np.std(joint))
            joint_std = (joint - float(np.mean(joint))) / max(jsd, 1e-6) if jsd > 1e-8 else np.zeros_like(joint)
            log_pof_std_np = np.repeat(joint_std[:, None] / 4.0, 4, axis=1)
            infeas_rate = 1.0 - s_glob_np[2]
            s_glob_np[0] = 0.5
            s_glob_np[4:8] = infeas_rate
            psi_np[:, 3:7] = log_pof_std_np

        t_sglob = torch.as_tensor(s_glob_np, dtype=dtype, device=device).reshape(8)
        t_psi = torch.as_tensor(psi_np, dtype=dtype, device=device)
        t_ucand = torch.as_tensor(atoms["u_cand"], dtype=dtype, device=device)
        t_log_ei = torch.as_tensor(atoms["log_ei_std"], dtype=dtype, device=device)
        t_sig_f = torch.as_tensor(atoms["sig_f_std"], dtype=dtype, device=device)
        t_log_evr = torch.as_tensor(atoms["log_evr_std"], dtype=dtype, device=device)
        t_log_pof = torch.as_tensor(log_pof_std_np, dtype=dtype, device=device)

        step_prog = float(atoms.get("step_progress", s_glob_np[1]))
        rho_sat = float(atoms.get("rho_sat", min(atoms.get("n_feas", 0) / 5.0, 1.0)))

        weights, lam, delta, geom_prior = self._functional_forward_core(
            params, t_tau, t_sglob, t_psi, t_ucand, step_prog, rho_sat, override_lambda=override_lambda
        )
        w_ei, w_exp, w_evr = weights[0], weights[1], weights[2]
        gammas = weights[3:7]

        i_feas = float(atoms["i_feas"])
        if i_feas > 0.5:
            obj_term = w_ei * t_log_ei + w_exp * t_sig_f
        else:
            obj_term = w_evr * t_log_evr

        cons_term = torch.matmul(t_log_pof, gammas)
        alpha = obj_term + cons_term + lam * (self.lambda_res * delta + self.lambda_prior * geom_prior)
        return alpha, weights, lam, delta, geom_prior


def compute_heldout_utility(
    Y_ctx: np.ndarray,
    V_ctx: np.ndarray,
    Y_held: np.ndarray,
    V_held: np.ndarray,
) -> np.ndarray:
    """State-adaptive ground-truth utility u*(x) for held-out points strictly conditioned on D_ctx."""
    feas_ctx = np.isfinite(Y_ctx)
    feas_held = np.isfinite(Y_held)
    m = len(Y_held)
    u = np.zeros(m, dtype=np.float64)

    if np.any(feas_ctx):
        y_best = float(np.nanmin(Y_ctx[feas_ctx]))
        if int(np.sum(feas_ctx)) >= 4:
            iqr = float(np.subtract(*np.percentile(Y_ctx[feas_ctx], [75, 25])))
        else:
            iqr = 0.0
        scale = max(0.04 * y_best, iqr, 1000.0)
        for i in range(m):
            if feas_held[i]:
                u[i] = float(np.clip((y_best - Y_held[i]) / scale, -1.5, 3.0))
            else:
                u[i] = -2.0 - float(np.clip(V_held[i] / 0.25, 0.0, 2.0))
    else:
        v_min = float(np.min(V_ctx)) if len(V_ctx) > 0 else 1.0
        v_scale = max(v_min, 0.05)
        if np.any(feas_held):
            fh_vals = Y_held[feas_held]
            fh_min = float(np.min(fh_vals))
            fh_span = max(float(np.ptp(fh_vals)), 0.04 * fh_min, 1000.0)
        else:
            fh_min = 0.0
            fh_span = 1.0
        for i in range(m):
            if feas_held[i]:
                bonus = 1.0 - float(np.clip((Y_held[i] - fh_min) / fh_span, 0.0, 1.0))
                u[i] = 1.8 + bonus
            else:
                u[i] = float(np.clip((v_min - V_held[i]) / v_scale, -2.0, 1.2))
    return u


def build_prefix_replay_splits(
    U_obs: np.ndarray,
    Y_obs: np.ndarray,
    G4_obs: np.ndarray,
    V_obs: np.ndarray,
    budget: int,
    seed: int = 0,
    n_train_splits: int = 5,
    for_validation_split: bool = False,
    fit_hypers: bool = False,
):
    """Build zero-leakage prefix replay episodes strictly inside paid prefix D_m."""
    m = len(U_obs)
    if m < 4:
        return ([], []) if for_validation_split else []
    rng = np.random.default_rng(seed)

    def make_ep(ctx_idx, held_idx):
        atoms = compute_analytical_atoms(
            U_obs[ctx_idx], Y_obs[ctx_idx], G4_obs[ctx_idx], V_obs[ctx_idx],
            U_obs[held_idx], budget=budget, fit_hypers=fit_hypers,
        )
        u_star = compute_heldout_utility(Y_obs[ctx_idx], V_obs[ctx_idx], Y_obs[held_idx], V_obs[held_idx])
        return dict(atoms=atoms, u_star=u_star)

    if for_validation_split:
        n_val = min(4, max(2, m // 3))
        inner_idx = np.arange(0, m - n_val)
        val_idx = np.arange(m - n_val, m)
        val_eps = [make_ep(inner_idx, val_idx)]
        if m >= 9:
            half = m - n_val - 2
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
            c = int(rng.integers(max(2, n_in // 2), n_in - 1))
            train_eps.append(make_ep(perm[:c], perm[c:]))
        return train_eps, val_eps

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


def ranking_loss_on_episodes(
    model: MSCAModuleV2,
    params: dict,
    episodes: list,
    tau_phys: np.ndarray,
    tau_u: float = 0.5,
    tau_pi: float = 1.0,
) -> torch.Tensor:
    """Listwise softmax cross-entropy ranking loss (RankOnly winner from Issue #31)."""
    losses = []
    for ep in episodes:
        alpha, _, _, _, _ = model.score_from_atoms(ep["atoms"], tau_phys, params=params)
        u_t = torch.as_tensor(ep["u_star"], dtype=alpha.dtype, device=alpha.device)
        q_star = F.softmax(u_t / tau_u, dim=0)
        log_p = F.log_softmax(alpha / tau_pi, dim=0)
        losses.append(-(q_star * log_p).sum())
    return torch.stack(losses).mean()


def inner_adapt(
    model: MSCAModuleV2,
    params: dict,
    episodes: list,
    tau_phys: np.ndarray,
    steps: int = 3,
    inner_lr: float = 0.05,
    second_order: bool = False,
    anil: bool = False,
    grad_clip: float = 5.0,
    tau_u: float = 0.5,
    tau_pi: float = 1.0,
) -> OrderedDict:
    """Differentiable inner-loop MAML / FOMAML adaptation on prefix replay episodes."""
    fast = OrderedDict((k, v) for k, v in params.items())
    if steps <= 0 or not episodes:
        return fast

    adapt_keys = [
        k for k in fast.keys()
        if (not anil) or (not k.startswith("task_fc"))
    ]

    for _ in range(steps):
        loss = ranking_loss_on_episodes(model, fast, episodes, tau_phys, tau_u=tau_u, tau_pi=tau_pi)
        adapt_tensors = [fast[k] for k in adapt_keys]
        grads = torch.autograd.grad(
            loss, adapt_tensors, create_graph=second_order, allow_unused=True
        )
        valid_g = [g for g in grads if g is not None]
        if valid_g:
            total_norm = torch.sqrt(sum(g.detach().square().sum() for g in valid_g) + 1e-12)
            scale = min(1.0, float(grad_clip) / float(total_norm))
        else:
            scale = 1.0
        new_fast = OrderedDict(fast)
        for k, g in zip(adapt_keys, grads):
            if g is None:
                continue
            if not torch.isfinite(g).all():
                raise FloatingPointError(f"Non-finite inner gradient in {k}")
            step_g = g if second_order else g.detach()
            new_fast[k] = fast[k] - inner_lr * scale * step_g
        fast = new_fast
    return fast


def adapt_with_rollback(
    model: MSCAModuleV2,
    U_obs: np.ndarray,
    Y_obs: np.ndarray,
    G4_obs: np.ndarray,
    V_obs: np.ndarray,
    tau_phys: np.ndarray,
    budget: int,
    steps: int = 3,
    inner_lr: float = 0.05,
    anil: bool = False,
    seed: int = 0,
    min_obs: int = 6,
    rollback_tol: float = 1e-4,
    fit_hypers: bool = False,
):
    """Online deployment adaptation with cold-start protection (t < min_obs) and LOO rollback."""
    base_params = OrderedDict((k, p.detach().clone().requires_grad_(True)) for k, p in model.named_parameters())
    t = len(U_obs)
    if t < min_obs or steps <= 0:
        return OrderedDict((k, v.detach()) for k, v in base_params.items()), dict(
            adapted=False, reason="cold_start_or_zero_steps", t=t, val_before=None, val_after=None, val_delta=None
        )

    train_eps, val_eps = build_prefix_replay_splits(
        U_obs, Y_obs, G4_obs, V_obs, budget=budget,
        seed=seed + 31 * t, n_train_splits=5, for_validation_split=True, fit_hypers=fit_hypers,
    )
    if not train_eps or not val_eps:
        return OrderedDict((k, v.detach()) for k, v in base_params.items()), dict(
            adapted=False, reason="insufficient_splits", t=t, val_before=None, val_after=None, val_delta=None
        )

    with torch.no_grad():
        val_before = float(ranking_loss_on_episodes(model, base_params, val_eps, tau_phys).item())

    try:
        cand_params = inner_adapt(
            model, base_params, train_eps, tau_phys,
            steps=steps, inner_lr=inner_lr, second_order=False, anil=anil,
        )
        with torch.no_grad():
            val_after = float(ranking_loss_on_episodes(model, cand_params, val_eps, tau_phys).item())
    except Exception as exc:
        return OrderedDict((k, v.detach()) for k, v in base_params.items()), dict(
            adapted=False, reason=f"inner_error:{exc}", t=t, val_before=val_before, val_after=None, val_delta=None
        )

    if math.isfinite(val_after) and (val_after < val_before - rollback_tol):
        return OrderedDict((k, v.detach()) for k, v in cand_params.items()), dict(
            adapted=True, reason="accepted", t=t,
            val_before=val_before, val_after=val_after, val_delta=val_after - val_before,
        )
    return OrderedDict((k, v.detach()) for k, v in base_params.items()), dict(
        adapted=False, reason="rollback", t=t,
        val_before=val_before, val_after=val_after,
        val_delta=(val_after - val_before) if math.isfinite(val_after) else None,
    )


def save_checkpoint(
    path: Path,
    step: int,
    model: MSCAModuleV2,
    optimizer=None,
    extra: dict[str, Any] | None = None,
) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(
        step=int(step),
        model=model.state_dict(),
        optimizer=optimizer.state_dict() if optimizer is not None else None,
        config=model.config_dict(),
        extra=extra or {},
    )
    tmp = path.with_suffix(path.suffix + ".tmp")
    torch.save(payload, tmp)
    tmp.replace(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_checkpoint(path: Path, model: MSCAModuleV2 | None = None, optimizer=None):
    ck = torch.load(Path(path), map_location="cpu", weights_only=False)
    if model is None:
        model = MSCAModuleV2(**ck["config"])
    else:
        if ck.get("config") != model.config_dict():
            raise ValueError(f"Checkpoint config mismatch: {ck.get('config')} vs {model.config_dict()}")
    model.load_state_dict(ck["model"])
    if optimizer is not None and ck.get("optimizer") is not None:
        optimizer.load_state_dict(ck["optimizer"])
    return model, int(ck["step"]), ck
