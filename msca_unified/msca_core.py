# -*- coding: utf-8 -*-
"""Unified MSCA Core Architecture for SMO Final Submission (Issue #39).

Unifies the strictly monotonic, architecture-agnostic backbone of #35/#38 MSCA-v2
  - Shared single-scale log-space analytical atoms (gp_atoms_v2.py)
  - Dimensionless physics task encoding + LayerNorm + MMAML bounded residual FiLM
  - Log-symmetric bounded weights in [0.25, 4.0] + 8D CAVIA/iMAML/MAML++ exact 2nd-order loop + LOO rollback
with the two dimension-agnostic upgrades validated in #33:
  1. Feasibility-Adaptive Budget Annealing Gate lambda_ann(t) in [0, 1]
     (holds lambda_ann == 1.0 during cold start & hidden shifts until n_feas >= N_sat,
      then smoothly decays lambda_ann(t) = 1 - s_tilde(t)^{p_ann} -> 0 for exact LogCEI recovery);
  2. Shift-Guarded Architecture-Agnostic piBO Kernel Design Prior Phi_prior(x | tau)
     (zero extra neural parameters, arbitrary dimension d, gated by online shift detector eta_prior(D_t) in [0, 1]).

Strictly zero black-box residual heads and zero geometry-specific neural prior heads:
the exact same `MSCAUnifiedModule` runs byte-identically across:
  - Level 1: Multi-Task Math Benchmarks (d=6, 10, 12; K_c=4)
  - Level 2: 17D Subsonic Transport HGP & Real v0.3 RCAIDE (d=17; K_c=4)
  - Level 3: 19D Strict Equal-Area Concorde-MDO-v2 & Live SU2 (d=19; K_c=5).
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import hashlib
import math
from pathlib import Path
import sys
from typing import Any

import numpy as np
from scipy.spatial.distance import cdist
import torch
from torch import nn
from torch.nn import functional as F

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
FROZEN_GP_DIR = REPO_ROOT / "supersonic_mdo_cfd" / "concorde_mdo_v2" / "msca_v2_frozen"
if str(FROZEN_GP_DIR) not in sys.path:
    sys.path.insert(0, str(FROZEN_GP_DIR))

import gp_atoms_v2 as gpa
from gp_atoms_v2 import compute_shared_scale_atoms

C_MAX_DEFAULT = math.log(4.0)  # Log-symmetric weight range [0.25, 4.0]
_LN2 = math.log(2.0)


def _inv_softplus(val: float) -> float:
    v = max(float(val), 1e-4)
    return math.log(math.expm1(v))


def _inv_sigmoid(p: float) -> float:
    p = float(np.clip(p, 1e-5, 1.0 - 1e-5))
    return math.log(p / (1.0 - p))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# Upgrade 1: Feasibility-Adaptive Budget Annealing Schedule s_tilde(t)
# ---------------------------------------------------------------------------
def compute_feasibility_anneal_state(
    Y_obs: np.ndarray,
    budget: int,
    n_sat: int = 4,
    step_now: int | None = None,
) -> dict[str, Any]:
    """Deterministically compute feasibility-saturation annealing progress s_tilde in [0, 1].

    - While n_feas(t) < n_sat (cold start OR hidden physical shift): s_tilde == 0.0 => lambda_ann == 1.0!
    - Once cumulative feasible count hits n_sat at 1-indexed step t_sat:
      s_tilde(t) = clip((t_now - t_sat) / max(budget - 1 - t_sat, 1), 0, 1),
      so s_tilde == 0 at saturation onset and reaches exact 1.0 at the final optimization step t_now = budget - 1!
    """
    Y_arr = np.asarray(Y_obs, dtype=np.float64).ravel()
    t_now = len(Y_arr) if step_now is None else int(step_now)
    n_sat_i = max(int(n_sat), 1)
    if len(Y_arr) == 0:
        return dict(n_feas=0, saturated=False, t_sat=None, s_tilde=0.0, rho_sat=0.0)

    cum_feas = np.cumsum(np.isfinite(Y_arr))
    n_feas = int(cum_feas[-1])
    rho_sat = min(float(n_feas) / float(n_sat_i), 1.0)
    if n_feas < n_sat_i:
        return dict(n_feas=n_feas, saturated=False, t_sat=None, s_tilde=0.0, rho_sat=rho_sat)

    t_sat = int(np.searchsorted(cum_feas, n_sat_i, side="left")) + 1  # 1-indexed first step reaching n_sat
    denom = max(int(budget) - 1 - t_sat, 1)
    s_tilde = float(np.clip((float(t_now) - float(t_sat)) / float(denom), 0.0, 1.0))
    return dict(n_feas=n_feas, saturated=True, t_sat=t_sat, s_tilde=s_tilde, rho_sat=1.0)


# ---------------------------------------------------------------------------
# Upgrade 2: Shift-Guarded Architecture-Agnostic piBO Kernel Design Prior
# ---------------------------------------------------------------------------
def retrieve_nearest_source_optima(
    tau_feat: np.ndarray,
    source_bank: list[dict[str, Any]] | None,
    m_nearest: int = 8,
    ell_tau: float | None = None,
) -> dict[str, Any]:
    """Retrieve top-m nearest training-set source optima and compute softmax task similarities."""
    if not source_bank:
        return dict(valid=False, U_src=np.zeros((0, 1)), weights=np.zeros(0), d_min_rms=float("inf"), task_ids=[])

    tf = np.asarray(tau_feat, dtype=np.float64).ravel()
    tau_dim = max(len(tf), 1)
    rows = []
    for idx, item in enumerate(source_bank):
        st = np.asarray(item["tau_feat"], dtype=np.float64).ravel()
        bu = np.clip(np.asarray(item["best_u"], dtype=np.float64).ravel(), 0.0, 1.0)
        dist = float(np.linalg.norm(tf - st))
        rows.append((dist, idx, bu, str(item.get("task_id", f"src_{idx}"))))
    rows.sort(key=lambda z: (z[0], z[1]))

    top = rows[: max(1, min(int(m_nearest), len(rows)))]
    dists = np.array([r[0] for r in top], dtype=np.float64)
    U_src = np.vstack([r[2] for r in top])
    tids = [r[3] for r in top]

    # Scale-invariant lengthscale ell_tau across 5D / 6D task spaces
    if ell_tau is None or ell_tau <= 0.0:
        ell = max(float(np.median(dists)), 0.35 * math.sqrt(tau_dim / 5.0), 0.25)
    else:
        ell = float(ell_tau)
    logits = -(dists * dists) / (2.0 * ell * ell)
    logits = logits - float(np.max(logits))
    w = np.exp(logits)
    w = w / max(float(np.sum(w)), 1e-12)
    d_min_rms = float(dists[0]) / math.sqrt(float(tau_dim))
    return dict(valid=True, U_src=U_src, weights=w, dists=dists, d_min_rms=d_min_rms, task_ids=tids)


def compute_kernel_design_prior(
    menu: np.ndarray,
    tau_feat: np.ndarray,
    source_bank: list[dict[str, Any]] | None,
    m_nearest: int = 8,
    sigma_x: float = 0.18,
    ell_tau: float | None = None,
) -> dict[str, Any]:
    """Dimension-invariant piBO log-mixture kernel design prior Phi_prior(x | tau) standardized over menu.

    Phi_prior(x | tau) = log( sum_{j in N_m(tau)} w_j(tau) * exp(-||x - u_j*||^2 / (2 * sigma_x^2 * d)) + 1e-12 )
    Zero extra neural network parameters; identical formula for d=6, 10, 12, 17, 19.
    """
    C = np.atleast_2d(np.asarray(menu, dtype=np.float64))
    M, d = C.shape
    ret = retrieve_nearest_source_optima(tau_feat, source_bank, m_nearest=m_nearest, ell_tau=ell_tau)
    if not ret["valid"] or M == 0:
        return dict(
            valid=False,
            phi_prior_raw=np.zeros(M, dtype=np.float64),
            phi_prior_std=np.zeros(M, dtype=np.float64),
            retrieval=ret,
        )

    U_src = ret["U_src"]
    w = ret["weights"]
    sq_d = cdist(C, U_src, metric="sqeuclidean") / max(float(d), 1.0)  # mean squared coord diff in [0, 1]
    sig2 = max(float(sigma_x), 1e-3) ** 2
    # Log-sum-exp with floor 1e-12 for strict numerical stability
    log_terms = np.log(np.maximum(w[None, :], 1e-15)) - sq_d / (2.0 * sig2)
    m_max = np.max(log_terms, axis=1, keepdims=True)
    # Mix with 1e-12 floor safely in log domain
    log_floor = math.log(1e-12)
    m_all = np.maximum(m_max[:, 0], log_floor)
    sum_exp = np.sum(np.exp(log_terms - m_all[:, None]), axis=1) + np.exp(log_floor - m_all)
    phi_raw = m_all + np.log(np.maximum(sum_exp, 1e-30))

    std_p = float(np.std(phi_raw))
    if std_p > 1e-8:
        phi_std = (phi_raw - float(np.mean(phi_raw))) / std_p
    else:
        phi_std = np.zeros(M, dtype=np.float64)
    return dict(valid=True, phi_prior_raw=phi_raw, phi_prior_std=phi_std, retrieval=ret)


def compute_shift_guard_eta(
    U_obs: np.ndarray,
    Y_obs: np.ndarray,
    V_obs: np.ndarray,
    tau_feat: np.ndarray,
    source_bank: list[dict[str, Any]] | None,
    m_nearest: int = 8,
    r0_rms: float = 0.28,
    d_dist_start: float = 0.45,
    d_dist_scale: float = 0.55,
    retrieval: dict[str, Any] | None = None,
) -> dict[str, float]:
    """Online shift-protection gate eta_prior(D_t) = eta_dist(tau) * eta_emp(D_t) in [0, 1].

    Automatically suppresses mismatched source priors under:
      1. Far-OOD task extrapolation (via smooth task-distance attenuation eta_dist);
      2. Hidden physical/environmental shifts where observations inside the prior support region
         are infeasible and fail to outperform global exploration (eta_emp -> 0).
    """
    ret = retrieval if retrieval is not None else retrieve_nearest_source_optima(tau_feat, source_bank, m_nearest=m_nearest)
    if not ret["valid"]:
        return dict(eta_prior=0.0, eta_dist=0.0, eta_emp=0.0, n_pri=0, n_pri_feas=0, d_min_rms=float("inf"))

    # 1. Task-distance OOD attenuation
    d_rms = float(ret["d_min_rms"])
    if d_rms <= d_dist_start:
        eta_dist = 1.0
    else:
        z = (d_rms - d_dist_start) / max(d_dist_scale, 1e-4)
        eta_dist = float(math.exp(-(z * z)))

    # 2. Empirical support-region feasibility & violation shift check
    U_a = np.atleast_2d(np.asarray(U_obs, dtype=np.float64))
    Y_a = np.asarray(Y_obs, dtype=np.float64).ravel()
    V_a = np.asarray(V_obs, dtype=np.float64).ravel()
    if len(Y_a) == 0:
        return dict(eta_prior=eta_dist, eta_dist=eta_dist, eta_emp=1.0, n_pri=0, n_pri_feas=0, d_min_rms=d_rms)

    d = U_a.shape[1]
    U_src = ret["U_src"]
    r_obs = np.sqrt(np.min(cdist(U_a, U_src, metric="sqeuclidean"), axis=1) / max(float(d), 1.0))
    in_pri = r_obs <= float(r0_rms)
    n_pri = int(np.sum(in_pri))
    if n_pri == 0:
        return dict(eta_prior=eta_dist, eta_dist=eta_dist, eta_emp=1.0, n_pri=0, n_pri_feas=0, d_min_rms=d_rms)

    feas_all = np.isfinite(Y_a)
    n_pri_feas = int(np.sum(feas_all & in_pri))
    n_out_feas = int(np.sum(feas_all & (~in_pri)))

    if n_pri_feas > 0:
        f_pri = float(n_pri_feas) / float(n_pri)
        # Prior region is empirically feasible -> preserve prior (scaled mildly by hit quality)
        eta_emp = float(np.clip(0.55 + 0.45 * min(f_pri / 0.5, 1.0), 0.55, 1.0))
    else:
        # ZERO feasible observations in the prior support region!
        if n_out_feas > 0:
            # Global exploration ALREADY found feasible designs while prior region failed -> strong shift!
            eta_emp = float(math.exp(-1.5 * float(n_pri)))
        else:
            v_pri = V_a[in_pri & np.isfinite(V_a)]
            v_out = V_a[(~in_pri) & np.isfinite(V_a)]
            if len(v_pri) > 0 and len(v_out) > 0:
                min_vp = float(np.min(v_pri))
                min_vo = float(np.min(v_out))
                if min_vp >= 0.98 * min_vo:
                    # Prior region isn't even improving violation vs global exploration -> suppress rapidly!
                    eta_emp = float(math.exp(-1.2 * float(n_pri)))
                else:
                    # Prior region is strictly lowering violation -> gentle attenuation while probing
                    eta_emp = float(math.exp(-0.25 * float(n_pri)))
            elif len(v_pri) > 0:
                eta_emp = float(math.exp(-0.8 * float(n_pri)))
            else:
                eta_emp = float(math.exp(-1.5 * float(n_pri)))

    eta_prior = float(np.clip(eta_dist * eta_emp, 0.0, 1.0))
    return dict(
        eta_prior=eta_prior,
        eta_dist=eta_dist,
        eta_emp=eta_emp,
        n_pri=n_pri,
        n_pri_feas=n_pri_feas,
        d_min_rms=d_rms,
    )


# ---------------------------------------------------------------------------
# Unified MSCA Module (Exact Dual Degeneration + All Ablation Switches)
# ---------------------------------------------------------------------------
class MSCAUnifiedModule(nn.Module):
    """Unified MSCA: Physics FiLM + Multi-Constraint Log-Symmetric Modulation + 8D CAVIA/iMAML/MAML++
    + Feasibility-Adaptive Budget Annealing lambda_ann(t) + Shift-Guarded piBO Kernel Prior Phi_prior.

    Dual Exact Degeneration Theorems:
      1. At initialization theta_0 (W_head=0, raw_w_prior=0) & phi=0: delta_raw == 0, w_prior == 0 =>
         log-atom combination matches LogCEI exactly (even under extreme OOD tau_tilde).
      2. For ANY trained weights theta & ANY phi, once feasible-saturated & t -> B (s_tilde -> 1):
         lambda_ann(t) == 0 => delta_eff == 0, w_exp == 0, prior_term == 0 => alpha_MSCA == alpha_LogCEI EXACTLY!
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
        task_mode: str = "normal",
        constraint_mode: str = "four_class",
        tau_dropout: float = 0.20,
        tau_noise_std: float = 0.05,
        use_anneal: bool = True,
        n_sat: int = 4,
        init_p_ann: float = 1.5,
        fixed_p_ann: float | None = None,
        use_kernel_prior: bool = True,
        init_w_prior: float = 0.0,
        w_prior_max: float = 1.5,
        use_shift_guard: bool = True,
    ):
        super().__init__()
        if task_mode not in ("normal", "constant", "shuffled"):
            raise ValueError(f"Unknown task_mode: {task_mode}")
        if constraint_mode not in ("four_class", "scalar_feas", "equal_group"):
            raise ValueError(f"Unknown constraint_mode: {constraint_mode}")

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
        self.n_out = 3 + self.n_constraints

        self.use_anneal = bool(use_anneal)
        self.n_sat = max(int(n_sat), 1)
        self.fixed_p_ann = None if fixed_p_ann is None else float(fixed_p_ann)
        self.use_kernel_prior = bool(use_kernel_prior)
        self.w_prior_max = float(w_prior_max)
        self.use_shift_guard = bool(use_shift_guard)

        # Physics task encoder: tilde_tau -> z_tau in R^16
        self.task_enc = nn.Sequential(
            nn.Linear(self.tau_dim, 32),
            nn.SiLU(),
            nn.Linear(32, self.z_dim),
            nn.SiLU(),
        )

        # Backbone layers (LayerNorm without affine stabilizes pre-FiLM scale)
        in_dim = (self.s_glob_dim + self.phi_dim) if self.use_film else (self.s_glob_dim + self.phi_dim + self.z_dim)
        self.fc1 = nn.Linear(in_dim, self.hidden_dim)
        self.ln1 = nn.LayerNorm(self.hidden_dim, elementwise_affine=False)
        self.fc2 = nn.Linear(self.hidden_dim, self.hidden_dim)
        self.ln2 = nn.LayerNorm(self.hidden_dim, elementwise_affine=False)

        if self.use_film:
            self.film1_gamma = nn.Linear(self.z_dim, self.hidden_dim)
            self.film1_beta = nn.Linear(self.z_dim, self.hidden_dim)
            self.film2_gamma = nn.Linear(self.z_dim, self.hidden_dim)
            self.film2_beta = nn.Linear(self.z_dim, self.hidden_dim)

        self.w_head = nn.Linear(self.hidden_dim, self.n_out)
        self.u_skip = nn.Linear(self.phi_dim, self.n_out, bias=False)

        # Learnable MAML++ per-step inner learning rates
        self.raw_alphas = nn.Parameter(
            torch.full((self.max_k,), _inv_softplus(init_alpha), dtype=torch.float32)
        )

        # Single learnable scalar for annealing exponent: p_ann = 0.5 + 2.5 * sigmoid(raw_p_ann) in (0.5, 3.0)
        p_sig = (float(np.clip(init_p_ann, 0.55, 2.95)) - 0.5) / 2.5
        self.raw_p_ann = nn.Parameter(torch.tensor(_inv_sigmoid(p_sig), dtype=torch.float32))

        # Single learnable scalar for piBO kernel prior weight in [0, w_prior_max]
        # Exact zero at raw_w_prior == 0.0 WITH strictly positive derivative (+0.75 at 0.0)!
        if init_w_prior <= 0.0:
            r_wp = 0.0
        else:
            frac = float(np.clip(init_w_prior / max(self.w_prior_max, 1e-6), 1e-5, 0.999))
            arg = math.atanh(frac) + _LN2
            r_wp = math.log(max(math.expm1(arg), 1e-6))
        self.raw_w_prior = nn.Parameter(torch.tensor(r_wp, dtype=torch.float32))

        self._init_weights()

    def _init_weights(self) -> None:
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
        nn.init.zeros_(self.w_head.weight)
        nn.init.zeros_(self.w_head.bias)
        nn.init.orthogonal_(self.u_skip.weight, gain=0.50)

    def n_params(self) -> int:
        return sum(p.numel() for p in self.parameters())

    def get_alphas(self, k_steps: int) -> torch.Tensor:
        return F.softplus(self.raw_alphas[: int(k_steps)])

    def get_p_ann(self) -> torch.Tensor:
        if self.fixed_p_ann is not None:
            return torch.tensor(self.fixed_p_ann, device=self.raw_p_ann.device, dtype=self.raw_p_ann.dtype)
        return 0.5 + 2.5 * torch.sigmoid(self.raw_p_ann)

    def get_w_prior(self) -> torch.Tensor:
        if not self.use_kernel_prior:
            return torch.zeros((), device=self.raw_w_prior.device, dtype=self.raw_w_prior.dtype)
        # Smooth exact-zero mapping: f(0) == 0.0 AND f'(0+) == 0.5 * w_prior_max > 0!
        shifted = F.softplus(self.raw_w_prior) - _LN2
        pos = torch.where(self.raw_w_prior >= 0.0, shifted, torch.zeros_like(shifted))
        return self.w_prior_max * torch.tanh(pos)

    def compute_lambda_ann(self, s_tilde: float | torch.Tensor) -> torch.Tensor:
        dev = self.raw_p_ann.device
        dt = self.raw_p_ann.dtype
        if not self.use_anneal:
            return torch.ones((), device=dev, dtype=dt)
        st = torch.as_tensor(s_tilde, device=dev, dtype=dt).clamp(0.0, 1.0)
        p_ann = self.get_p_ann()
        # Exact 1.0 at st==0 (avoid 0^p grad NaN) and exact 0.0 at st==1!
        if float(st.detach().item()) <= 1e-12:
            return torch.ones((), device=dev, dtype=dt)
        if float(st.detach().item()) >= 1.0 - 1e-12:
            return torch.zeros((), device=dev, dtype=dt)
        return (1.0 - torch.pow(st, p_ann)).clamp(0.0, 1.0)

    def zero_phi(self, device=None, dtype=None) -> torch.Tensor:
        p0 = self.w_head.weight
        return torch.zeros(self.phi_dim, device=device or p0.device, dtype=dtype or p0.dtype)

    def _prepare_tau(self, tau_feat: torch.Tensor, apply_reg: bool = False) -> torch.Tensor:
        if self.task_mode == "constant":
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
        phi: torch.Tensor | None = None,
        s_tilde: float = 0.0,
        apply_tau_reg: bool = False,
    ):
        """Map (tilde_tau, s_glob, phi, s_tilde) -> (weights [3+K_c], delta_eff [3+K_c], delta_raw, lam_ann)."""
        if phi is None:
            phi = self.zero_phi(device=s_glob.device, dtype=s_glob.dtype)
        t_in = self._prepare_tau(tau_feat, apply_reg=apply_tau_reg)
        z_tau = self.task_enc(t_in)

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

        delta_raw = self.w_head(h2) + self.u_skip(phi)
        lam_ann = self.compute_lambda_ann(s_tilde)
        delta_eff = lam_ann * delta_raw

        w_ei = torch.exp(self.c_max * torch.tanh(delta_eff[0]))
        w_exp = 1.5 * lam_ann * torch.sigmoid(delta_raw[1] - 4.0)
        w_evr = torch.exp(self.c_max * torch.tanh(delta_eff[2]))
        gammas = torch.exp(self.c_max * torch.tanh(delta_eff[3:]))
        if self.constraint_mode == "equal_group":
            # Keep full per-constraint state input s_glob[4:] intact; tie ONLY output gammas via geometric mean
            g_mean = torch.exp(torch.mean(torch.log(torch.clamp(gammas, min=1e-6))))
            gammas = g_mean.expand_as(gammas)
        weights = torch.cat([w_ei.unsqueeze(0), w_exp.unsqueeze(0), w_evr.unsqueeze(0), gammas], dim=0)
        return weights, delta_eff, delta_raw, lam_ann

    def score_from_atoms(
        self,
        atoms: dict[str, Any],
        tau_feat: np.ndarray,
        phi: torch.Tensor | None = None,
        s_tilde: float = 0.0,
        phi_prior_std: np.ndarray | None = None,
        eta_prior: float = 1.0,
        apply_tau_reg: bool = False,
    ):
        """Differentiably compute Unified MSCA explicit acquisition alpha(x | D_t, tau, phi)."""
        device = self.w_head.weight.device
        dtype = self.w_head.weight.dtype

        t_tau = torch.as_tensor(tau_feat, dtype=dtype, device=device).reshape(self.tau_dim)
        s_glob_np = atoms["s_glob"].copy()
        log_pof_std_np = atoms["log_pof_std"].copy()

        if self.constraint_mode == "scalar_feas":
            joint = np.sum(atoms["log_pof"], axis=1)
            joint_std = (joint - float(np.mean(joint))) / max(float(atoms["s_shared"]), 1e-6)
            log_pof_std_np = np.repeat((joint_std / float(self.n_constraints))[:, None], self.n_constraints, axis=1)
            infeas_rate = 1.0 - s_glob_np[2]
            s_glob_np[4:] = infeas_rate

        t_sglob = torch.as_tensor(s_glob_np, dtype=dtype, device=device).reshape(self.s_glob_dim)
        t_log_ei = torch.as_tensor(atoms["log_ei_std"], dtype=dtype, device=device)
        t_sig_f = torch.as_tensor(atoms["sig_f_std"], dtype=dtype, device=device)
        t_log_evr = torch.as_tensor(atoms["log_evr_std"], dtype=dtype, device=device)
        t_log_pof = torch.as_tensor(log_pof_std_np, dtype=dtype, device=device)

        weights, delta_eff, delta_raw, lam_ann = self.compute_weights(
            t_tau, t_sglob, phi=phi, s_tilde=s_tilde, apply_tau_reg=apply_tau_reg
        )
        w_ei, w_exp, w_evr = weights[0], weights[1], weights[2]
        gammas = weights[3:]

        i_feas = float(atoms["i_feas"])
        if i_feas > 0.5:
            obj_term = w_ei * t_log_ei + w_exp * t_sig_f
        else:
            obj_term = w_evr * t_log_evr

        cons_term = torch.matmul(t_log_pof, gammas)
        alpha = obj_term + cons_term

        eff_eta = float(eta_prior) if self.use_shift_guard else 1.0
        w_pri = self.get_w_prior()
        w_pri_eff = lam_ann * eff_eta * w_pri
        if self.use_kernel_prior and phi_prior_std is not None:
            t_prior = torch.as_tensor(phi_prior_std, dtype=dtype, device=device)
            alpha = alpha + w_pri_eff * t_prior

        aux = dict(
            delta_raw=delta_raw,
            delta_eff=delta_eff,
            lam_ann=lam_ann,
            w_prior=w_pri,
            w_prior_eff=w_pri_eff,
            p_ann=self.get_p_ann(),
        )
        return alpha, weights, delta_eff, aux


