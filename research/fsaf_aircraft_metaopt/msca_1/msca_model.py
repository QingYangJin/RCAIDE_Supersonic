# -*- coding: utf-8 -*-
"""MSCA-1 Stage 2.2: Meta-Structured Constrained Acquisition (MSCA) model,
zero-leakage prefix replay ranking loss, FOMAML / 2nd-order MAML / ANIL inner-outer loops,
leave-one-out / holdout validation rollback, and deterministic checkpointing.

Total parameter count: 5,456 (within the 10^3 - 10^4 budget).
Zero-init output strictly degenerates to Two-Stage Constrained EI.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

from collections import OrderedDict
import hashlib
import math
from pathlib import Path
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from gp_utils import compute_analytical_atoms
from msca_data import normalize_task

W_MIN = 0.05
W_MAX = 5.0
W_SPAN = W_MAX - W_MIN
W_INIT = np.array([1.0, 0.1, 1.0, 1.0, 1.0, 1.0, 1.0], dtype=np.float32)


def _inv_sigmoid_bounded(w: np.ndarray) -> torch.Tensor:
    p = np.clip((w - W_MIN) / W_SPAN, 1e-5, 1.0 - 1e-5)
    return torch.tensor(np.log(p / (1.0 - p)), dtype=torch.float32)


class MSCAModule(nn.Module):
    """Lightweight task- & state-conditioned modulation network for structured log-space acquisition.

    Components:
      - task_enc: 4 -> 32 -> 16 -> 8  (824 params)
      - mod_net : 16 -> 48 -> 48 -> 7 (3,511 params), output weights zero-init + exact CEI bias
      - res_net : 17 -> 32 -> 16 -> 1 (1,121 params), output layer zero-init, scaled by lambda_res
    Total parameters: 5,456.
    """

    def __init__(
        self,
        task_mode: str = 'normal',
        constraint_mode: str = 'four_class',
        use_residual: bool = True,
        lambda_res: float = 0.15,
        w_exp_init: float = 0.1,
    ):
        super().__init__()
        if task_mode not in ('normal', 'constant', 'shuffled'):
            raise ValueError(f'Unknown task_mode: {task_mode}')
        if constraint_mode not in ('four_class', 'scalar_feas'):
            raise ValueError(f'Unknown constraint_mode: {constraint_mode}')
        self.task_mode = task_mode
        self.constraint_mode = constraint_mode
        self.use_residual = bool(use_residual)
        self.lambda_res = float(lambda_res) if use_residual else 0.0

        # Task encoder MLP_task(tau) -> R^8
        self.task_fc1 = nn.Linear(4, 32)
        self.task_fc2 = nn.Linear(32, 16)
        self.task_fc3 = nn.Linear(16, 8)

        # Global modulator g_theta([z_tau(8), s_glob(8)]) -> 7 positive weights in [0.05, 5.0]
        self.mod_fc1 = nn.Linear(16, 48)
        self.mod_fc2 = nn.Linear(48, 48)
        self.mod_out = nn.Linear(48, 7)

        # Local residual head Delta_theta([psi(9), z_tau(8)]) -> R
        self.res_fc1 = nn.Linear(17, 32)
        self.res_fc2 = nn.Linear(32, 16)
        self.res_out = nn.Linear(16, 1)

        w0 = W_INIT.copy()
        w0[1] = float(w_exp_init)
        self.register_buffer('w_init_bias', _inv_sigmoid_bounded(w0))
        self._init_weights()

    def _init_weights(self):
        for m in (self.task_fc1, self.task_fc2, self.task_fc3, self.mod_fc1, self.mod_fc2, self.res_fc1, self.res_fc2):
            nn.init.kaiming_uniform_(m.weight, a=math.sqrt(5))
            nn.init.zeros_(m.bias)
        # Strict zero-init on output layers so theta_0 == Two-Stage Constrained EI
        nn.init.zeros_(self.mod_out.weight)
        nn.init.zeros_(self.mod_out.bias)
        nn.init.zeros_(self.res_out.weight)
        nn.init.zeros_(self.res_out.bias)

    def n_params(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def named_param_dict(self) -> OrderedDict:
        return OrderedDict((k, p) for k, p in self.named_parameters())

    def _prep_tau(self, tau_norm: torch.Tensor) -> torch.Tensor:
        if self.task_mode == 'constant':
            return torch.zeros_like(tau_norm)
        return tau_norm

    def _functional_forward_core(self, params: dict, tau_norm: torch.Tensor, s_glob: torch.Tensor, psi: torch.Tensor):
        tau_in = self._prep_tau(tau_norm)
        # Task encoder
        z = F.silu(F.linear(tau_in, params['task_fc1.weight'], params['task_fc1.bias']))
        z = F.silu(F.linear(z, params['task_fc2.weight'], params['task_fc2.bias']))
        z = F.linear(z, params['task_fc3.weight'], params['task_fc3.bias'])  # [8]

        # Modulation head
        h = torch.cat([z, s_glob], dim=-1)  # [16]
        h = F.silu(F.linear(h, params['mod_fc1.weight'], params['mod_fc1.bias']))
        h = F.silu(F.linear(h, params['mod_fc2.weight'], params['mod_fc2.bias']))
        logits = F.linear(h, params['mod_out.weight'], params['mod_out.bias']) + self.w_init_bias
        weights = W_MIN + W_SPAN * torch.sigmoid(logits)  # [7]: w_EI, w_exp, w_EVR, gamma_1..4

        # Residual head
        if self.use_residual and self.lambda_res > 0.0:
            z_exp = z.unsqueeze(0).expand(psi.shape[0], -1)
            r = torch.cat([psi, z_exp], dim=-1)  # [M, 17]
            r = F.silu(F.linear(r, params['res_fc1.weight'], params['res_fc1.bias']))
            r = F.silu(F.linear(r, params['res_fc2.weight'], params['res_fc2.bias']))
            delta = torch.tanh(F.linear(r, params['res_out.weight'], params['res_out.bias'])).squeeze(-1)
        else:
            delta = torch.zeros(psi.shape[0], dtype=psi.dtype, device=psi.device)

        return weights, delta, z

    def score_from_atoms(
        self,
        atoms: dict,
        tau_norm: np.ndarray,
        params: dict = None,
    ):
        """Differentiably compute alpha_theta(x | D_t, tau) over candidate menu [M].

        Returns (alpha [M], weights [7], delta [M]).
        """
        if params is None:
            params = self.named_param_dict()
        device = next(iter(params.values())).device
        dtype = next(iter(params.values())).dtype

        t_tau = torch.as_tensor(tau_norm, dtype=dtype, device=device).reshape(4)
        s_glob_np = atoms['s_glob'].copy()
        log_pof_std_np = atoms['log_pof_std'].copy()
        psi_np = atoms['psi'].copy()

        # Ablation 3: scalar_feas strips 4-class breakdown & stage signaling
        if self.constraint_mode == 'scalar_feas':
            # Collapse 4 constraint classes into a single standardized joint scalar log-PoF
            joint = np.sum(atoms['log_pof'], axis=1)
            jsd = float(np.std(joint))
            joint_std = (joint - float(np.mean(joint))) / max(jsd, 1e-6) if jsd > 1e-8 else np.zeros_like(joint)
            log_pof_std_np = np.repeat(joint_std[:, None] / 4.0, 4, axis=1)
            # Strip per-class violation freq and stage flag from global state
            infeas_rate = 1.0 - s_glob_np[2]
            s_glob_np[0] = 0.5
            s_glob_np[4:8] = infeas_rate
            psi_np[:, 3:7] = log_pof_std_np

        t_sglob = torch.as_tensor(s_glob_np, dtype=dtype, device=device).reshape(8)
        t_psi = torch.as_tensor(psi_np, dtype=dtype, device=device)
        t_log_ei = torch.as_tensor(atoms['log_ei_std'], dtype=dtype, device=device)
        t_sig_f = torch.as_tensor(atoms['sig_f_std'], dtype=dtype, device=device)
        t_log_evr = torch.as_tensor(atoms['log_evr_std'], dtype=dtype, device=device)
        t_log_pof = torch.as_tensor(log_pof_std_np, dtype=dtype, device=device)  # [M, 4]

        weights, delta, _ = self._functional_forward_core(params, t_tau, t_sglob, t_psi)
        w_ei, w_exp, w_evr = weights[0], weights[1], weights[2]
        gammas = weights[3:7]  # [4]

        i_feas = float(atoms['i_feas'])
        if i_feas > 0.5:
            obj_term = w_ei * t_log_ei + w_exp * t_sig_f
        else:
            obj_term = w_evr * t_log_evr

        cons_term = torch.matmul(t_log_pof, gammas)
        alpha = obj_term + cons_term + self.lambda_res * delta
        return alpha, weights, delta


def compute_heldout_utility(
    Y_ctx: np.ndarray,
    V_ctx: np.ndarray,
    Y_held: np.ndarray,
    V_held: np.ndarray,
) -> np.ndarray:
    """State-adaptive true utility u*(x) for held-out observed points C_held given context D_ctx.

    Strictly uses only D_ctx to determine stage & reference scales; evaluates true paid labels
    of C_held (zero future-label leakage beyond already-paid D_m).
    """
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
        scale = max(0.05 * y_best, iqr, 1.0)
        for i in range(m):
            if feas_held[i]:
                u[i] = float(np.clip((y_best - Y_held[i]) / scale, -1.5, 3.0))
            else:
                u[i] = -2.0 - float(np.clip(V_held[i] / 0.15, 0.0, 2.0))
    else:
        v_min = float(np.min(V_ctx)) if len(V_ctx) > 0 else 1.0
        v_scale = max(v_min, 0.05)
        # If any held-out point is feasible, rank them inside [1.8, 2.8] (lower fuel = higher)
        if np.any(feas_held):
            fh_vals = Y_held[feas_held]
            fh_min = float(np.min(fh_vals))
            fh_span = max(float(np.ptp(fh_vals)), 0.05 * fh_min, 1.0)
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
    """Build zero-leakage prefix replay episodes strictly inside paid prefix D_m.

    When `for_validation_split=True` (used for online LOO / holdout rollback at t >= 6):
      Partitions D_m into D_inner (first m - n_val points) and D_val (last n_val points, n_val in [2,4]).
      - train_episodes: splits strictly inside D_inner (never touches D_val labels!)
      - val_episodes  : context = D_inner predicting held-out = D_val (strictly out-of-sample!).
    When `for_validation_split=False`:
      Returns list of (atoms, u_star) episodes sampled across D_m.
    """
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
        # Strict disjoint holdout inside paid prefix D_m (m >= 6)
        n_val = min(4, max(2, m // 3))
        inner_idx = np.arange(0, m - n_val)
        val_idx = np.arange(m - n_val, m)
        val_eps = [make_ep(inner_idx, val_idx)]
        # Also include a chronological split if m >= 9 for lower-variance validation
        if m >= 9:
            half = m - n_val - 2
            val_eps.append(make_ep(np.arange(0, half), val_idx))

        train_eps = []
        n_in = len(inner_idx)
        # Chronological split inside inner_idx
        if n_in >= 4:
            c0 = max(2, n_in // 2)
            train_eps.append(make_ep(inner_idx[:c0], inner_idx[c0:]))
        # Stratified random splits strictly inside inner_idx
        for _ in range(max(1, n_train_splits - len(train_eps))):
            if n_in < 4:
                break
            perm = rng.permutation(inner_idx)
            c = int(rng.integers(max(2, n_in // 2), n_in - 1))
            train_eps.append(make_ep(perm[:c], perm[c:]))
        return train_eps, val_eps

    # General prefix replay splits over D_m
    eps = []
    # 1. Chronological prefix splits (matching real optimization trajectory)
    cut_points = sorted({max(2, m // 2), max(3, int(round(0.7 * m)))})
    for c in cut_points:
        if 2 <= c <= m - 2:
            eps.append(make_ep(np.arange(0, c), np.arange(c, m)))
    # 2. Random context/held-out splits inside D_m
    while len(eps) < n_train_splits:
        perm = rng.permutation(m)
        c = int(rng.integers(max(2, m // 2), max(3, m - 1)))
        if m - c < 2:
            c = m - 2
        eps.append(make_ep(perm[:c], perm[c:]))
    return eps


def ranking_loss_on_episodes(
    model: MSCAModule,
    params: dict,
    episodes: list,
    tau_norm: np.ndarray,
    tau_u: float = 0.5,
    tau_pi: float = 1.0,
    terminal_weight: float = 0.0,
) -> torch.Tensor:
    """Listwise softmax cross-entropy ranking loss (+ optional expected utility surrogate)."""
    losses = []
    for ep in episodes:
        alpha, _, _ = model.score_from_atoms(ep['atoms'], tau_norm, params=params)
        u_t = torch.as_tensor(ep['u_star'], dtype=alpha.dtype, device=alpha.device)
        q_star = F.softmax(u_t / tau_u, dim=0)
        log_p = F.log_softmax(alpha / tau_pi, dim=0)
        ce = -(q_star * log_p).sum()
        if terminal_weight > 0.0:
            p = torch.exp(log_p)
            # Negative expected utility (minimization objective)
            exp_u = (p * u_t).sum()
            best_u = u_t.max().detach()
            surr = (best_u - exp_u)
            losses.append(ce + terminal_weight * surr)
        else:
            losses.append(ce)
    return torch.stack(losses).mean()


def inner_adapt(
    model: MSCAModule,
    params: dict,
    episodes: list,
    tau_norm: np.ndarray,
    steps: int = 3,
    inner_lr: float = 0.05,
    second_order: bool = False,
    anil: bool = False,
    grad_clip: float = 5.0,
    tau_u: float = 0.5,
    tau_pi: float = 1.0,
) -> OrderedDict:
    """Differentiable inner-loop MAML / ANIL adaptation on prefix replay episodes.

    When `anil=True`, freezes task_enc (`task_fc*`) in the inner loop and adapts only
    modulation & residual heads (`mod_*`, `res_*`).
    """
    fast = OrderedDict((k, v) for k, v in params.items())
    if steps <= 0 or not episodes:
        return fast

    adapt_keys = [
        k for k in fast.keys()
        if (not anil) or (not k.startswith('task_fc'))
    ]

    for _ in range(steps):
        loss = ranking_loss_on_episodes(model, fast, episodes, tau_norm, tau_u=tau_u, tau_pi=tau_pi)
        adapt_tensors = [fast[k] for k in adapt_keys]
        grads = torch.autograd.grad(
            loss, adapt_tensors, create_graph=second_order, allow_unused=True
        )
        # Global norm clipping for numerical stability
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
                raise FloatingPointError(f'Non-finite inner gradient in {k}')
            step_g = g if second_order else g.detach()
            new_fast[k] = fast[k] - inner_lr * scale * step_g
        fast = new_fast
    return fast


def adapt_with_rollback(
    model: MSCAModule,
    U_obs: np.ndarray,
    Y_obs: np.ndarray,
    G4_obs: np.ndarray,
    V_obs: np.ndarray,
    tau_norm: np.ndarray,
    budget: int,
    steps: int = 3,
    inner_lr: float = 0.05,
    anil: bool = False,
    seed: int = 0,
    min_obs: int = 6,
    rollback_tol: float = 1e-4,
    fit_hypers: bool = False,
):
    """Online deployment adaptation with cold-start protection (t < 6) and LOO/holdout rollback.

    Returns (active_params, info_dict).
    """
    base_params = OrderedDict((k, p.detach().clone().requires_grad_(True)) for k, p in model.named_parameters())
    t = len(U_obs)
    if t < min_obs or steps <= 0:
        return base_params, dict(adapted=False, reason='cold_start_or_zero_steps', t=t, val_before=None, val_after=None)

    train_eps, val_eps = build_prefix_replay_splits(
        U_obs, Y_obs, G4_obs, V_obs, budget=budget,
        seed=seed + 31 * t, n_train_splits=5, for_validation_split=True, fit_hypers=fit_hypers,
    )
    if not train_eps or not val_eps:
        return base_params, dict(adapted=False, reason='insufficient_splits', t=t, val_before=None, val_after=None)

    with torch.no_grad():
        val_before = float(ranking_loss_on_episodes(model, base_params, val_eps, tau_norm).item())

    try:
        cand_params = inner_adapt(
            model, base_params, train_eps, tau_norm,
            steps=steps, inner_lr=inner_lr, second_order=False, anil=anil,
        )
        with torch.no_grad():
            val_after = float(ranking_loss_on_episodes(model, cand_params, val_eps, tau_norm).item())
    except Exception as exc:
        return base_params, dict(adapted=False, reason=f'inner_error:{exc}', t=t, val_before=val_before, val_after=None)

    if math.isfinite(val_after) and (val_after < val_before - rollback_tol):
        return OrderedDict((k, v.detach()) for k, v in cand_params.items()), dict(
            adapted=True, reason='accepted', t=t, val_before=val_before, val_after=val_after,
            val_delta=val_after - val_before,
        )
    return OrderedDict((k, v.detach()) for k, v in base_params.items()), dict(
        adapted=False, reason='rollback', t=t, val_before=val_before, val_after=val_after,
        val_delta=(val_after - val_before) if math.isfinite(val_after) else None,
    )


def save_checkpoint(path: Path, step: int, model: MSCAModule, optimizer, config: dict, extra: dict = None):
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


def load_checkpoint(path: Path, model: MSCAModule, optimizer=None, expected_config: dict = None):
    ck = torch.load(Path(path), map_location='cpu', weights_only=False)
    if expected_config is not None and ck.get('config') != expected_config:
        raise ValueError('Checkpoint config mismatch')
    model.load_state_dict(ck['model'])
    if optimizer is not None and ck.get('optimizer') is not None:
        optimizer.load_state_dict(ck['optimizer'])
    return int(ck['step']), ck
