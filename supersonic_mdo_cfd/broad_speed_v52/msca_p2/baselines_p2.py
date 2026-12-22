"""Task 2.3: All 7 official equal-budget algorithms + controlled ablation wrappers.

7 Official Arms (Issue #33 Task 2.3 A):
  1. Random_Sobol       : Space-filling uniform lower bound on CandidateMenu18D
  2. DE_Constrained     : Feasibility-first Differential Evolution (DE/current-to-best/1/bin)
  3. TuRBO_Constrained  : 18D Constrained Trust-Region BO (SCBO / Thompson Sampling)
  4. Standard_cEI       : Single-task analytical Two-Stage Constrained EI
  5. RGPE_Transfer_cEI  : Ranking-Weighted GP Ensemble (Feurer et al. 2018) + analytical cEI
  6. Unconditioned_FSAF : Native MAML acquisition without tau & without 4-class breakdown
  7. MSCA_v2_Adapted    : Full MSCA 2.0 (phi_phys(tau) + 4-class + budget annealing + MAML + LOO)

Additional Ablation Wrapper:
  - MSCA_HybridSwitch   : Hard two-stage switch from MSCA to exact Standard_cEI once feasible
                          region opens (step >= switch_step and n_feas >= switch_nfeas).
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import math
import time
from typing import Any

import numpy as np
from scipy.spatial.distance import cdist
import torch

from broad_speed_env import (
    DIM_18D,
    TLARTask,
    V52_DIR,
    _load_real_source_eval_records,
    evaluate_mission_tlar,
    project_legal_18d_u,
    x_to_u,
    VAR_NAMES_18D,
)
from gp_utils_p2 import (
    FastGP,
    compute_analytical_atoms,
    log_ei_min,
    log_pof_leq_zero,
    rank_normal_transform,
    safe_sobol_random,
)
from msca_v2_model import MSCAModuleV2, adapt_with_rollback, build_prefix_replay_splits, inner_adapt


class RandomSobolPolicy:
    """Arm 1: Uniform selection over the 18D legal CandidateMenu18D."""

    def __init__(self, seed: int = 0):
        self.rng = np.random.default_rng(int(seed) + 777)

    def select(self, U_obs, Y_obs, G4_obs, V_obs, menu, tau_phys, step, budget):
        t0 = time.perf_counter()
        idx = int(self.rng.integers(0, len(menu)))
        return menu[idx], dict(selected_idx=idx, decision_cpu_s=time.perf_counter() - t0)


class StandardCEIPolicy:
    """Arm 4: Single-task analytical Two-Stage Constrained EI."""

    def __init__(self, fit_hypers: bool = True):
        self.fit_hypers = bool(fit_hypers)

    def select(self, U_obs, Y_obs, G4_obs, V_obs, menu, tau_phys, step, budget):
        t0 = time.perf_counter()
        atoms = compute_analytical_atoms(
            U_obs, Y_obs, G4_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers
        )
        idx = int(np.argmax(atoms["cei_raw_score"]))
        mu_f_sel = float(atoms["mu_f"][idx])
        sig_f_sel = float(atoms["sig_f"][idx])
        mu_scale = max(float(np.std(atoms["mu_f"])), 1e-6)
        sig_scale = max(float(np.std(atoms["sig_f"])), 1e-6)
        exp_ratio = float(sig_f_sel / (sig_f_sel + max(-mu_f_sel, 0.0) + 1e-6)) if atoms["i_feas"] > 0.5 else 1.0
        return menu[idx], dict(
            selected_idx=idx,
            i_feas=atoms["i_feas"],
            explore_ratio=exp_ratio,
            mu_f_z=float((float(np.mean(atoms["mu_f"])) - mu_f_sel) / mu_scale),
            sig_f_z=float((sig_f_sel - float(np.mean(atoms["sig_f"]))) / sig_scale),
            decision_cpu_s=time.perf_counter() - t0,
        )


class TuRBOConstrainedPolicy:
    """Arm 3: 18D Constrained Trust-Region BO (SCBO / TuRBO-1 with Thompson Sampling)."""

    def __init__(self, dim: int = DIM_18D, seed: int = 0, fit_hypers: bool = True):
        self.dim = int(dim)
        self.rng = np.random.default_rng(int(seed) + 503)
        self.fit_hypers = bool(fit_hypers)
        self.length = 0.8
        self.length_min = 0.8 * (0.5 ** 5)
        self.length_max = 1.6
        self.succ_tol = 3
        self.fail_tol = 4
        self.succ_cnt = 0
        self.fail_cnt = 0
        self.last_best = None

    def _update_tr(self, Y_obs, V_obs):
        feas = np.isfinite(Y_obs)
        cur = (0, float(np.nanmin(Y_obs[feas]))) if np.any(feas) else (1, float(np.min(V_obs)))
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

    def select(self, U_obs, Y_obs, G4_obs, V_obs, menu, tau_phys, step, budget):
        t0 = time.perf_counter()
        self._update_tr(Y_obs, V_obs)
        feas = np.isfinite(Y_obs)
        if np.any(feas):
            f_idx = np.where(feas)[0]
            center = U_obs[int(f_idx[np.argmin(Y_obs[f_idx])])]
        else:
            center = U_obs[int(np.argmin(V_obs))]

        lb = np.clip(center - 0.5 * self.length, 0.0, 1.0)
        ub = np.clip(center + 0.5 * self.length, 0.0, 1.0)
        pert = lb + safe_sobol_random(self.dim, 256, int(self.rng.integers(0, 2**31 - 1))) * (ub - lb)
        prob_perturb = min(20.0 / self.dim, 1.0)
        mask = self.rng.random((256, self.dim)) < prob_perturb
        mask[np.arange(256), self.rng.integers(0, self.dim, size=256)] = True
        tr_cands = project_legal_18d_u(np.where(mask, pert, center[None, :]))
        d = np.min(cdist(tr_cands, U_obs), axis=1)
        valid = np.where(d > 1e-6)[0]
        if len(valid) >= 32:
            tr_cands = tr_cands[valid]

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
            best = int(f_idx[np.argmin(max_g[f_idx])])
        else:
            best = int(np.argmin(max_g))

        return project_legal_18d_u(tr_cands[best]), dict(
            tr_length=float(self.length),
            n_samp_feas=int(samp_feas.sum()),
            decision_cpu_s=time.perf_counter() - t0,
        )


class DEConstrainedRunner:
    """Arm 2: Feasibility-first Differential Evolution (DE/current-to-best/1/bin) on 18D."""

    def __init__(self, dim: int = DIM_18D, pop_size: int = 6, F: float = 0.6, CR: float = 0.8, seed: int = 0):
        self.dim = int(dim)
        self.pop_size = int(pop_size)
        self.F = float(F)
        self.CR = float(CR)
        self.rng = np.random.default_rng(int(seed) + 907)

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

    def run_episode(self, eval_fn, init_U, init_Y, init_G4, init_V, init_infos, budget: int):
        U_list = [u.copy() for u in init_U]
        Y_list = [float(y) for y in init_Y]
        G4_list = [g.copy() for g in init_G4]
        V_list = [float(v) for v in init_V]
        info_list = list(init_infos)
        step_meta = []

        n0 = len(init_U)
        npop = min(self.pop_size, n0)
        pop_U = init_U[:npop].copy()
        pop_Y = init_Y[:npop].copy()
        pop_V = init_V[:npop].copy()

        ptr = 0
        while len(U_list) < budget:
            t0 = time.perf_counter()
            i = ptr % npop
            ptr += 1
            # Current best in population
            best_i = 0
            for j in range(1, npop):
                if self._better(pop_Y[j], pop_V[j], pop_Y[best_i], pop_V[best_i]):
                    best_i = j
            others = [j for j in range(npop) if j != i]
            r1, r2 = self.rng.choice(others, size=2, replace=False)
            mutant = pop_U[i] + self.F * (pop_U[best_i] - pop_U[i]) + self.F * (pop_U[r1] - pop_U[r2])
            j_rand = int(self.rng.integers(0, self.dim))
            cross = self.rng.random(self.dim) < self.CR
            cross[j_rand] = True
            trial = np.where(cross, mutant, pop_U[i])
            # Reflect out-of-bounds before legal 18D projection
            trial = np.where(trial < 0.0, -trial, trial)
            trial = np.where(trial > 1.0, 2.0 - trial, trial)
            trial = project_legal_18d_u(trial)
            if float(np.min(cdist(trial[None, :], np.asarray(U_list)))) < 1e-6:
                trial = project_legal_18d_u(trial + self.rng.normal(0.0, 0.025, size=self.dim))
            dec_s = time.perf_counter() - t0

            y, g4, v, info = eval_fn(trial)
            U_list.append(trial)
            Y_list.append(y)
            G4_list.append(g4)
            V_list.append(v)
            info_list.append(info)
            step_meta.append(dict(decision_cpu_s=dec_s))
            if self._better(y, v, pop_Y[i], pop_V[i]):
                pop_U[i] = trial.copy()
                pop_Y[i] = y
                pop_V[i] = v

        return np.asarray(U_list), np.asarray(Y_list), np.asarray(G4_list), np.asarray(V_list), info_list, step_meta


# ---------------------------------------------------------------------------
# Arm 5: True RGPE (Ranking-Weighted GP Ensemble, Feurer et al. 2018) + cEI
# ---------------------------------------------------------------------------
class RGPEBaseBank:
    """Pre-fitted source-task Matérn-5/2 GPs built strictly on the 48 training tasks
    evaluated on the 157 real Phase 1 SU2 source designs (zero test task leakage).
    """

    def __init__(self, source_models: list[dict[str, Any]]):
        self.source_models = source_models

    @classmethod
    def build_from_train_tasks(
        cls,
        train_tasks: list[TLARTask],
        v52_dir=V52_DIR,
    ) -> "RGPEBaseBank":
        src_recs = _load_real_source_eval_records(v52_dir)
        U_src = np.array([
            x_to_u([float(rec["l0"]["design_18d"][nm]) for nm in VAR_NAMES_18D])
            for rec in src_recs
        ], dtype=np.float64)

        models = []
        for tk in train_tasks:
            Y = np.empty(len(src_recs), dtype=np.float64)
            G4 = np.empty((len(src_recs), 4), dtype=np.float64)
            V = np.empty(len(src_recs), dtype=np.float64)
            for i, rec in enumerate(src_recs):
                r = evaluate_mission_tlar(rec, tk)
                Y[i] = float(r.MTOW_kg) if (r.is_feasible and r.MTOW_kg is not None) else math.nan
                G4[i] = np.asarray(r.g, dtype=np.float64)
                V[i] = float(r.max_violation)
            feas = np.isfinite(Y)
            gp_f = FastGP(fit_hypers=False).fit(U_src[feas], rank_normal_transform(Y[feas])) if int(feas.sum()) >= 3 else None
            gp_g = [FastGP(fit_hypers=False).fit(U_src, G4[:, k]) for k in range(4)]
            gp_v = FastGP(fit_hypers=False).fit(U_src, V)
            models.append(dict(task_id=tk.task_id, gp_f=gp_f, gp_g=gp_g, gp_v=gp_v))
        return cls(models)

    def subset(self, n_src: int) -> "RGPEBaseBank":
        n = min(int(n_src), len(self.source_models))
        if n == len(self.source_models):
            return self
        idxs = np.linspace(0, len(self.source_models) - 1, n).round().astype(int).tolist()
        return RGPEBaseBank([self.source_models[i] for i in idxs])


def _rgpe_ranking_weights(
    base_gps: list[FastGP | None],
    target_gp: FastGP,
    X_obs: np.ndarray,
    y_obs: np.ndarray,
    rng: np.random.Generator,
    n_samples: int = 32,
) -> np.ndarray:
    """Compute Feurer et al. (2018) RGPE bootstrap ranking weights over [base_0..base_{K-1}, target]."""
    k_base = len(base_gps)
    n = len(y_obs)
    if n < 3 or k_base == 0:
        w = np.zeros(k_base + 1, dtype=np.float64)
        w[-1] = 1.0
        return w

    # Pairwise true ordering matrix (upper triangle i < j)
    ii, jj = np.triu_indices(n, k=1)
    y_diff = y_obs[ii] - y_obs[jj]
    valid_pairs = np.abs(y_diff) > 1e-12
    if not np.any(valid_pairs):
        w = np.zeros(k_base + 1, dtype=np.float64)
        w[-1] = 1.0
        return w
    ii = ii[valid_pairs]
    jj = jj[valid_pairs]
    true_lt = y_obs[ii] < y_obs[jj]

    # Sample posterior predictions at X_obs for each model (vectorized across n_samples)
    losses = np.full((k_base + 1, n_samples), float(len(ii)), dtype=np.float64)
    eps = rng.standard_normal((n, n_samples))

    # Target model uses exact GP LOO posterior
    mu_t, sig_t = target_gp.predict_loo()
    s_t = mu_t[:, None] + sig_t[:, None] * eps
    pred_lt_t = s_t[ii, :] < s_t[jj, :]
    losses[-1] = np.sum(pred_lt_t ^ true_lt[:, None], axis=0)

    # Base models evaluate posterior on X_obs
    for bi, bgp in enumerate(base_gps):
        if bgp is None or bgp.n == 0:
            losses[bi] = 1e9
            continue
        mu_b, sig_b = bgp.predict(X_obs)
        s_b = mu_b[:, None] + sig_b[:, None] * rng.standard_normal((n, n_samples))
        pred_lt_b = s_b[ii, :] < s_b[jj, :]
        losses[bi] = np.sum(pred_lt_b ^ true_lt[:, None], axis=0)

    # Weight dilution: prune base models whose median loss exceeds target 95th percentile
    t_95 = float(np.percentile(losses[-1], 95))
    for bi in range(k_base):
        if float(np.median(losses[bi])) > t_95:
            losses[bi] = 1e9

    best_idx = np.argmin(losses, axis=0)
    counts = np.bincount(best_idx, minlength=k_base + 1).astype(np.float64)
    if counts.sum() <= 0:
        w = np.zeros(k_base + 1, dtype=np.float64)
        w[-1] = 1.0
        return w
    return counts / counts.sum()


class RGPETransferCEIPolicy:
    """Arm 5: Ranking-Weighted GP Ensemble (surrogate-level multi-task transfer) + analytical cEI."""

    def __init__(self, bank: RGPEBaseBank, fit_hypers: bool = True, seed: int = 0, n_samples: int = 32):
        self.bank = bank
        self.fit_hypers = bool(fit_hypers)
        self.rng = np.random.default_rng(int(seed) + 1234)
        self.n_samples = int(n_samples)

    def _ensemble_predict(self, base_gps, target_gp, weights, X_cand):
        mu = np.zeros(len(X_cand), dtype=np.float64)
        var = np.zeros(len(X_cand), dtype=np.float64)
        for bi, bgp in enumerate(base_gps):
            w = float(weights[bi])
            if w > 1e-8 and bgp is not None and bgp.n > 0:
                mb, sb = bgp.predict(X_cand)
                mu += w * mb
                var += (w * w) * (sb * sb)
        wt = float(weights[-1])
        if wt > 1e-8:
            mt, st = target_gp.predict(X_cand)
            mu += wt * mt
            var += (wt * wt) * (st * st)
        return mu, np.sqrt(np.maximum(var, 1e-12))

    def select(self, U_obs, Y_obs, G4_obs, V_obs, menu, tau_phys, step, budget):
        t0 = time.perf_counter()
        M = len(menu)
        feas_mask = np.isfinite(Y_obs)
        n_feas = int(feas_mask.sum())
        i_feas = 1.0 if n_feas > 0 else 0.0

        # 1. Objective RGPE (rank-normal feasible MTOW)
        if n_feas > 0:
            y_rn = rank_normal_transform(Y_obs[feas_mask])
            gp_f_t = FastGP(fit_hypers=self.fit_hypers).fit(U_obs[feas_mask], y_rn)
            base_f = [m["gp_f"] for m in self.bank.source_models]
            wf = _rgpe_ranking_weights(base_f, gp_f_t, U_obs[feas_mask], y_rn, self.rng, self.n_samples)
            mu_f, sig_f = self._ensemble_predict(base_f, gp_f_t, wf, menu)
            log_ei = log_ei_min(mu_f, sig_f, float(np.min(y_rn)))
        else:
            log_ei = np.zeros(M, dtype=np.float64)
            wf = np.array([1.0])

        # 2. 4-class constraint RGPE
        log_pof = np.zeros((M, 4), dtype=np.float64)
        for k in range(4):
            gk = G4_obs[:, k]
            fin = np.isfinite(gk)
            if np.any(fin):
                gpk_t = FastGP(fit_hypers=self.fit_hypers).fit(U_obs[fin], gk[fin])
                base_gk = [m["gp_g"][k] for m in self.bank.source_models]
                wk = _rgpe_ranking_weights(base_gk, gpk_t, U_obs[fin], gk[fin], self.rng, self.n_samples)
                mk, sk = self._ensemble_predict(base_gk, gpk_t, wk, menu)
                log_pof[:, k] = log_pof_leq_zero(mk, sk)
            else:
                log_pof[:, k] = math.log(0.5)

        # 3. Max violation RGPE -> EVR
        v_fin = np.isfinite(V_obs)
        if np.any(v_fin):
            v_min = float(np.min(V_obs[v_fin]))
            gpv_t = FastGP(fit_hypers=self.fit_hypers).fit(U_obs[v_fin], V_obs[v_fin])
            base_v = [m["gp_v"] for m in self.bank.source_models]
            wv = _rgpe_ranking_weights(base_v, gpv_t, U_obs[v_fin], V_obs[v_fin], self.rng, self.n_samples)
            mv, sv = self._ensemble_predict(base_v, gpv_t, wv, menu)
            log_evr = log_ei_min(mv, sv, v_min)
        else:
            log_evr = np.zeros(M, dtype=np.float64)

        sum_log_pof = np.sum(log_pof, axis=1)
        score = (log_ei + sum_log_pof) if i_feas > 0.5 else (log_evr + sum_log_pof)
        idx = int(np.argmax(score))
        return menu[idx], dict(
            selected_idx=idx,
            i_feas=i_feas,
            target_weight_f=float(wf[-1]),
            decision_cpu_s=time.perf_counter() - t0,
        )


# ---------------------------------------------------------------------------
# Arm 6 & 7 + All MSCA 2.0 Ablations (Frozen / K1 / K3 / K5 / HybridSwitch / etc.)
# ---------------------------------------------------------------------------
class MSCAv2Policy:
    """MSCA 2.0 acquisition policy supporting full adaptation, LOO rollback, HybridSwitch, and logging."""

    def __init__(
        self,
        model: MSCAModuleV2,
        adapt_steps: int = 3,
        inner_lr: float = 0.05,
        anil: bool = False,
        use_rollback: bool = True,
        min_obs_adapt: int = 6,
        fit_hypers: bool = True,
        seed: int = 0,
        hybrid_switch_step: int | None = None,
        hybrid_switch_nfeas: int = 4,
        tau_override: np.ndarray | None = None,
        log_trace: bool = False,
    ):
        self.model = model
        self.adapt_steps = int(adapt_steps)
        self.inner_lr = float(inner_lr)
        self.anil = bool(anil)
        self.use_rollback = bool(use_rollback)
        self.min_obs_adapt = int(min_obs_adapt)
        self.fit_hypers = bool(fit_hypers)
        self.seed = int(seed)
        self.hybrid_switch_step = hybrid_switch_step
        self.hybrid_switch_nfeas = int(hybrid_switch_nfeas)
        self.tau_override = tau_override
        self.log_trace = bool(log_trace)
        self.trace: list[dict[str, Any]] = []

    def select(self, U_obs, Y_obs, G4_obs, V_obs, menu, tau_phys, step, budget):
        t0 = time.perf_counter()
        eff_tau = self.tau_override if self.tau_override is not None else tau_phys
        atoms = compute_analytical_atoms(
            U_obs, Y_obs, G4_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers
        )
        idx_cei = int(np.argmax(atoms["cei_raw_score"]))

        # Optional hard switch to analytical cEI (Ablation 2: MSCA_HybridSwitch)
        override_lam = None
        if self.hybrid_switch_step is not None and (step >= self.hybrid_switch_step and atoms["n_feas"] >= self.hybrid_switch_nfeas):
            override_lam = 0.0

        with torch.no_grad():
            alpha_frozen, w_frozen, lam_f, _, _ = self.model.score_from_atoms(
                atoms, eff_tau, override_lambda=override_lam
            )
            idx_frozen = int(torch.argmax(alpha_frozen).item())

        adapt_info = dict(adapted=False, reason="frozen", val_before=None, val_after=None, val_delta=None)
        active_params = None
        if override_lam != 0.0 and self.adapt_steps > 0 and len(U_obs) >= self.min_obs_adapt:
            if self.use_rollback:
                active_params, adapt_info = adapt_with_rollback(
                    self.model, U_obs, Y_obs, G4_obs, V_obs, eff_tau,
                    budget=budget, steps=self.adapt_steps, inner_lr=self.inner_lr,
                    anil=self.anil, seed=self.seed, min_obs=self.min_obs_adapt, fit_hypers=False,
                )
            else:
                eps = build_prefix_replay_splits(
                    U_obs, Y_obs, G4_obs, V_obs, budget=budget,
                    seed=self.seed + 31 * len(U_obs), n_train_splits=5,
                    for_validation_split=False, fit_hypers=False,
                )
                base_p = {k: p.detach().clone().requires_grad_(True) for k, p in self.model.named_parameters()}
                active_params = inner_adapt(
                    self.model, base_p, eps, eff_tau,
                    steps=self.adapt_steps, inner_lr=self.inner_lr, second_order=False, anil=self.anil,
                )
                active_params = {k: v.detach() for k, v in active_params.items()}
                adapt_info = dict(adapted=True, reason="no_rollback", val_before=None, val_after=None, val_delta=None)

        with torch.no_grad():
            alpha_act, w_act, lam_act, _, _ = self.model.score_from_atoms(
                atoms, eff_tau, params=active_params, override_lambda=override_lam
            )
            idx = int(torch.argmax(alpha_act).item())

        dec_s = time.perf_counter() - t0
        flipped_adapt = bool(idx != idx_frozen)
        flipped_vs_cei = bool(idx != idx_cei)
        mu_f_sel = float(atoms["mu_f"][idx])
        sig_f_sel = float(atoms["sig_f"][idx])
        exp_ratio = float(sig_f_sel / (sig_f_sel + max(-mu_f_sel, 0.0) + 1e-6)) if atoms["i_feas"] > 0.5 else 1.0

        w_act_list = [float(x) for x in w_act.detach().cpu().numpy()]
        lam_val = float(lam_act.detach().item())

        if self.log_trace:
            self.trace.append(dict(
                step=int(step),
                n_obs=int(len(U_obs)),
                n_feas=int(atoms["n_feas"]),
                i_feas=float(atoms["i_feas"]),
                a_viol=[float(x) for x in atoms["s_glob"][4:8]],
                lambda_gate=lam_val,
                w_active=w_act_list,
                adapted=bool(adapt_info["adapted"]),
                flipped_adapt=flipped_adapt,
                flipped_vs_cei=flipped_vs_cei,
                explore_ratio=exp_ratio,
            ))

        return menu[idx], dict(
            selected_idx=idx,
            frozen_idx=idx_frozen,
            cei_idx=idx_cei,
            flipped_adapt=flipped_adapt,
            flipped_vs_cei=flipped_vs_cei,
            adapt_info=adapt_info,
            lambda_gate=lam_val,
            weights_active=w_act_list,
            explore_ratio=exp_ratio,
            decision_cpu_s=dec_s,
        )