# ---------------------------------------------------------------------------
# Held-Out Utility, Prefix Replay, 2nd-Order CAVIA/iMAML/MAML++ & LOO Rollback
# ---------------------------------------------------------------------------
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
    tau_feat: np.ndarray | None = None,
    source_bank: list[dict[str, Any]] | None = None,
    n_sat: int = 4,
    sigma_x: float = 0.18,
    m_nearest: int = 8,
):
    """Build zero-leakage prefix replay ranking episodes strictly inside paid prefix D_m."""
    m = len(U_obs)
    if m < 4:
        return ([], []) if for_validation_split else []
    rng = np.random.default_rng(int(seed))

    ret_src = (
        retrieve_nearest_source_optima(tau_feat, source_bank, m_nearest=m_nearest)
        if (tau_feat is not None and source_bank) else None
    )

    def make_ep(ctx_idx, held_idx):
        atoms = compute_shared_scale_atoms(
            U_obs[ctx_idx], Y_obs[ctx_idx], G_obs[ctx_idx], V_obs[ctx_idx],
            U_obs[held_idx], budget=budget, fit_hypers=fit_hypers,
        )
        u_star = compute_heldout_utility(Y_obs[ctx_idx], V_obs[ctx_idx], Y_obs[held_idx], V_obs[held_idx])
        ann = compute_feasibility_anneal_state(Y_obs[ctx_idx], budget=budget, n_sat=n_sat, step_now=len(ctx_idx))
        phi_pri_std = None
        eta_pri = 1.0
        if ret_src is not None and ret_src["valid"]:
            kp = compute_kernel_design_prior(
                U_obs[held_idx], tau_feat, source_bank, m_nearest=m_nearest, sigma_x=sigma_x
            )
            phi_pri_std = kp["phi_prior_std"]
            sg = compute_shift_guard_eta(
                U_obs[ctx_idx], Y_obs[ctx_idx], V_obs[ctx_idx], tau_feat, source_bank,
                m_nearest=m_nearest, retrieval=ret_src,
            )
            eta_pri = sg["eta_prior"]
        return dict(
            atoms=atoms,
            u_star=u_star,
            feas_q=np.isfinite(Y_obs[held_idx]),
            s_tilde=ann["s_tilde"],
            phi_prior_std=phi_pri_std,
            eta_prior=eta_pri,
        )

    if for_validation_split:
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
            for _ in range(min(n_train_splits, 4)):
                perm = rng.permutation(inner_idx)
                cut = max(2, min(n_in - 2, int(rng.integers(max(2, n_in // 3), max(3, n_in - 1)))))
                train_eps.append(make_ep(perm[:cut], perm[cut:]))
        else:
            train_eps.append(make_ep(inner_idx[: max(2, n_in - 1)], inner_idx[max(1, n_in - 1) :]))
        return train_eps, val_eps

    eps = []
    for frac in (0.45, 0.65, 0.80):
        cut = max(2, min(m - 2, int(round(m * frac))))
        if cut >= 2 and (m - cut) >= 2:
            eps.append(make_ep(np.arange(0, cut), np.arange(cut, m)))
    while len(eps) < n_train_splits:
        perm = rng.permutation(m)
        cut = max(2, min(m - 2, int(rng.integers(max(2, m // 3), max(3, m - 1)))))
        eps.append(make_ep(perm[:cut], perm[cut:]))
    return eps[:n_train_splits]


def listwise_ranking_loss(
    model: MSCAUnifiedModule,
    episodes: list[dict[str, Any]],
    tau_feat: np.ndarray,
    phi: torch.Tensor | None = None,
    tau_u: float = 0.45,
    tau_pi: float = 1.0,
    apply_tau_reg: bool = False,
    delta_reg: float = 0.03,
    exp_reg: float = 0.15,
) -> torch.Tensor:
    """ListNet cross-entropy between target softmax(u*/tau_u) and acquisition softmax(alpha/tau_pi)."""
    device = model.w_head.weight.device
    dtype = model.w_head.weight.dtype
    losses = []
    for ep in episodes:
        alpha, weights, delta_eff, aux = model.score_from_atoms(
            ep["atoms"],
            tau_feat,
            phi=phi,
            s_tilde=float(ep.get("s_tilde", 0.0)),
            phi_prior_std=ep.get("phi_prior_std"),
            eta_prior=float(ep.get("eta_prior", 1.0)),
            apply_tau_reg=apply_tau_reg,
        )
        u_t = torch.as_tensor(ep["u_star"], dtype=dtype, device=device)
        p_star = F.softmax(u_t / float(tau_u), dim=0)
        log_q = F.log_softmax(alpha / float(tau_pi), dim=0)
        ce = -torch.sum(p_star * log_q)
        reg = (
            float(delta_reg) * torch.mean(aux["delta_raw"] ** 2)
            + float(exp_reg) * (weights[1] ** 2)
        )
        losses.append(ce + reg)
    return torch.stack(losses).mean()


def inner_adapt_phi(
    model: MSCAUnifiedModule,
    support_eps: list[dict[str, Any]],
    tau_feat: np.ndarray,
    k_steps: int = 4,
    prox_lambda: float | None = None,
    second_order: bool = True,
    tau_u: float = 0.45,
    tau_pi: float = 1.0,
    apply_tau_reg: bool = False,
    max_grad_norm: float = 5.0,
):
    """Proximal CAVIA/iMAML/MAML++ inner loop updating ONLY low-dim phi in R^8 (theta 100% frozen!)."""
    lam = model.prox_lambda if prox_lambda is None else float(prox_lambda)
    phi = model.zero_phi().clone().detach().requires_grad_(True)
    if k_steps <= 0 or not support_eps:
        return phi, []

    alphas = model.get_alphas(k_steps)
    traj = []
    for step_idx in range(int(k_steps)):
        loss_sup = listwise_ranking_loss(
            model, support_eps, tau_feat, phi=phi,
            tau_u=tau_u, tau_pi=tau_pi, apply_tau_reg=apply_tau_reg,
            delta_reg=0.01, exp_reg=0.05,
        )
        loss_prox = loss_sup + 0.5 * lam * torch.sum(phi * phi)
        grad_phi = torch.autograd.grad(loss_prox, phi, create_graph=bool(second_order))[0]
        gnorm = torch.linalg.norm(grad_phi)
        clip_coef = torch.clamp(max_grad_norm / (gnorm + 1e-8), max=1.0)
        grad_phi = grad_phi * clip_coef
        phi = phi - alphas[step_idx] * grad_phi
        traj.append(phi)
    return phi, traj


def outer_meta_loss_task(
    model: MSCAUnifiedModule,
    support_eps: list[dict[str, Any]],
    query_eps: list[dict[str, Any]],
    tau_feat: np.ndarray,
    k_steps: int = 4,
    use_msl: bool = True,
    second_order: bool = True,
    tau_u: float = 0.45,
    tau_pi: float = 1.0,
    delta_reg: float = 0.03,
    exp_reg: float = 0.15,
    target_delta: np.ndarray | None = None,
    cl_weight: float = 0.0,
) -> torch.Tensor:
    """Exact 2nd-order outer meta-loss with MAML++ MSL weighting + optional calibrated distillation."""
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
        t_sg = torch.as_tensor(query_eps[0]["atoms"]["s_glob"], dtype=dt, device=dev).reshape(model.s_glob_dim)
        _, _, d0, _ = model.compute_weights(t_tau, t_sg, phi=model.zero_phi(), s_tilde=0.0, apply_tau_reg=True)
        cl_0 = F.mse_loss(d0, td)
        if phi_traj:
            K = len(phi_traj)
            w_steps = np.arange(1, K + 1, dtype=np.float64)
            w_steps = w_steps / np.sum(w_steps)
            cl_steps = []
            for i in range(K):
                _, _, di, _ = model.compute_weights(t_tau, t_sg, phi=phi_traj[i], s_tilde=0.0, apply_tau_reg=True)
                cl_steps.append(float(w_steps[i]) * F.mse_loss(di, td))
            cl_loss = 0.70 * torch.stack(cl_steps).sum() + 0.30 * cl_0
        else:
            cl_loss = cl_0
        total = total + float(cl_weight) * cl_loss
    return total


def adapt_phi_with_rollback(
    model: MSCAUnifiedModule,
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
    source_bank: list[dict[str, Any]] | None = None,
    sigma_x: float = 0.18,
    m_nearest: int = 8,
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
            adapted=False, reason="cold_start_or_frozen", t=t,
            val_before=None, val_after=None, phi_norm=0.0,
        )

    train_eps, val_eps = build_prefix_replay_splits(
        U_obs, Y_obs, G_obs, V_obs, budget=budget,
        seed=int(seed) + 31 * t, n_train_splits=6,
        for_validation_split=True, fit_hypers=fit_hypers,
        tau_feat=tau_feat, source_bank=source_bank if model.use_kernel_prior else None,
        n_sat=model.n_sat, sigma_x=sigma_x, m_nearest=m_nearest,
    )
    if not train_eps or not val_eps:
        return zero, dict(
            adapted=False, reason="insufficient_splits", t=t,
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
            adapted=False, reason=f"inner_error:{exc}", t=t,
            val_before=val_before, val_after=None, phi_norm=0.0,
        )

    phi_norm = float(torch.linalg.norm(phi_cand).item())
    if math.isfinite(val_after) and (val_after < val_before - rollback_tol):
        return phi_cand, dict(
            adapted=True, reason="accepted", t=t,
            val_before=val_before, val_after=val_after,
            val_delta=val_after - val_before, phi_norm=phi_norm,
        )
    return zero, dict(
        adapted=False, reason="rollback", t=t,
        val_before=val_before, val_after=val_after,
        val_delta=(val_after - val_before) if math.isfinite(val_after) else None,
        phi_norm=0.0,
    )


def save_unified_checkpoint(
    path: Path,
    step: int,
    model: MSCAUnifiedModule,
    config: dict[str, Any],
    extra: dict[str, Any] | None = None,
) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(
        schema="msca_unified_ckpt_v1",
        step=int(step),
        model=model.state_dict(),
        config=config,
        extra=extra or {},
    )
    tmp = path.with_suffix(path.suffix + ".tmp")
    torch.save(payload, tmp)
    tmp.replace(path)
    return sha256_file(path)


def load_unified_checkpoint(path: Path) -> tuple[MSCAUnifiedModule, dict[str, Any], str]:
    path = Path(path)
    sha = sha256_file(path)
    ck = torch.load(path, map_location="cpu", weights_only=False)
    cfg = dict(ck["config"])
    model = MSCAUnifiedModule(
        tau_dim=int(cfg["tau_dim"]),
        n_constraints=int(cfg["n_constraints"]),
        phi_dim=int(cfg.get("phi_dim", 8)),
        z_dim=int(cfg.get("z_dim", 16)),
        hidden_dim=int(cfg.get("hidden_dim", 48)),
        max_k=int(cfg.get("max_k", 5)),
        prox_lambda=float(cfg.get("prox_lambda", 0.05)),
        use_film=bool(cfg.get("use_film", True)),
        task_mode=str(cfg.get("task_mode", "normal")),
        constraint_mode=str(cfg.get("constraint_mode", "four_class")),
        tau_dropout=0.0,
        tau_noise_std=0.0,
        use_anneal=bool(cfg.get("use_anneal", True)),
        n_sat=int(cfg.get("n_sat", 4)),
        init_p_ann=float(cfg.get("init_p_ann", 1.5)),
        fixed_p_ann=cfg.get("fixed_p_ann"),
        use_kernel_prior=bool(cfg.get("use_kernel_prior", True)),
        w_prior_max=float(cfg.get("w_prior_max", 1.5)),
        use_shift_guard=bool(cfg.get("use_shift_guard", True)),
    )
    model.load_state_dict(ck["model"])
    model.eval()
    return model, cfg, sha
