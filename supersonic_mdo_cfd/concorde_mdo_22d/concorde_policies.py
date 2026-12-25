# -*- coding: utf-8 -*-
"""Shared Optimization Policies & L0-Filtered 22D Candidate Menu for Concorde Stage 2 & Stage 3 (Issue #36 v1.1).

Strictly imports frozen #35 MSCA-v2 core from `msca_v2_frozen/` with runtime SHA-256 verification
(ZERO modifications to msca_v2.py or gp_atoms_v2.py).

Implements all 8 Stage 2 / Stage 3 equal-budget arms (strictly B=40, n_0=6):
  1. RandomSobolConcordePolicy  : L0-filtered Sobol sampling on shared menu
  2. DEConstrainedConcorde      : Feasibility-rule Differential Evolution (rand/1/bin), L0-filtered
  3. SCBOConcordePolicy         : Eriksson & Poloczek (AISTATS 2021) Trust Region + Copula + Joint TS, L0-filtered
  4. RGPETransferCEIPolicy      : Feurer et al. (ICML 2018) Ranking-Weighted GP Ensemble + Two-Stage LogCEI
  5. LogCEIConcordePolicy       : Exact Two-Stage Shared-Scale LogCEI (= MSCA-v2 at delta=0)
  6. WarmStartCEIConcordePolicy : Feurer et al. (AAAI 2015) Top-k nearest Train_96 champions STRICTLY inside B=40
  7. MSCAv2ConcordePolicy       : Frozen #35 MSCA-v2 (K=0 Frozen & K=4 Adapted w/ cold-start + LOO rollback)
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

HERE = Path(__file__).resolve().parent
FROZEN_DIR = HERE / "msca_v2_frozen"
for _p in (str(HERE), str(FROZEN_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from concorde_airframe_22d import BOUNDS_22D, ConcordeDesign22D
from l0_gate_concorde import evaluate_l0_gate_concorde
from msca_v2_frozen import FROZEN_SHA256

# Verify bitwise SHA-256 lock on frozen #35 MSCA-v2 core every time policies load!
for _fn, _exp in FROZEN_SHA256.items():
    _act = hashlib.sha256((FROZEN_DIR / _fn).read_bytes()).hexdigest()
    if _act != _exp:
        raise RuntimeError(f"Frozen MSCA-v2 integrity violation on {_fn}: {_act} != {_exp}")

import gp_atoms_v2 as gpa
import msca_v2 as mv2


_B22_LO = BOUNDS_22D[:, 0]
_B22_SP = BOUNDS_22D[:, 1] - BOUNDS_22D[:, 0]


def is_l0_valid_unit(u22: np.ndarray) -> bool:
    """Exact closed-form (< 5 us) analytical L0 gate check on 22D unit vector (identical inequalities to l0_gate_concorde)."""
    u = np.asarray(u22, dtype=np.float64)
    if u.shape != (22,) or not np.all(np.isfinite(u)) or np.any(u < -1e-7) or np.any(u > 1.0 + 1e-7):
        return False
    x = _B22_LO + np.clip(u, 0.0, 1.0) * _B22_SP
    Lf, Df = x[0], x[1]
    x_root_frac, b_half, c_root_frac = x[4], x[5], x[6]
    sw_in, sw_mid, sw_tip = x[7], x[8], x[9]
    eta_k1, c_k1_r, te_sw = x[10], x[11], x[12]
    tc_r, tc_tr = x[13], x[14]

    # 1. Sweep margin & thin-tip anti-piercing guard
    if sw_mid > sw_in - 4.0:
        return False
    tc_tip = tc_r * tc_tr
    if tc_tip < 0.018:
        return False

    # 2. Exact closed-form planform stations (identical to compute_concorde_planform)
    x_root = x_root_frac * Lf
    c_root = c_root_frac * Lf
    y_body = min(0.42 * Df, 0.16 * b_half)
    y_k1 = max(y_body + 1.2, eta_k1 * b_half)
    y_k2 = y_k1 + 0.68 * (b_half - y_k1)
    x_le_k1 = x_root + (y_k1 - y_body) * math.tan(math.radians(sw_in))
    x_le_k2 = x_le_k1 + (y_k2 - y_k1) * math.tan(math.radians(sw_mid))
    x_le_tip = x_le_k2 + (b_half - y_k2) * math.tan(math.radians(sw_tip))

    x_te_root = x_root + c_root
    c_k1 = c_k1_r * c_root
    x_te_k1 = x_le_k1 + c_k1
    t_te = math.tan(math.radians(te_sw))
    x_te_k2 = x_te_k1 + (y_k2 - y_k1) * t_te
    x_te_tip = x_te_k2 + (b_half - y_k2) * t_te
    c_k2 = x_te_k2 - x_le_k2
    c_tip = x_te_tip - x_le_tip

    if not (c_k1 <= c_root - 1.0 and c_k2 <= c_k1 - 0.4 and c_tip <= c_k2 - 0.4 and c_tip >= 1.25):
        return False
    if tc_tip * c_tip < 0.040:
        return False
    if not (x_le_k1 >= x_root + 1.0 and x_le_k2 >= x_le_k1 + 0.5 and x_le_tip >= x_le_k2 + 0.5):
        return False
    if max(x_te_root, x_te_k1, x_te_k2, x_te_tip) > 0.97 * Lf:
        return False
    return True


def filter_l0_valid_batch(U: np.ndarray) -> np.ndarray:
    """Vectorized fast L0 gate filter returning boolean mask over (N, 22) unit vectors."""
    U = np.atleast_2d(np.asarray(U, dtype=np.float64))
    X = _B22_LO[None, :] + np.clip(U, 0.0, 1.0) * _B22_SP[None, :]
    Lf, Df = X[:, 0], X[:, 1]
    x_root = X[:, 4] * Lf
    b_half = X[:, 5]
    c_root = X[:, 6] * Lf
    sw_in, sw_mid, sw_tip = X[:, 7], X[:, 8], X[:, 9]
    eta_k1, c_k1_r, te_sw = X[:, 10], X[:, 11], X[:, 12]
    tc_tip = X[:, 13] * X[:, 14]

    y_body = np.minimum(0.42 * Df, 0.16 * b_half)
    y_k1 = np.maximum(y_body + 1.2, eta_k1 * b_half)
    y_k2 = y_k1 + 0.68 * (b_half - y_k1)
    x_le_k1 = x_root + (y_k1 - y_body) * np.tan(np.radians(sw_in))
    x_le_k2 = x_le_k1 + (y_k2 - y_k1) * np.tan(np.radians(sw_mid))
    x_le_tip = x_le_k2 + (b_half - y_k2) * np.tan(np.radians(sw_tip))

    x_te_root = x_root + c_root
    c_k1 = c_k1_r * c_root
    x_te_k1 = x_le_k1 + c_k1
    t_te = np.tan(np.radians(te_sw))
    x_te_k2 = x_te_k1 + (y_k2 - y_k1) * t_te
    x_te_tip = x_te_k2 + (b_half - y_k2) * t_te
    c_k2 = x_te_k2 - x_le_k2
    c_tip = x_te_tip - x_le_tip
    max_te = np.maximum(np.maximum(x_te_root, x_te_k1), np.maximum(x_te_k2, x_te_tip))

    return (
        (sw_mid <= sw_in - 4.0)
        & (tc_tip >= 0.018)
        & (c_k1 <= c_root - 1.0)
        & (c_k2 <= c_k1 - 0.4)
        & (c_tip <= c_k2 - 0.4)
        & (c_tip >= 1.25)
        & (tc_tip * c_tip >= 0.040)
        & (x_le_k1 >= x_root + 1.0)
        & (x_le_k2 >= x_le_k1 + 0.5)
        & (x_le_tip >= x_le_k2 + 0.5)
        & (max_te <= 0.97 * Lf)
    )


def sample_l0_valid_sobol(n: int, seed: int, dim: int = 22) -> np.ndarray:
    """Deterministic L0-valid scrambled Sobol initial prefix (shared across all arms on each task/seed)."""
    out = []
    batch_seed = int(seed) & 0x7FFFFFFF
    cursor_round = 0
    while len(out) < n:
        pts = gpa.safe_sobol_random(dim, max(64, 4 * n), batch_seed + 10007 * cursor_round)
        cursor_round += 1
        for row in pts:
            if is_l0_valid_unit(row):
                out.append(row)
                if len(out) >= n:
                    break
    return np.asarray(out[:n], dtype=np.float64)


class L0FilteredCandidateMenu:
    """Universal 22D hybrid continuous candidate menu (M=256: 128 global Sobol + 128 local adaptive),
    strictly filtered through the zero-cost analytical L0 gate identically for every BO arm."""

    def __init__(self, dim: int = 22, n_global: int = 128, n_local: int = 128, seed: int = 0):
        self.dim = int(dim)
        self.n_global = int(n_global)
        self.n_local = int(n_local)
        self.size = self.n_global + self.n_local
        self.seed = int(seed)
        self.rng = np.random.default_rng(int(seed))
        self.no_improve_steps = 0
        self.last_best_metric = None

    @staticmethod
    def _dedup(cands: np.ndarray, existing: np.ndarray, tol: float = 1e-6) -> np.ndarray:
        if len(existing) == 0 or len(cands) == 0:
            return cands
        d = cdist(cands, existing, metric="euclidean")
        return cands[np.min(d, axis=1) > tol]

    def generate(self, U_obs: np.ndarray, Y_obs: np.ndarray, V_obs: np.ndarray, step: int, budget: int) -> np.ndarray:
        U_obs = np.asarray(U_obs, dtype=np.float64)
        feas = np.isfinite(Y_obs)
        if np.any(feas):
            f_idx = np.where(feas)[0]
            best_i = int(f_idx[np.argmin(Y_obs[f_idx])])
            anchor = U_obs[best_i]
            cur_metric = (0, float(Y_obs[best_i]))
        else:
            v_safe = np.where(np.isfinite(V_obs), V_obs, 1e9)
            best_i = int(np.argmin(v_safe))
            anchor = U_obs[best_i]
            cur_metric = (1, float(v_safe[best_i]))

        if self.last_best_metric is not None:
            improved = (
                (cur_metric[0] < self.last_best_metric[0])
                or (cur_metric[0] == self.last_best_metric[0] and cur_metric[1] < self.last_best_metric[1] - 1e-9)
            )
            self.no_improve_steps = 0 if improved else (self.no_improve_steps + 1)
        self.last_best_metric = cur_metric

        # 1. Global L0-valid scrambled Sobol points (vectorized batch filter!)
        g_list = []
        tries = 0
        while len(g_list) < self.n_global and tries < 10:
            tries += 1
            raw = gpa.safe_sobol_random(self.dim, self.n_global * 3, self.seed + 1009 * int(step) + 97 * tries)
            raw = self._dedup(raw, U_obs)
            if len(raw) > 0:
                ok_rows = raw[filter_l0_valid_batch(raw)]
                for row in ok_rows:
                    g_list.append(row)
                    if len(g_list) >= self.n_global:
                        break
        g_part = np.asarray(g_list[:self.n_global], dtype=np.float64)

        # 2. Local adaptive perturbations around incumbent (vectorized L0 filter!)
        prog = float(step) / max(float(budget), 1.0)
        r_med = float(np.clip(0.24 * (1.0 - 0.55 * prog) * (0.90 ** min(self.no_improve_steps, 5)), 0.06, 0.28))
        r_tight = 0.35 * r_med
        existing = np.vstack([U_obs, g_part]) if len(U_obs) > 0 else g_part
        local_pts = []
        p1 = min(0.45, max(3.0 / self.dim, 0.22))
        p2 = min(0.32, max(2.0 / self.dim, 0.18))
        tries = 0
        while len(local_pts) < self.n_local and tries < 25:
            tries += 1
            need = self.n_local - len(local_pts)
            n_try = max(need * 3, 64)
            n1 = n_try // 2
            n2 = n_try - n1
            b1 = np.repeat(anchor[None, :], n1, axis=0)
            m1 = self.rng.random((n1, self.dim)) < p1
            m1[np.arange(n1), self.rng.integers(0, self.dim, size=n1)] = True
            b1 = np.clip(b1 + m1 * self.rng.normal(0.0, r_med, size=(n1, self.dim)), 0.0, 1.0)

            b2 = np.repeat(anchor[None, :], n2, axis=0)
            m2 = self.rng.random((n2, self.dim)) < p2
            m2[np.arange(n2), self.rng.integers(0, self.dim, size=n2)] = True
            b2 = np.clip(b2 + m2 * self.rng.normal(0.0, r_tight, size=(n2, self.dim)), 0.0, 1.0)

            cand = self._dedup(np.vstack([b1, b2]), existing)
            if len(cand) > 0:
                ok_c = cand[filter_l0_valid_batch(cand)]
                for row in ok_c:
                    local_pts.append(row)
                    if len(local_pts) >= self.n_local:
                        break
                existing = np.vstack([existing, ok_c[:min(len(ok_c), 128)]]) if len(ok_c) > 0 else existing

        while len(local_pts) < self.n_local:
            r_row = self.rng.uniform(0.0, 1.0, size=(self.dim,))
            if is_l0_valid_unit(r_row):
                local_pts.append(r_row)

        return np.vstack([g_part, np.asarray(local_pts[:self.n_local], dtype=np.float64)])


class RandomSobolConcordePolicy:
    def __init__(self, seed: int = 0):
        self.seed = int(seed)

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        rng = np.random.default_rng(self.seed + 7919 * int(step) + 777)
        idx = int(rng.integers(0, len(menu)))
        return menu[idx], dict(selected_idx=idx)


class LogCEIConcordePolicy:
    def __init__(self, fit_hypers: bool = True):
        self.fit_hypers = bool(fit_hypers)

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        atoms = gpa.compute_shared_scale_atoms(
            U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers,
        )
        idx = int(np.argmax(atoms["cei_raw_score"]))
        return menu[idx], dict(selected_idx=idx, i_feas=float(atoms["i_feas"]))


class WarmStartCEIConcordePolicy:
    """Feurer et al. (AAAI 2015) nearest-task warm-start strictly billed INSIDE budget B=40 (ZERO free evals)."""

    def __init__(self, source_bank: list[dict[str, Any]], top_k: int = 3, fit_hypers: bool = True):
        self.source_bank = list(source_bank)
        self.top_k = int(top_k)
        self.fit_hypers = bool(fit_hypers)

    def retrieve_warm_designs(self, tau_feat: np.ndarray) -> list[tuple[np.ndarray, str, float]]:
        if not self.source_bank or self.top_k <= 0:
            return []
        tf = np.asarray(tau_feat, dtype=np.float64).ravel()
        scored = []
        for idx, item in enumerate(self.source_bank):
            s_tau = np.asarray(item["tau_feat"], dtype=np.float64).ravel()
            d = float(np.linalg.norm(tf - s_tau))
            u = np.clip(np.asarray(item["best_u"], dtype=np.float64), 0.0, 1.0)
            scored.append((d, idx, u, str(item.get("task_id", ""))))
        scored.sort(key=lambda z: (z[0], z[1]))
        chosen = []
        for d, _, u, tid in scored:
            if len(chosen) >= self.top_k:
                break
            if is_l0_valid_unit(u) and all(float(np.linalg.norm(u - prev[0])) > 1e-6 for prev in chosen):
                chosen.append((u, tid, d))
        return chosen

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        warm_list = self.retrieve_warm_designs(tau_feat)
        U_obs = np.asarray(U_obs, dtype=np.float64)
        for rank_i, (u_ws, src_tid, dist) in enumerate(warm_list):
            if len(U_obs) == 0 or float(np.min(cdist(u_ws.reshape(1, -1), U_obs))) > 1e-6:
                return u_ws.copy(), dict(
                    phase="warm_start", warm_rank=rank_i + 1, source_task=src_tid, task_dist=round(dist, 4),
                )
        atoms = gpa.compute_shared_scale_atoms(
            U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers,
        )
        idx = int(np.argmax(atoms["cei_raw_score"]))
        return menu[idx], dict(phase="log_cei", selected_idx=idx, i_feas=float(atoms["i_feas"]))


class SCBOConcordePolicy:
    """Authentic SCBO (Eriksson & Poloczek, AISTATS 2021) with L0-filtered Trust Region & Joint Thompson Sampling."""

    def __init__(self, dim: int = 22, seed: int = 0, fit_hypers: bool = True, n_tr_cands: int = 256):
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
                self.length *= 0.5
                self.fail_cnt = 0
                if self.length < self.length_min:
                    self.length = 0.8
                    self.restarts += 1
        self.last_best = cur

    def fast_forward_from_history(self, Y_hist: np.ndarray, V_hist: np.ndarray, n_init: int):
        self.length = 0.8
        self.succ_cnt = self.fail_cnt = self.restarts = 0
        self.last_best = None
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

        lb = np.clip(center - 0.5 * self.length, 0.0, 1.0)
        ub = np.clip(center + 0.5 * self.length, 0.0, 1.0)
        valid_cands = []
        prob_perturb = min(20.0 / float(self.dim), 1.0)
        for attempt in range(8):
            sob = gpa.safe_sobol_random(self.dim, self.n_tr_cands * 2, int(step_rng.integers(0, 2**30)))
            pert = lb + sob * (ub - lb)
            mask = step_rng.random(pert.shape) < prob_perturb
            mask[np.arange(len(pert)), step_rng.integers(0, self.dim, size=len(pert))] = True
            c_try = np.where(mask, pert, center[None, :])
            d = np.min(cdist(c_try, U_obs), axis=1)
            c_sub = c_try[d > 1e-6]
            if len(c_sub) > 0:
                for row in c_sub[filter_l0_valid_batch(c_sub)]:
                    valid_cands.append(row)
                    if len(valid_cands) >= self.n_tr_cands:
                        break
            if len(valid_cands) >= self.n_tr_cands:
                break
        tr_cands = np.asarray(valid_cands[:self.n_tr_cands], dtype=np.float64) if len(valid_cands) >= 32 else menu

        M = len(tr_cands)
        K_c = G_obs.shape[1]
        g_samp = np.zeros((M, K_c), dtype=np.float64)
        for k in range(K_c):
            fin = np.isfinite(G_obs[:, k])
            if np.any(fin):
                gpk = gpa.FastGP(fit_hypers=self.fit_hypers).fit(U_obs[fin], G_obs[fin, k])
                g_samp[:, k] = gpk.sample_posterior_joint(tr_cands, step_rng)
            else:
                g_samp[:, k] = step_rng.standard_normal(M)

        max_g = np.max(g_samp, axis=1)
        samp_feas = max_g <= 0.0
        if np.any(samp_feas) and np.any(feas):
            y_cop = gpa.rank_normal_transform(Y_obs[feas])
            gpf = gpa.FastGP(fit_hypers=self.fit_hypers).fit(U_obs[feas], y_cop)
            f_samp = gpf.sample_posterior_joint(tr_cands, step_rng)
            f_idx = np.where(samp_feas)[0]
            best = int(f_idx[np.argmin(f_samp[f_idx])])
        elif np.any(samp_feas):
            f_idx = np.where(samp_feas)[0]
            best = int(f_idx[np.argmin(max_g[f_idx])])
        else:
            best = int(np.argmin(np.sum(np.maximum(g_samp, 0.0), axis=1)))

        return np.clip(tr_cands[best], 0.0, 1.0), dict(
            tr_length=float(self.length), n_samp_feas=int(samp_feas.sum()), restarts=int(self.restarts),
        )


class RGPETransferCEIPolicy:
    """Ranking-Weighted Gaussian Process Ensemble (Feurer et al., ICML 2018) + Constrained LogCEI.

    Transfers pre-fitted source-task objective & constraint GPs strictly from `Train_96`
    (selecting Top-M closest source tasks in tau_feat for computational tractability) and weights
    them dynamically against the target GP using pairwise ranking concordance on target observations.
    """

    def __init__(self, source_gps: list[dict[str, Any]], top_m_sources: int = 12, fit_hypers: bool = False, seed: int = 0):
        self.source_gps = source_gps
        self.top_m_sources = int(top_m_sources)
        self.fit_hypers = bool(fit_hypers)
        self.seed = int(seed)

    @staticmethod
    def _ranking_loss(preds: np.ndarray, y_true: np.ndarray) -> float:
        n = len(y_true)
        if n < 2:
            return 0.5
        diff_p = preds[:, None] - preds[None, :]
        diff_y = y_true[:, None] - y_true[None, :]
        # Count discordant pairs (strictly ordered in y_true)
        valid = np.abs(diff_y) > 1e-12
        if not np.any(valid):
            return 0.5
        discord = (diff_p * diff_y < 0.0) & valid
        return float(np.sum(discord)) / float(np.sum(valid))

    def _rgpe_predict(self, target_gp: gpa.FastGP, src_models: list[gpa.FastGP], U_obs: np.ndarray, y_obs: np.ndarray, U_cand: np.ndarray, rng: np.random.Generator):
        mu_t, sig_t = target_gp.predict(U_cand)
        n = len(y_obs)
        if n < 3 or not src_models:
            return mu_t, sig_t

        # Compute ranking losses for source models & LOO-approximated target model (using posterior samples)
        losses = []
        for sg in src_models:
            mp, _ = sg.predict(U_obs)
            losses.append(self._ranking_loss(mp, y_obs))
        # Target GP LOO-proxy via noisy posterior draw (prevents trivial 0 overfitting loss)
        mt_obs, st_obs = target_gp.predict(U_obs)
        l_target = self._ranking_loss(mt_obs + 0.25 * st_obs * rng.standard_normal(n), y_obs)
        losses.append(l_target)

        # Softmin ranking weights (with target model guaranteed >= 0.25 floor once n >= 10)
        l_arr = np.asarray(losses, dtype=np.float64)
        temp = 0.08
        w = np.exp(-np.clip((l_arr - np.min(l_arr)) / temp, 0.0, 25.0))
        w /= np.sum(w)
        # Weight dilution prevention (Feurer et al. 2018): zero out sources worse than target + 0.08
        bad = l_arr[:-1] > (l_target + 0.08)
        w[:-1][bad] = 0.0
        if np.sum(w) <= 1e-12:
            w[-1] = 1.0
        else:
            w /= np.sum(w)
        if n >= 10 and w[-1] < 0.25:
            w[:-1] *= (0.75 / max(float(np.sum(w[:-1])), 1e-9))
            w[-1] = 0.25

        # Combine predictive means & variances (standardized into target y scale)
        mu_mix = w[-1] * mu_t
        var_mix = (w[-1] ** 2) * (sig_t ** 2)
        for wi, sg in zip(w[:-1], src_models):
            if wi <= 1e-4:
                continue
            ms, ss = sg.predict(U_cand)
            # Align source scale to target observations linearly
            ms_n = (ms - sg.y_mean) / max(sg.y_std, 1e-6)
            ss_n = ss / max(sg.y_std, 1e-6)
            ms_al = target_gp.y_mean + target_gp.y_std * ms_n
            ss_al = target_gp.y_std * ss_n
            mu_mix = mu_mix + wi * ms_al
            var_mix = var_mix + (wi ** 2) * (ss_al ** 2)
        return mu_mix, np.sqrt(np.maximum(var_mix, 1e-10))

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        rng = np.random.default_rng(self.seed + 3001 * int(step) + 19)
        tf = np.asarray(tau_feat, dtype=np.float64).ravel()
        # Pick top_m closest source tasks in tau_feat
        ranked_src = sorted(
            self.source_gps,
            key=lambda s: float(np.linalg.norm(tf - np.asarray(s["tau_feat"], dtype=np.float64))),
        )[:self.top_m_sources]

        U_obs = np.asarray(U_obs, dtype=np.float64)
        feas = np.isfinite(Y_obs)
        M = len(menu)
        K_c = G_obs.shape[1]

        # 1. Objective or Violation RGPE
        if np.any(feas):
            y_rn = gpa.rank_normal_transform(Y_obs[feas])
            gp_f = gpa.FastGP(fit_hypers=self.fit_hypers).fit(U_obs[feas], y_rn)
            src_f = [s["gp_f"] for s in ranked_src if s.get("gp_f") is not None]
            mu_f, sig_f = self._rgpe_predict(gp_f, src_f, U_obs[feas], y_rn, menu, rng)
            obj_log = gpa.log_ei_min(mu_f, sig_f, float(np.min(y_rn)))
        else:
            v_fin = np.isfinite(V_obs)
            gp_v = gpa.FastGP(fit_hypers=self.fit_hypers).fit(U_obs[v_fin], V_obs[v_fin])
            src_v = [s["gp_v"] for s in ranked_src if s.get("gp_v") is not None]
            mu_v, sig_v = self._rgpe_predict(gp_v, src_v, U_obs[v_fin], V_obs[v_fin], menu, rng)
            obj_log = gpa.log_ei_min(mu_v, sig_v, float(np.min(V_obs[v_fin])))

        # 2. 4-class Constraint RGPE -> sum log PoF_k
        sum_log_pof = np.zeros(M, dtype=np.float64)
        for k in range(K_c):
            fin = np.isfinite(G_obs[:, k])
            if np.any(fin):
                gp_k = gpa.FastGP(fit_hypers=self.fit_hypers).fit(U_obs[fin], G_obs[fin, k])
                src_k = [s["gp_g"][k] for s in ranked_src if s.get("gp_g") and s["gp_g"][k] is not None]
                mk, sk = self._rgpe_predict(gp_k, src_k, U_obs[fin], G_obs[fin, k], menu, rng)
                sum_log_pof += gpa.log_pof_leq_zero(mk, sk)
            else:
                sum_log_pof += math.log(0.5)

        score = obj_log + sum_log_pof
        idx = int(np.argmax(score))
        return menu[idx], dict(selected_idx=idx, i_feas=(1.0 if np.any(feas) else 0.0))


class DEConstrainedConcorde:
    """Feasibility-rule Differential Evolution (DE/rand/1/bin) starting from identical n_0=6 prefix, L0-filtered."""

    def __init__(self, dim: int = 22, pop_size: int = 6, F: float = 0.65, CR: float = 0.80, seed: int = 0):
        self.dim = int(dim)
        self.pop_size = int(pop_size)
        self.F = float(F)
        self.CR = float(CR)
        self.rng = np.random.default_rng(int(seed) + 4129)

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
        P = min(self.pop_size, len(init_U))
        X = init_U[:P].copy()
        Y = init_Y[:P].copy()
        V = np.where(np.isfinite(init_V[:P]), init_V[:P], 1e9)
        F_ok = np.isfinite(Y)

        hist_U, hist_Y, hist_G, hist_V = list(init_U), list(init_Y), list(init_G), list(init_V)
        evals = len(init_U)
        idx = 0
        while evals < budget:
            # Generate L0-valid DE/rand/1/bin trial vector
            trial = None
            for _ in range(30):
                others = [j for j in range(P) if j != idx]
                r1, r2, r3 = self.rng.choice(others, size=3, replace=False)
                mutant = np.clip(X[r1] + self.F * (X[r2] - X[r3]), 0.0, 1.0)
                cross = self.rng.random(self.dim) < self.CR
                cross[int(self.rng.integers(0, self.dim))] = True
                cand = np.where(cross, mutant, X[idx])
                if is_l0_valid_unit(cand):
                    trial = cand
                    break
            if trial is None:
                trial = sample_l0_valid_sobol(1, int(self.rng.integers(0, 2**30)), dim=self.dim)[0]

            y, g, v, _ = eval_fn(trial)
            f_t = bool(math.isfinite(y))
            v_s = float(v) if math.isfinite(v) else 1e9
            hist_U.append(trial.copy())
            hist_Y.append(y)
            hist_G.append(g)
            hist_V.append(v)
            if self._better(y, v_s, f_t, Y[idx], V[idx], F_ok[idx]):
                X[idx] = trial.copy()
                Y[idx] = y
                V[idx] = v_s
                F_ok[idx] = f_t
            evals += 1
            idx = (idx + 1) % P
        return np.array(hist_U), np.array(hist_Y), np.array(hist_G), np.array(hist_V)


class MSCAv2ConcordePolicy:
    """Frozen #35 MSCA-v2 deployment policy (K=0 Frozen or K=4 Adapted w/ cold-start + LOO rollback)."""

    def __init__(
        self,
        model: mv2.MSCAv2Module,
        k_steps: int = 4,
        use_rollback: bool = True,
        min_obs_adapt: int = 6,
        fit_hypers: bool = True,
        seed: int = 0,
        log_weights: bool = False,
    ):
        self.model = model
        self.k_steps = int(k_steps)
        self.use_rollback = bool(use_rollback)
        self.min_obs_adapt = int(min_obs_adapt)
        self.fit_hypers = bool(fit_hypers)
        self.seed = int(seed)
        self.log_weights = bool(log_weights)
        self.weight_trace: list[dict[str, Any]] = []

    def select(self, U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step, budget):
        atoms = gpa.compute_shared_scale_atoms(
            U_obs, Y_obs, G_obs, V_obs, menu, budget=budget, fit_hypers=self.fit_hypers,
        )
        self.model.eval()
        zero_phi = self.model.zero_phi().detach()
        with torch.no_grad():
            a_frz, w_frz, _ = self.model.score_from_atoms(atoms, tau_feat, phi=zero_phi, apply_tau_reg=False)
            idx_frz = int(torch.argmax(a_frz).item())

        if self.k_steps > 0 and len(U_obs) >= self.min_obs_adapt:
            if self.use_rollback:
                phi_act, adapt_info = mv2.adapt_phi_with_rollback(
                    self.model, U_obs, Y_obs, G_obs, V_obs, tau_feat,
                    budget=budget, k_steps=self.k_steps, seed=self.seed,
                    min_obs=self.min_obs_adapt, fit_hypers=False,
                )
            else:
                eps = mv2.build_prefix_replay_splits(
                    U_obs, Y_obs, G_obs, V_obs, budget=budget,
                    seed=self.seed + 31 * len(U_obs), n_train_splits=6,
                    for_validation_split=False, fit_hypers=False,
                )
                phi_c, _ = mv2.inner_adapt_phi(
                    self.model, eps, tau_feat, k_steps=self.k_steps,
                    second_order=False, apply_tau_reg=False,
                )
                phi_act = phi_c.detach()
                adapt_info = dict(adapted=True, reason="no_rollback", phi_norm=float(torch.linalg.norm(phi_act).item()))
        else:
            phi_act = zero_phi
            adapt_info = dict(adapted=False, reason="frozen_or_cold_start", phi_norm=0.0)

        with torch.no_grad():
            a_act, w_act, _ = self.model.score_from_atoms(atoms, tau_feat, phi=phi_act, apply_tau_reg=False)
            idx = int(torch.argmax(a_act).item())

        flipped = bool(idx != idx_frz)
        trace_row = dict(
            step=int(step),
            n_obs=int(len(U_obs)),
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
            selected_idx=idx, frozen_idx=idx_frz, flipped=flipped,
            adapt_info=adapt_info, weights_active=trace_row["w_active"],
            weights_frozen=trace_row["w_frozen"], phi_norm=trace_row["phi_norm"],
        )
