# -*- coding: utf-8 -*-
"""Unified MSCA Deployment Policies: Cold-Start `MSCAUnifiedPolicy` & Orthogonal Shift-Guarded `WarmStartMSCAPolicy`.

Works byte-identically across arbitrary dimensions d in {6, 10, 12, 17, 19} and K_c in {4, 5},
supporting optional L0 feasibility filter callbacks (for 19D equal-area Concorde) and full
telemetry traces (lambda_ann, eta_prior, w_prior_eff, gamma_1..K_c, ||phi||_2, flips, warm_aborted).
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import math
from typing import Any, Callable

import numpy as np
from scipy.spatial.distance import cdist
import torch

from msca_core import (
    MSCAUnifiedModule,
    adapt_phi_with_rollback,
    build_prefix_replay_splits,
    compute_feasibility_anneal_state,
    compute_kernel_design_prior,
    compute_shared_scale_atoms,
    compute_shift_guard_eta,
    inner_adapt_phi,
)


class MSCAUnifiedPolicy:
    """Cold-start Unified MSCA policy (supports Frozen K=0, Adapted K=4, and all 6 component ablations)."""

    def __init__(
        self,
        model: MSCAUnifiedModule,
        source_bank: list[dict[str, Any]] | None = None,
        k_steps: int = 4,
        use_rollback: bool = True,
        min_obs_adapt: int = 6,
        rollback_tol: float = 5e-4,
        fit_hypers: bool = True,
        adapt_fit_hypers: bool = False,
        sigma_x: float = 0.18,
        m_nearest: int = 8,
        seed: int = 0,
        log_weights: bool = False,
        shuffled_tau_override: np.ndarray | None = None,
    ):
        self.model = model
        self.source_bank = list(source_bank) if source_bank is not None else None
        self.k_steps = int(k_steps)
        self.use_rollback = bool(use_rollback)
        self.min_obs_adapt = int(min_obs_adapt)
        self.rollback_tol = float(rollback_tol)
        self.fit_hypers = bool(fit_hypers)
        self.adapt_fit_hypers = bool(adapt_fit_hypers)
        self.sigma_x = float(sigma_x)
        self.m_nearest = int(m_nearest)
        self.seed = int(seed)
        self.log_weights = bool(log_weights)
        self.shuffled_tau_override = shuffled_tau_override
        self.weight_trace: list[dict[str, Any]] = []

    def select(
        self,
        U_obs: np.ndarray,
        Y_obs: np.ndarray,
        G_obs: np.ndarray,
        V_obs: np.ndarray,
        menu: np.ndarray,
        tau_feat: np.ndarray,
        step: int,
        budget: int,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        eff_tau = self.shuffled_tau_override if self.shuffled_tau_override is not None else tau_feat
        atoms = compute_shared_scale_atoms(
            U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers,
        )
        ann = compute_feasibility_anneal_state(Y_obs, budget=budget, n_sat=self.model.n_sat, step_now=len(U_obs))
        s_tilde = float(ann["s_tilde"])

        phi_prior_std = None
        eta_info = dict(eta_prior=0.0, eta_dist=0.0, eta_emp=0.0, n_pri=0, n_pri_feas=0, d_min_rms=float("inf"))
        if self.model.use_kernel_prior and self.source_bank:
            kp = compute_kernel_design_prior(
                menu, eff_tau, self.source_bank, m_nearest=self.m_nearest, sigma_x=self.sigma_x
            )
            if kp["valid"]:
                phi_prior_std = kp["phi_prior_std"]
                eta_info = compute_shift_guard_eta(
                    U_obs, Y_obs, V_obs, eff_tau, self.source_bank,
                    m_nearest=self.m_nearest, retrieval=kp["retrieval"],
                )

        self.model.eval()
        zero_phi = self.model.zero_phi().detach()
        with torch.no_grad():
            a_frz, w_frz, _, aux_frz = self.model.score_from_atoms(
                atoms, eff_tau, phi=zero_phi, s_tilde=s_tilde,
                phi_prior_std=phi_prior_std, eta_prior=eta_info["eta_prior"], apply_tau_reg=False,
            )
            idx_frz = int(torch.argmax(a_frz).item())

        if self.k_steps > 0 and len(U_obs) >= self.min_obs_adapt and float(aux_frz["lam_ann"].item()) > 1e-6:
            if self.use_rollback:
                phi_act, adapt_info = adapt_phi_with_rollback(
                    self.model, U_obs, Y_obs, G_obs, V_obs, eff_tau,
                    budget=budget, k_steps=self.k_steps, seed=self.seed,
                    min_obs=self.min_obs_adapt, rollback_tol=self.rollback_tol,
                    fit_hypers=self.adapt_fit_hypers,
                    source_bank=self.source_bank if self.model.use_kernel_prior else None,
                    sigma_x=self.sigma_x, m_nearest=self.m_nearest,
                )
            else:
                eps = build_prefix_replay_splits(
                    U_obs, Y_obs, G_obs, V_obs, budget=budget,
                    seed=self.seed + 31 * len(U_obs), n_train_splits=6,
                    for_validation_split=False, fit_hypers=self.adapt_fit_hypers,
                    tau_feat=eff_tau,
                    source_bank=self.source_bank if self.model.use_kernel_prior else None,
                    n_sat=self.model.n_sat, sigma_x=self.sigma_x, m_nearest=self.m_nearest,
                )
                phi_c, _ = inner_adapt_phi(
                    self.model, eps, eff_tau, k_steps=self.k_steps,
                    second_order=False, apply_tau_reg=False,
                )
                phi_act = phi_c.detach()
                adapt_info = dict(adapted=True, reason="no_rollback", phi_norm=float(torch.linalg.norm(phi_act).item()))
        else:
            phi_act = zero_phi
            reason = "annealed_to_logcei" if float(aux_frz["lam_ann"].item()) <= 1e-6 else "frozen_or_cold_start"
            adapt_info = dict(adapted=False, reason=reason, phi_norm=0.0)

        with torch.no_grad():
            a_act, w_act, _, aux_act = self.model.score_from_atoms(
                atoms, eff_tau, phi=phi_act, s_tilde=s_tilde,
                phi_prior_std=phi_prior_std, eta_prior=eta_info["eta_prior"], apply_tau_reg=False,
            )
            idx = int(torch.argmax(a_act).item())

        flipped = bool(idx != idx_frz)
        trace_row = dict(
            step=int(step),
            n_obs=int(len(U_obs)),
            n_feas=int(ann["n_feas"]),
            t_sat=ann["t_sat"],
            s_tilde=round(s_tilde, 4),
            lambda_ann=round(float(aux_act["lam_ann"].item()), 4),
            eta_prior=round(float(eta_info["eta_prior"]), 4),
            eta_dist=round(float(eta_info["eta_dist"]), 4),
            eta_emp=round(float(eta_info["eta_emp"]), 4),
            w_prior_eff=round(float(aux_act["w_prior_eff"].item()), 4),
            i_feas=float(atoms["i_feas"]),
            a_viol=[round(float(x), 4) for x in atoms["s_glob"][4:]],
            w_frozen=[round(float(x), 4) for x in w_frz.detach().cpu().numpy()],
            w_active=[round(float(x), 4) for x in w_act.detach().cpu().numpy()],
            adapted=bool(adapt_info["adapted"]),
            flipped=flipped,
            phi_norm=round(float(adapt_info.get("phi_norm", 0.0)), 4),
        )
        if self.log_weights:
            self.weight_trace.append(trace_row)

        return menu[idx], dict(
            phase="msca_unified",
            selected_idx=idx,
            frozen_idx=idx_frz,
            flipped=flipped,
            adapt_info=adapt_info,
            lambda_ann=trace_row["lambda_ann"],
            eta_prior=trace_row["eta_prior"],
            w_prior_eff=trace_row["w_prior_eff"],
            weights_active=trace_row["w_active"],
            weights_frozen=trace_row["w_frozen"],
            phi_norm=trace_row["phi_norm"],
        )


class WarmStartMSCAPolicy:
    """Orthogonal Shift-Guarded Warm-Start + Unified MSCA (strictly billed inside budget B, zero free evals).

    Protocol (Issue #39 Section 1.1 item 5):
      1. Retrieves Top-k (k=3) nearest training source optima u_1*, u_2*, u_3* (exact same Euclidean rule as WarmStart_CEI,
         with optional L0 filter callback for 19D equal-area Concorde).
      2. Evaluates u_1* first (counted inside budget B).
      3. Shift-Guarded Early Abort: before evaluating u_2* or u_3*, inspects all already-evaluated warm-start points
         against the initial prefix D_{n_0}:
           - If ALL already-evaluated warm-start points are INFEASIBLE AND
             (either D_{n_0} already contains a feasible point OR min_{w in W_done} V(w) >= min_{x in D_{n_0}} V(x)),
             immediately aborts remaining warm-start evaluations to prevent wasting CFD/RCAIDE budget under hidden shifts
             or severe OOD, and hands control to Unified MSCA (lambda_ann=1, eta_prior -> 0, CAVIA active)!
      4. 100% stateless & deterministic from (U_obs, Y_obs, V_obs) -> bitwise identical on checkpoint resume!
    """

    def __init__(
        self,
        model: MSCAUnifiedModule,
        source_bank: list[dict[str, Any]],
        top_k: int = 3,
        n_init: int = 6,
        use_shift_abort: bool = True,
        l0_valid_fn: Callable[[np.ndarray], bool] | None = None,
        **msca_kwargs,
    ):
        self.source_bank = list(source_bank)
        self.top_k = int(top_k)
        self.n_init = int(n_init)
        self.use_shift_abort = bool(use_shift_abort)
        self.l0_valid_fn = l0_valid_fn
        self.inner_policy = MSCAUnifiedPolicy(model=model, source_bank=self.source_bank, **msca_kwargs)

    @property
    def weight_trace(self) -> list[dict[str, Any]]:
        return self.inner_policy.weight_trace

    def retrieve_warm_designs(self, tau_feat: np.ndarray) -> list[tuple[np.ndarray, str, float]]:
        if not self.source_bank or self.top_k <= 0:
            return []
        tf = np.asarray(tau_feat, dtype=np.float64).ravel()
        scored = []
        for idx, item in enumerate(self.source_bank):
            s_tau = np.asarray(item["tau_feat"], dtype=np.float64).ravel()
            d = float(np.linalg.norm(tf - s_tau))
            u = np.clip(np.asarray(item["best_u"], dtype=np.float64).ravel(), 0.0, 1.0)
            scored.append((d, idx, u, str(item.get("task_id", f"src_{idx}"))))
        scored.sort(key=lambda z: (z[0], z[1]))
        chosen = []
        for d, _, u, tid in scored:
            if len(chosen) >= self.top_k:
                break
            if self.l0_valid_fn is not None and not self.l0_valid_fn(u):
                continue
            if all(float(np.linalg.norm(u - prev[0])) > 1e-6 for prev in chosen):
                chosen.append((u, tid, d))
        return chosen

    def _should_abort_warmstart(
        self,
        warm_list: list[tuple[np.ndarray, str, float]],
        U_obs: np.ndarray,
        Y_obs: np.ndarray,
        V_obs: np.ndarray,
    ) -> tuple[bool, dict[str, Any]]:
        """Stateless check whether already-evaluated warm-start points triggered shift-guarded early abort."""
        if not self.use_shift_abort or len(U_obs) <= self.n_init:
            return False, dict(n_ws_done=0, aborted=False)

        # Match which warm-start designs have already been evaluated after the initial prefix
        ws_obs_indices = []
        for u_ws, _, _ in warm_list:
            dists = cdist(u_ws.reshape(1, -1), U_obs)[0]
            hit = np.where(dists <= 1e-6)[0]
            if len(hit) > 0:
                ws_obs_indices.append(int(hit[0]))

        if not ws_obs_indices:
            return False, dict(n_ws_done=0, aborted=False)

        n0 = min(self.n_init, len(U_obs))
        Y_init = Y_obs[:n0]
        V_init = V_obs[:n0]
        Y_ws = Y_obs[ws_obs_indices]
        V_ws = V_obs[ws_obs_indices]

        ws_any_feas = bool(np.any(np.isfinite(Y_ws)))
        if ws_any_feas:
            return False, dict(n_ws_done=len(ws_obs_indices), aborted=False, reason="ws_feasible")

        # All evaluated warm-start points are infeasible!
        init_any_feas = bool(np.any(np.isfinite(Y_init)))
        if init_any_feas:
            return True, dict(
                n_ws_done=len(ws_obs_indices), aborted=True, reason="ws_infeas_while_init_feas"
            )

        v_init_fin = V_init[np.isfinite(V_init)]
        v_ws_fin = V_ws[np.isfinite(V_ws)]
        min_v_init = float(np.min(v_init_fin)) if len(v_init_fin) > 0 else float("inf")
        min_v_ws = float(np.min(v_ws_fin)) if len(v_ws_fin) > 0 else float("inf")
        if min_v_ws >= min_v_init - 1e-9:
            return True, dict(
                n_ws_done=len(ws_obs_indices), aborted=True,
                reason="ws_viol_not_better_than_init",
                min_v_ws=round(min_v_ws, 5), min_v_init=round(min_v_init, 5),
            )
        return False, dict(
            n_ws_done=len(ws_obs_indices), aborted=False,
            reason="ws_reduced_violation",
            min_v_ws=round(min_v_ws, 5), min_v_init=round(min_v_init, 5),
        )

    def select(
        self,
        U_obs: np.ndarray,
        Y_obs: np.ndarray,
        G_obs: np.ndarray,
        V_obs: np.ndarray,
        menu: np.ndarray,
        tau_feat: np.ndarray,
        step: int,
        budget: int,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        U_obs = np.asarray(U_obs, dtype=np.float64)
        Y_obs = np.asarray(Y_obs, dtype=np.float64)
        V_obs = np.asarray(V_obs, dtype=np.float64)

        warm_list = self.retrieve_warm_designs(tau_feat)
        aborted, abort_info = self._should_abort_warmstart(warm_list, U_obs, Y_obs, V_obs)

        if not aborted:
            for rank_i, (u_ws, src_tid, dist) in enumerate(warm_list):
                if len(U_obs) == 0 or float(np.min(cdist(u_ws.reshape(1, -1), U_obs))) > 1e-6:
                    return u_ws.copy(), dict(
                        phase="warm_start",
                        warm_rank=rank_i + 1,
                        source_task=src_tid,
                        task_dist=round(dist, 4),
                        warm_abort_info=abort_info,
                    )

        u_next, info = self.inner_policy.select(U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget)
        info["warm_abort_info"] = abort_info
        return u_next, info
