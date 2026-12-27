# -*- coding: utf-8 -*-
"""Stage 2.1 & 2.2: Strict Equal-Area 16D ARD Matérn-5/2 GP Aero+Boom Surrogate + 5D 172-Task Suite (Issue #38).

Implements Issue #38 Section 3.1 & 3.2 (0 new SU2 runs):
  2.1 Fits 16D ARD Matérn-5/2 GP surrogates with lengthscale smoothness regularization on:
        - 33 physics-normalized aerodynamic targets across 6 Machs
          (M in {0.25, 1.15, 1.50, 1.95, 2.40}: CL0, CL_alpha, log_CD0_p, log_k_ind, x_ac_mac, CMy_ac;
           M = 0.85 @ 3 deg: CL_085, log_CDp_085, CMy_085)
        - 12 under-track Mach-plane volume sonic-boom geometry factors across 6 Machs
          (M in {1.15, 1.35, 1.50, 1.80, 2.02, 2.40}: A_V_max, nose_slope_max)
      Audits exact 5-fold CV R^2, RMSE, MAE, Spearman rho per Mach & coefficient PLUS end-to-end OOF CV
      on mission fuel burn, sonic boom Delta_p_max [Pa], and 5-constraint feasibility accuracy.
  2.2 Builds strict 5D-isolated 172-task 5-layer diagnostic suite (5D weighted spherical isolation d_w >= 0.14):
        - Core 5D TLAR: Ma [1.45, 2.15], R [4500, 6800] km, m_pay [9.0, 13.0] t, TOFL [2750, 3550] m, Boom [80, 110] Pa
        - Train_96, Val_24, Test_ID_24 (all 5 constraints x 3 feas tiers),
          Test_OOD_16 (OOD-A LowMach 1.22-1.35, OOD-B HighMach 2.25-2.40, OOD-C LowBoom 72-78 Pa, OOD-D Corner),
          Test_FastAdapt_12 (3 hidden shifts x 4: HotHigh, TSFC+8%, CGHalf).
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.spatial.distance import cdist
from scipy.stats import spearmanr
from scipy.stats.qmc import Sobol
import torch

HERE = Path(__file__).resolve().parent
PKG_PARENT = HERE.parent
for _p in (str(HERE), str(PKG_PARENT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from broad_speed_v52 import su2_dual_regime_verify as su2v
from concorde_airframe_v2 import ConcordeDesign19D, compute_concorde_v2_planform
from l0_gate_v2 import evaluate_l0_gate_v2
from mission_concorde_5d import (
    CONSTRAINT_NAMES_V2,
    ConcordeV2TLARTask,
    HiddenShiftConfig,
    SHIFT_CG_HALF,
    SHIFT_HOT_HIGH,
    SHIFT_NOMINAL,
    SHIFT_P3_COMBINED,
    SHIFT_TSFC_DEG,
    evaluate_concorde_v2_mission,
)
from su2_concorde_v2_runner import BOOM_AV_MACHS, iso_q_altitude_concorde_m, now_iso

SQRT5 = math.sqrt(5.0)

# Pure 5D TLAR Core Box (Issue #38 Section 3.2)
# Columns: [M_cr, R_cr_km, m_pay_t, TOFL_max_m, boom_max_pa]
CORE_5D_BOUNDS = np.array([
    [1.45,   2.15],
    [4500.0, 6800.0],
    [9.0,    13.0],
    [2750.0, 3550.0],
    [80.0,   110.0],
], dtype=np.float64)

DIST_5D_WEIGHTS = np.array([1.20, 1.00, 0.90, 1.00, 1.15], dtype=np.float64)
DIST_5D_WEIGHTS = DIST_5D_WEIGHTS / np.sum(DIST_5D_WEIGHTS)

MULTI_AOA_MACHS = ("0.25", "1.15", "1.50", "1.95", "2.40")
TARGET_NAMES_MULTI = ("CL0", "CL_alpha", "log_CD0_p", "log_k_ind", "x_ac_mac", "CMy_ac")
TARGET_NAMES_085 = ("CL_085", "log_CDp_085", "CMy_085")
AV_MACH_STRS = tuple(f"{m:.2f}" for m in BOOM_AV_MACHS)

SHIFT_MAP_V2: dict[str, HiddenShiftConfig] = {
    "nominal": SHIFT_NOMINAL,
    "hot_high": SHIFT_HOT_HIGH,
    "tsfc_plus8": SHIFT_TSFC_DEG,
    "cg_half_trim": SHIFT_CG_HALF,
    "hot_high_and_cg_half": SHIFT_P3_COMBINED,
    "p3_hot_high_cg_half": SHIFT_P3_COMBINED,
}


def task5d_to_core_norm(tau_5d: np.ndarray) -> np.ndarray:
    """Map raw 5D TLAR [M_cr, R_cr_km, m_pay_t, TOFL_max_m, boom_max_pa] to [0, 1] inside core box."""
    t = np.asarray(tau_5d, dtype=np.float64)
    lo = CORE_5D_BOUNDS[:, 0]
    sp = CORE_5D_BOUNDS[:, 1] - CORE_5D_BOUNDS[:, 0]
    return (t - lo) / sp


def weighted_5d_dist(a_5d: np.ndarray, b_5d: np.ndarray) -> np.ndarray:
    za = task5d_to_core_norm(np.atleast_2d(a_5d))
    zb = task5d_to_core_norm(np.atleast_2d(b_5d))
    sw = np.sqrt(DIST_5D_WEIGHTS)
    return cdist(za * sw[None, :], zb * sw[None, :], metric="euclidean")


def encode_concorde_task_5d(tau_5d: np.ndarray) -> np.ndarray:
    """Pure 5D normalized TLAR feature in [-1, 1] on core box (extrapolates smoothly on OOD, ZERO shift leakage!)
    for frozen #35 MSCA-v2 configured strictly with task_dim=5, n_constraints=5."""
    t = np.asarray(tau_5d, dtype=np.float64).reshape(5)
    return (2.0 * task5d_to_core_norm(t) - 1.0).astype(np.float64)


# ---------------------------------------------------------------------------
# 16D ARD Matérn-5/2 GP with Ridge Physics + TE-Gap Mean Function
# ---------------------------------------------------------------------------
PHYS_FEAT_NAMES_8D = (
    "AR", "half_span_m", "lam_le_min_deg", "lam_le_max_deg",
    "wing_vol_full_m3", "fuse_vol_m3", "mac_m", "x_le_mac_m",
)


def extract_phys_features_8d(pf: dict[str, Any]) -> np.ndarray:
    """8 exact analytical geometry features deterministically derived from ConcordeDesign19D."""
    return np.array([
        float(pf["AR"]),
        float(pf["half_span_m"]),
        float(pf["lam_le_min_deg"]),
        float(pf["lam_le_max_deg"]),
        float(pf["wing_vol_full_m3"]),
        float(pf["fuse_vol_m3"]),
        float(pf["mac_m"]),
        float(pf["x_le_mac_m"]),
    ], dtype=np.float64)


def extract_te_covariates_2d(te_gap: float) -> np.ndarray:
    """2D trailing-edge mesh-tier nuisance covariates: [te_gap/0.002, I(te_gap>0)]."""
    tg = max(0.0, float(te_gap))
    return np.array([tg / 0.0020, 1.0 if tg > 1e-6 else 0.0], dtype=np.float64)


def build_ridge_features(u16: np.ndarray, phys8: np.ndarray, te2: np.ndarray | None = None) -> np.ndarray:
    u16 = np.atleast_2d(np.asarray(u16, dtype=np.float64))
    phys8 = np.atleast_2d(np.asarray(phys8, dtype=np.float64))
    if te2 is None:
        return np.hstack([u16, phys8])
    te2 = np.atleast_2d(np.asarray(te2, dtype=np.float64))
    return np.hstack([u16, phys8, te2])


class ARDMatern52GP16D:
    """Exact 16D ARD Matérn-5/2 GP with GCV-tuned Ridge linear trend (16D + 8D exact physics [+ 2D TE-gap])."""

    def __init__(self, reg_ls: float = 0.06, reg_os: float = 0.04, n_iters: int = 120, lr: float = 0.08):
        self.reg_ls = float(reg_ls)
        self.reg_os = float(reg_os)
        self.n_iters = int(n_iters)
        self.lr = float(lr)
        self.X: np.ndarray | None = None
        self.y_mean = 0.0
        self.y_std = 1.0
        self.ls: np.ndarray | None = None
        self.os = 1.0
        self.noise = 1e-3
        self.L = None
        self.alpha: np.ndarray | None = None
        # Optional Ridge trend parameters
        self.use_ridge = False
        self.use_te = False
        self.m_mean: np.ndarray | None = None
        self.m_std: np.ndarray | None = None
        self.ridge_beta: np.ndarray | None = None
        self.ridge_b0: float = 0.0
        self.ridge_alpha: float = 1.0

    @staticmethod
    def _kernel_np(x1: np.ndarray, x2: np.ndarray, ls: np.ndarray, os_val: float) -> np.ndarray:
        z1 = x1 / ls[None, :]
        z2 = x2 / ls[None, :]
        r = SQRT5 * cdist(z1, z2, metric="euclidean")
        return float(os_val) * (1.0 + r + (r * r) / 3.0) * np.exp(-r)

    def _fit_ridge_gcv(self, M: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Fit closed-form SVD Ridge with GCV alpha selection strictly inside the training fold."""
        n, p = M.shape
        self.m_mean = np.mean(M, axis=0)
        sd = np.std(M, axis=0)
        self.m_std = np.where(sd > 1e-9, sd, 1.0)
        Z = (M - self.m_mean[None, :]) / self.m_std[None, :]
        b0 = float(np.mean(y))
        yc = y - b0

        U, s, Vt = np.linalg.svd(Z, full_matrices=False)
        Uty = U.T @ yc
        s2 = s * s
        best_gcv = float("inf")
        best_a = 10.0
        for a in (0.1, 0.3, 1.0, 3.0, 10.0, 30.0, 100.0):
            filt = s2 / (s2 + a)
            yhat_c = U @ (filt * Uty)
            rss = float(np.sum((yc - yhat_c) ** 2))
            dof = float(np.sum(filt)) + 1.0
            denom = max(1.0 - dof / max(n, 1), 0.05)
            gcv = (rss / max(n, 1)) / (denom * denom)
            if gcv < best_gcv:
                best_gcv = gcv
                best_a = a

        self.ridge_alpha = float(best_a)
        self.ridge_b0 = b0
        self.ridge_beta = Vt.T @ ((s / (s2 + best_a)) * Uty)
        self.use_ridge = True
        return b0 + Z @ self.ridge_beta

    def _predict_ridge(self, M_q: np.ndarray | None) -> np.ndarray:
        if not self.use_ridge or M_q is None:
            return np.zeros(1, dtype=np.float64)
        Mq = np.atleast_2d(np.asarray(M_q, dtype=np.float64))
        Zq = (Mq - self.m_mean[None, :]) / self.m_std[None, :]
        return self.ridge_b0 + Zq @ self.ridge_beta

    def fit(self, X: np.ndarray, y: np.ndarray, M_lin: np.ndarray | None = None, use_te: bool = False) -> "ARDMatern52GP16D":
        torch.set_num_threads(1)
        X = np.asarray(X, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        mask = np.isfinite(y)
        X, y = X[mask], y[mask]
        self.use_te = bool(use_te)
        if M_lin is not None:
            M_lin = np.asarray(M_lin, dtype=np.float64)[mask]
            y_lin = self._fit_ridge_gcv(M_lin, y)
            y_res = y - y_lin
        else:
            self.use_ridge = False
            y_res = y

        n, d = X.shape
        self.X = X.copy()
        self.y_mean = float(np.mean(y_res))
        sd = float(np.std(y_res))
        self.y_std = sd if sd > 1e-9 else 1.0
        yn = (y_res - self.y_mean) / self.y_std

        ls0 = 1.5 * math.sqrt(d / 16.0)
        log_ls0 = math.log(ls0)

        Xt = torch.tensor(X, dtype=torch.float64)
        yt = torch.tensor(yn, dtype=torch.float64)
        eye_t = torch.eye(n, dtype=torch.float64)

        log_ls = torch.full((d,), log_ls0, dtype=torch.float64, requires_grad=True)
        log_os = torch.tensor(0.0, dtype=torch.float64, requires_grad=True)
        log_sn = torch.tensor(math.log(3e-3), dtype=torch.float64, requires_grad=True)
        opt = torch.optim.Adam([log_ls, log_os, log_sn], lr=self.lr)

        best_loss = float("inf")
        best_params = (np.full(d, ls0), 1.0, 3e-3)

        for _ in range(self.n_iters):
            opt.zero_grad()
            ls_c = torch.exp(torch.clamp(log_ls, math.log(0.15), math.log(25.0)))
            os_c = torch.exp(torch.clamp(log_os, math.log(0.05), math.log(25.0)))
            sn_c = torch.exp(torch.clamp(log_sn, math.log(1e-5), math.log(0.50)))

            Z = Xt / ls_c[None, :]
            sq_dist = torch.cdist(Z, Z, p=2.0).pow(2)
            r = SQRT5 * torch.sqrt(sq_dist + 1e-12)
            K = os_c * (1.0 + r + (r * r) / 3.0) * torch.exp(-r) + (sn_c + 1e-6) * eye_t
            try:
                L = torch.linalg.cholesky(K)
            except RuntimeError:
                K = K + 1e-3 * eye_t
                L = torch.linalg.cholesky(K)
            alp = torch.cholesky_solve(yt.unsqueeze(1), L).squeeze(1)
            logdet = 2.0 * torch.sum(torch.log(torch.diagonal(L)))
            prior = (
                self.reg_ls * torch.mean((torch.log(ls_c) - log_ls0) ** 2)
                + self.reg_os * (torch.log(os_c) ** 2)
                + 0.02 * (torch.log(sn_c) - math.log(3e-3)) ** 2
            )
            loss = 0.5 * torch.dot(yt, alp) + 0.5 * logdet + n * prior
            if torch.isfinite(loss):
                lv = float(loss.item())
                if lv < best_loss:
                    best_loss = lv
                    best_params = (
                        ls_c.detach().numpy().copy(),
                        float(os_c.detach().item()),
                        float(sn_c.detach().item()),
                    )
                loss.backward()
                opt.step()

        self.ls, self.os, self.noise = best_params
        self._build_cache(yn)
        return self

    def _build_cache(self, yn: np.ndarray) -> None:
        n = len(self.X)
        K = self._kernel_np(self.X, self.X, self.ls, self.os) + (self.noise + 1e-6) * np.eye(n)
        for jit in (0.0, 1e-6, 1e-5, 1e-4, 1e-3):
            try:
                self.L = cho_factor(K + jit * np.eye(n), lower=True, check_finite=False)
                break
            except np.linalg.LinAlgError:
                continue
        self.alpha = cho_solve(self.L, yn, check_finite=False)

    def predict(self, X_q: np.ndarray, M_lin_q: np.ndarray | None = None, return_std: bool = False):
        X_q = np.atleast_2d(np.asarray(X_q, dtype=np.float64))
        Ks = self._kernel_np(self.X, X_q, self.ls, self.os)
        mu = self.y_mean + self.y_std * (Ks.T @ self.alpha)
        if self.use_ridge and M_lin_q is not None:
            mu = mu + self._predict_ridge(M_lin_q)
        if not return_std:
            return mu
        v = cho_solve(self.L, Ks, check_finite=False)
        var_n = np.maximum(self.os - np.sum(Ks * v, axis=0), 1e-10)
        return mu, self.y_std * np.sqrt(var_n)

    def to_state_dict(self) -> dict[str, Any]:
        sd = dict(
            y_mean=self.y_mean, y_std=self.y_std,
            ls=self.ls.tolist(), os=self.os, noise=self.noise,
            alpha=self.alpha.tolist(),
            use_ridge=self.use_ridge, use_te=self.use_te,
        )
        if self.use_ridge:
            sd.update(
                m_mean=self.m_mean.tolist(),
                m_std=self.m_std.tolist(),
                ridge_beta=self.ridge_beta.tolist(),
                ridge_b0=self.ridge_b0,
                ridge_alpha=self.ridge_alpha,
            )
        return sd

    @classmethod
    def from_state_dict(cls, X_train: np.ndarray, sd: dict[str, Any]) -> "ARDMatern52GP16D":
        obj = cls()
        obj.X = np.asarray(X_train, dtype=np.float64)
        obj.y_mean = float(sd["y_mean"])
        obj.y_std = float(sd["y_std"])
        obj.ls = np.asarray(sd["ls"], dtype=np.float64)
        obj.os = float(sd["os"])
        obj.noise = float(sd["noise"])
        obj.alpha = np.asarray(sd["alpha"], dtype=np.float64)
        obj.use_ridge = bool(sd.get("use_ridge", False))
        obj.use_te = bool(sd.get("use_te", False))
        if obj.use_ridge:
            obj.m_mean = np.asarray(sd["m_mean"], dtype=np.float64)
            obj.m_std = np.asarray(sd["m_std"], dtype=np.float64)
            obj.ridge_beta = np.asarray(sd["ridge_beta"], dtype=np.float64)
            obj.ridge_b0 = float(sd["ridge_b0"])
            obj.ridge_alpha = float(sd.get("ridge_alpha", 1.0))
        n = len(obj.X)
        K = obj._kernel_np(obj.X, obj.X, obj.ls, obj.os) + (obj.noise + 1e-6) * np.eye(n)
        obj.L = cho_factor(K, lower=True, check_finite=False)
        return obj


def extract_source_targets_v2(
    eval_records: list[dict[str, Any]],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, np.ndarray], list[dict[str, Any]]]:
    """Extract 16D unit geom + 8D exact analytical physics + 2D TE-gap covariates + 33 aero + 12 boom targets."""
    ok_recs = [ev for ev in eval_records if ev.get("status") == "OK"]
    n = len(ok_recs)
    U_geom = np.empty((n, 16), dtype=np.float64)
    P_phys = np.empty((n, 8), dtype=np.float64)
    TE_cov = np.empty((n, 2), dtype=np.float64)
    targets: dict[str, np.ndarray] = {}
    for mk in MULTI_AOA_MACHS:
        for tn in TARGET_NAMES_MULTI:
            targets[f"M{mk}_{tn}"] = np.full(n, np.nan, dtype=np.float64)
    for tn in TARGET_NAMES_085:
        targets[tn] = np.full(n, np.nan, dtype=np.float64)
    for mk in AV_MACH_STRS:
        targets[f"AV{mk}_max"] = np.full(n, np.nan, dtype=np.float64)
        targets[f"AV{mk}_nslope"] = np.full(n, np.nan, dtype=np.float64)

    for i, ev in enumerate(ok_recs):
        d19 = ConcordeDesign19D.from_dict_compat(ev["l0"]["design_19d"])
        U_geom[i] = d19.to_unit()[:16]
        pf = compute_concorde_v2_planform(d19)
        P_phys[i] = extract_phys_features_8d(pf)
        te_gap = float(((ev.get("mesh") or {}).get("boolean") or {}).get("te_gap", 0.0))
        TE_cov[i] = extract_te_covariates_2d(te_gap)
        mac_m = float(pf["mac_m"])
        x_le_mac = float(pf["x_le_mac_m"])

        md = ev["mach_derivatives"]
        for mk in MULTI_AOA_MACHS:
            dv = md.get(mk)
            if not dv or not dv.get("valid"):
                continue
            cl0 = float(dv["CL0"])
            cla = float(dv["CL_alpha_per_deg"])
            cd0_p = max(5e-4, float(dv["CD0_pressure"]))
            k_ind = max(0.02, float(dv["k_induced_total"]))
            x_ac_mac = (float(dv["x_ac_m"]) - x_le_mac) / max(mac_m, 1.0)
            cmy_ac = float(dv["CMy0"]) - (float(dv["CMy_alpha_per_deg"]) / max(cla, 1e-4)) * cl0
            targets[f"M{mk}_CL0"][i] = cl0
            targets[f"M{mk}_CL_alpha"][i] = cla
            targets[f"M{mk}_log_CD0_p"][i] = math.log(cd0_p)
            targets[f"M{mk}_log_k_ind"][i] = math.log(k_ind)
            targets[f"M{mk}_x_ac_mac"][i] = x_ac_mac
            targets[f"M{mk}_CMy_ac"][i] = cmy_ac

        c085 = next((c for c in ev.get("cases", []) if abs(float(c["mach"]) - 0.85) < 0.03 and c.get("status") == "OK"), None)
        if c085 is not None:
            targets["CL_085"][i] = float(c085["CL"])
            targets["log_CDp_085"][i] = math.log(max(2e-4, float(c085["CD_pressure"])))
            targets["CMy_085"][i] = float(c085["CMy"])

        av_f = (ev.get("mach_plane_av") or {}).get("av_features") or {}
        for mk in AV_MACH_STRS:
            fd = av_f.get(mk)
            if fd:
                targets[f"AV{mk}_max"][i] = float(fd["A_V_max_m2"])
                targets[f"AV{mk}_nslope"][i] = float(fd["nose_slope_max_m"])

    return U_geom, P_phys, TE_cov, targets, ok_recs


class ConcordeV2Surrogate16D:
    """Fast 16D Ridge(+8D exact physics + TE-gap de-bias) + ARD Matérn-5/2 GP surrogate (canonical sharp-TE eval)."""

    def __init__(self, X_train: np.ndarray, models: dict[str, ARDMatern52GP16D], eval_te_gap: float = 0.0):
        self.X_train = np.asarray(X_train, dtype=np.float64)
        self.models = models
        self.eval_te_gap = float(eval_te_gap)

    def predict_eval_record(self, d19: ConcordeDesign19D, design_id: str = "surr", te_gap: float | None = None) -> dict[str, Any]:
        l0 = evaluate_l0_gate_v2(d19, verify_manifold=False)
        if not l0.passed:
            return dict(design_id=design_id, status="L0_FAIL", l0=l0.to_dict(), cases=[], mach_derivatives={})

        u16 = d19.to_unit()[:16].reshape(1, 16)
        pf = compute_concorde_v2_planform(d19)
        p8 = extract_phys_features_8d(pf).reshape(1, 8)
        tg = self.eval_te_gap if te_gap is None else float(te_gap)
        te2 = extract_te_covariates_2d(tg).reshape(1, 2)
        m_no_te = build_ridge_features(u16, p8, None)
        m_with_te = build_ridge_features(u16, p8, te2)

        sref = float(pf["S_ref_full_m2"])
        mac_m = float(pf["mac_m"])
        x_le_mac = float(pf["x_le_mac_m"])
        x_ref_mom = float(pf["x_ref_mom_m"])
        wet_full = float(pf["est_full_wetted_area_m2"])

        preds = {}
        for k, m in self.models.items():
            if m.use_ridge:
                preds[k] = float(m.predict(u16, m_with_te if m.use_te else m_no_te)[0])
            else:
                preds[k] = float(m.predict(u16)[0])
        mach_derivs: dict[str, dict[str, Any]] = {}
        alt_map = {
            "0.25": 0.0,
            "1.15": 10500.0,
            "1.50": iso_q_altitude_concorde_m(1.50),
            "1.95": iso_q_altitude_concorde_m(1.95),
            "2.40": iso_q_altitude_concorde_m(2.40),
        }
        for mk in MULTI_AOA_MACHS:
            mv = float(mk)
            t_k, _, rho = su2v.isa_atmosphere(alt_map[mk])
            cdf, _, _ = su2v.skin_friction_cd(mv, t_k, rho, wet_full, sref, mac_m, form_factor=1.05)
            cl0 = preds[f"M{mk}_CL0"]
            cla = max(0.010, preds[f"M{mk}_CL_alpha"])
            cd0_p = math.exp(float(np.clip(preds[f"M{mk}_log_CD0_p"], math.log(3e-4), math.log(0.15))))
            k_ind = math.exp(float(np.clip(preds[f"M{mk}_log_k_ind"], math.log(0.02), math.log(1.8))))
            x_ac_mac = float(np.clip(preds[f"M{mk}_x_ac_mac"], 0.15, 0.85))
            cmy_ac = preds[f"M{mk}_CMy_ac"]

            x_ac_m = x_le_mac + x_ac_mac * mac_m
            dcmy_dcl = (x_ref_mom - x_ac_m) / max(mac_m, 1.0)
            mach_derivs[mk] = dict(
                valid=True, CL0=cl0, CL_alpha_per_deg=cla,
                CMy0=cmy_ac + dcmy_dcl * cl0, CMy_alpha_per_deg=dcmy_dcl * cla,
                dCMy_dCL=dcmy_dcl, x_ac_m=x_ac_m,
                CD0_pressure=cd0_p, CD0_total=cd0_p + float(cdf), k_induced_total=k_ind,
            )

        t95, _, rho95 = su2v.isa_atmosphere(9500.0)
        cdf085, _, _ = su2v.skin_friction_cd(0.85, t95, rho95, wet_full, sref, mac_m, form_factor=1.05)
        cdp085 = math.exp(float(np.clip(preds["log_CDp_085"], math.log(1e-4), math.log(0.10))))
        cases = [dict(
            mach=0.85, altitude_m=9500.0, aoa_deg=3.0, regime="subsonic", status="OK",
            CL=preds["CL_085"], CD_pressure=cdp085, CD_friction=float(cdf085),
            CD_total=cdp085 + float(cdf085), CMy=preds["CMy_085"],
        )]
        surr_av = {
            mk: dict(
                A_V_max_m2=max(8.0, preds[f"AV{mk}_max"]),
                nose_slope_max_m=max(0.25, preds[f"AV{mk}_nslope"]),
            )
            for mk in AV_MACH_STRS
        }
        return dict(
            design_id=design_id, geom_key=d19.geom_key(), full_key=d19.full_key(),
            status="OK", l0=l0.to_dict(), cases=cases, mach_derivatives=mach_derivs,
            mach_plane_av=dict(surrogate_av_features=surr_av),
        )

    def evaluate_19d_unit(self, u19: np.ndarray, task: ConcordeV2TLARTask) -> tuple[float, np.ndarray, float, dict[str, Any]]:
        d19 = ConcordeDesign19D.from_unit(u19)
        ev = self.predict_eval_record(d19)
        res = evaluate_concorde_v2_mission(ev, task, design_override=d19).to_dict()
        g = np.asarray(res["g"], dtype=np.float64)
        v = float(max(0.0, np.max(g)))
        y = float(res["fuel_burn_kg"]) if (res["is_feasible"] and res["fuel_burn_kg"] is not None) else float("nan")
        return y, g, v, res

    def save(self, path: Path) -> None:
        payload = dict(
            schema="concorde_v2_aero_boom_gp_16d_v2_ridge_te",
            generated_at=now_iso(),
            eval_te_gap=self.eval_te_gap,
            phys_feat_names=list(PHYS_FEAT_NAMES_8D),
            X_train=self.X_train.tolist(),
            models={k: m.to_state_dict() for k, m in self.models.items()},
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "ConcordeV2Surrogate16D":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        X = np.asarray(raw["X_train"], dtype=np.float64)
        models = {k: ARDMatern52GP16D.from_state_dict(X, sd) for k, sd in raw["models"].items()}
        return cls(X, models, eval_te_gap=float(raw.get("eval_te_gap", 0.0)))


def _worker_fit_one_target(args_t):
    k, U_geom, P_phys, TE_cov, y_all, folds = args_t
    n = len(y_all)
    use_te = not k.startswith("AV")
    M_full = build_ridge_features(U_geom, P_phys, TE_cov if use_te else None)
    M_no_te = build_ridge_features(U_geom, P_phys, None)

    oof_ctrl = np.full(n, np.nan, dtype=np.float64)
    oof_raw = np.full(n, np.nan, dtype=np.float64)
    for fi in range(len(folds)):
        val_idx = folds[fi]
        tr_idx = np.concatenate([folds[j] for j in range(len(folds)) if j != fi])
        gp = ARDMatern52GP16D(reg_ls=0.06, reg_os=0.04, n_iters=100, lr=0.08).fit(
            U_geom[tr_idx], y_all[tr_idx], M_lin=M_full[tr_idx], use_te=use_te
        )
        oof_ctrl[val_idx] = gp.predict(U_geom[val_idx], M_lin_q=M_full[val_idx])
        if use_te:
            # Marginal geometry-only OOF prediction (ignoring unknown validation Gmsh TE fallback tier)
            gp_raw = ARDMatern52GP16D(reg_ls=0.06, reg_os=0.04, n_iters=90, lr=0.08).fit(
                U_geom[tr_idx], y_all[tr_idx], M_lin=M_no_te[tr_idx], use_te=False
            )
            oof_raw[val_idx] = gp_raw.predict(U_geom[val_idx], M_lin_q=M_no_te[val_idx])
        else:
            oof_raw[val_idx] = oof_ctrl[val_idx]

    gp_full = ARDMatern52GP16D(reg_ls=0.06, reg_os=0.04, n_iters=140, lr=0.08).fit(
        U_geom, y_all, M_lin=M_full, use_te=use_te
    )
    return k, oof_ctrl, oof_raw, gp_full.to_state_dict()


def fit_and_audit_surrogate_cv_v2(
    eval_records: list[dict[str, Any]],
    n_folds: int = 5,
    seed: int = 20261226,
    workers: int = 12,
) -> tuple[ConcordeV2Surrogate16D, dict[str, Any]]:
    t0 = time.perf_counter()
    U_geom, P_phys, TE_cov, targets, ok_recs = extract_source_targets_v2(eval_records)
    n = len(ok_recs)
    rng = np.random.default_rng(seed)
    folds = np.array_split(rng.permutation(n), n_folds)

    oof_ctrl_preds: dict[str, np.ndarray] = {}
    oof_raw_preds: dict[str, np.ndarray] = {}
    full_models: dict[str, ARDMatern52GP16D] = {}
    per_target_cv: dict[str, dict[str, Any]] = {}

    work = [(k, U_geom, P_phys, TE_cov, y_all, folds) for k, y_all in targets.items()]
    with ProcessPoolExecutor(max_workers=min(workers, len(work))) as ex:
        for k, oof_c, oof_r, sd in ex.map(_worker_fit_one_target, work):
            oof_ctrl_preds[k] = oof_c
            oof_raw_preds[k] = oof_r
            full_models[k] = ARDMatern52GP16D.from_state_dict(U_geom, sd)

    for k, y_all in targets.items():
        m = np.isfinite(y_all) & np.isfinite(oof_ctrl_preds[k])
        yt, yp = y_all[m], oof_ctrl_preds[k][m]
        yp_raw = oof_raw_preds[k][m]
        r2 = 1.0 - float(np.sum((yt - yp) ** 2)) / max(float(np.sum((yt - np.mean(yt)) ** 2)), 1e-12)
        r2_raw = 1.0 - float(np.sum((yt - yp_raw) ** 2)) / max(float(np.sum((yt - np.mean(yt)) ** 2)), 1e-12)
        rmse = float(np.sqrt(np.mean((yt - yp) ** 2)))
        mae = float(np.mean(np.abs(yt - yp)))
        rho, _ = spearmanr(yt, yp)
        row = dict(
            n=int(np.sum(m)), r2=round(r2, 4), raw_no_te_r2=round(r2_raw, 4),
            rmse=round(rmse, 5), mae=round(mae, 5),
            spearman_rho=round(float(rho), 4) if np.isfinite(rho) else 0.0,
            ridge_alpha=round(float(full_models[k].ridge_alpha), 3),
            min_ard_ls=round(float(np.min(full_models[k].ls)), 3),
            median_ard_ls=round(float(np.median(full_models[k].ls)), 3),
        )
        if (k.startswith("M") and k.endswith("log_CD0_p")) or k == "log_CDp_085":
            ct, cp, cp_raw = np.exp(yt), np.exp(yp), np.exp(yp_raw)
            r2_lin = 1.0 - float(np.sum((ct - cp) ** 2)) / max(float(np.sum((ct - np.mean(ct)) ** 2)), 1e-12)
            row["phys_cd_r2"] = round(r2_lin, 4)
            row["phys_cd_rmse_counts"] = round(float(np.sqrt(np.mean((ct - cp) ** 2))) * 1e4, 2)
            row["raw_phys_cd_rmse_counts"] = round(float(np.sqrt(np.mean((ct - cp_raw) ** 2))) * 1e4, 2)
        per_target_cv[k] = row

    def _build_oof_evals(oof_map: dict[str, np.ndarray]) -> list[dict[str, Any]]:
        out = []
        alt_map = {"0.25": 0.0, "1.15": 10500.0, "1.50": iso_q_altitude_concorde_m(1.50),
                   "1.95": iso_q_altitude_concorde_m(1.95), "2.40": iso_q_altitude_concorde_m(2.40)}
        for i, ev in enumerate(ok_recs):
            d19 = ConcordeDesign19D.from_dict_compat(ev["l0"]["design_19d"])
            pf = compute_concorde_v2_planform(d19)
            sref, mac_m, x_le_mac, x_ref_mom = pf["S_ref_full_m2"], pf["mac_m"], pf["x_le_mac_m"], pf["x_ref_mom_m"]
            wet_full = float(ev["l0"]["geometry_metrics"].get("manifold_full_surface_area_m2", pf["est_full_wetted_area_m2"]))
            md = {}
            for mk in MULTI_AOA_MACHS:
                t_k, _, rho = su2v.isa_atmosphere(alt_map[mk])
                cdf, _, _ = su2v.skin_friction_cd(float(mk), t_k, rho, wet_full, sref, mac_m, form_factor=1.05)
                cl0 = float(oof_map[f"M{mk}_CL0"][i])
                cla = max(0.010, float(oof_map[f"M{mk}_CL_alpha"][i]))
                cd0_p = math.exp(float(np.clip(oof_map[f"M{mk}_log_CD0_p"][i], math.log(3e-4), math.log(0.15))))
                k_ind = math.exp(float(np.clip(oof_map[f"M{mk}_log_k_ind"][i], math.log(0.02), math.log(1.8))))
                x_ac_mac = float(np.clip(oof_map[f"M{mk}_x_ac_mac"][i], 0.15, 0.85))
                cmy_ac = float(oof_map[f"M{mk}_CMy_ac"][i])
                x_ac_m = x_le_mac + x_ac_mac * mac_m
                dcmy_dcl = (x_ref_mom - x_ac_m) / max(mac_m, 1.0)
                md[mk] = dict(
                    valid=True, CL0=cl0, CL_alpha_per_deg=cla,
                    CMy0=cmy_ac + dcmy_dcl * cl0, CMy_alpha_per_deg=dcmy_dcl * cla,
                    dCMy_dCL=dcmy_dcl, x_ac_m=x_ac_m,
                    CD0_pressure=cd0_p, CD0_total=cd0_p + float(cdf), k_induced_total=k_ind,
                )
            t95, _, rho95 = su2v.isa_atmosphere(9500.0)
            cdf085, _, _ = su2v.skin_friction_cd(0.85, t95, rho95, wet_full, sref, mac_m, form_factor=1.05)
            cdp085 = math.exp(float(np.clip(oof_map["log_CDp_085"][i], math.log(1e-4), math.log(0.10))))
            surr_av = {
                mk: dict(A_V_max_m2=max(8.0, float(oof_map[f"AV{mk}_max"][i])),
                         nose_slope_max_m=max(0.25, float(oof_map[f"AV{mk}_nslope"][i])))
                for mk in AV_MACH_STRS
            }
            out.append(dict(
                design_id=ev["design_id"], status="OK", l0=ev["l0"], mach_derivatives=md,
                mach_plane_av=dict(surrogate_av_features=surr_av),
                cases=[dict(mach=0.85, altitude_m=9500.0, aoa_deg=3.0, status="OK",
                            CL=float(oof_map["CL_085"][i]), CD_pressure=cdp085, CD_friction=float(cdf085),
                            CD_total=cdp085 + float(cdf085), CMy=float(oof_map["CMy_085"][i]))],
            ))
        return out

    oof_evals_ctrl = _build_oof_evals(oof_ctrl_preds)
    oof_evals_raw = _build_oof_evals(oof_raw_preds)
    fast_true = _fast_av_eval_records(ok_recs)

    audit_tasks = [
        ConcordeV2TLARTask("CV_M150_Short",   1.50, 5000.0, 10500.0, 2750.0, 112.0),
        ConcordeV2TLARTask("CV_M202_Nom",     2.02, 6200.0, 11000.0, 3500.0, 105.0),
        ConcordeV2TLARTask("CV_M202_LowBoom", 2.02, 5800.0, 10500.0, 3400.0,  80.0),
        ConcordeV2TLARTask("CV_M238_High",    2.38, 6600.0, 10500.0, 3550.0,  95.0),
    ]

    def _audit_mission_oof(oof_evals: list[dict[str, Any]]) -> dict[str, Any]:
        out = {}
        for tk in audit_tasks:
            f_t, f_p, b_t, b_p, feas_t, feas_p = [], [], [], [], [], []
            for ev_t, ev_p in zip(fast_true, oof_evals):
                rt = evaluate_concorde_v2_mission(ev_t, tk)
                rp = evaluate_concorde_v2_mission(ev_p, tk)
                feas_t.append(rt.is_feasible)
                feas_p.append(rp.is_feasible)
                if rt.fuel_burn_kg is not None and rp.fuel_burn_kg is not None and rt.closure_converged and rp.closure_converged:
                    f_t.append(rt.fuel_burn_kg); f_p.append(rp.fuel_burn_kg)
                    b_t.append(rt.boom_dp_max_pa); b_p.append(rp.boom_dp_max_pa)
            ft, fp = np.asarray(f_t), np.asarray(f_p)
            bt, bp = np.asarray(b_t), np.asarray(b_p)
            r2_f = 1.0 - float(np.sum((ft - fp) ** 2)) / max(float(np.sum((ft - np.mean(ft)) ** 2)), 1e-12)
            r2_b = 1.0 - float(np.sum((bt - bp) ** 2)) / max(float(np.sum((bt - np.mean(bt)) ** 2)), 1e-12)
            out[tk.task_id] = dict(
                n_closed=len(ft),
                fuel_r2=round(r2_f, 4),
                fuel_rmse_kg=round(float(np.sqrt(np.mean((ft - fp) ** 2))), 1),
                fuel_mape_pct=round(float(np.mean(np.abs(ft - fp) / np.maximum(ft, 1.0)) * 100.0), 2),
                fuel_spearman_rho=round(float(spearmanr(ft, fp)[0]), 4),
                boom_r2=round(r2_b, 4),
                boom_rmse_pa=round(float(np.sqrt(np.mean((bt - bp) ** 2))), 3),
                boom_mae_pa=round(float(np.mean(np.abs(bt - bp))), 3),
                boom_spearman_rho=round(float(spearmanr(bt, bp)[0]), 4),
                feasibility_match_acc=round(float(np.mean(np.asarray(feas_t) == np.asarray(feas_p))), 4),
            )
        return out

    oof_mission_cv = _audit_mission_oof(oof_evals_ctrl)
    oof_mission_cv_raw = _audit_mission_oof(oof_evals_raw)

    aero_r2s = [v["r2"] for k, v in per_target_cv.items() if not k.startswith("AV")]
    aero_r2s_raw = [v["raw_no_te_r2"] for k, v in per_target_cv.items() if not k.startswith("AV")]
    av_r2s = [v["r2"] for k, v in per_target_cv.items() if k.startswith("AV")]
    n_sharp = int(np.sum(TE_cov[:, 1] < 0.5))
    audit = dict(
        schema="concorde_v2_stage2_surrogate_cv_v2_ridge_te",
        generated_at=now_iso(),
        n_source_designs=n,
        n_sharp_te_designs=n_sharp,
        n_blunt_te_fallback_designs=n - n_sharp,
        n_folds=n_folds,
        elapsed_s=round(time.perf_counter() - t0, 2),
        surrogate_architecture="GCV-Ridge(16D_unit + 8D_exact_physics + 2D_te_gap_nuisance) + 16D_ARD_Matern52_GP_residual (evaluated at canonical sharp te_gap=0.0)",
        n_aero_targets=len(aero_r2s),
        n_av_boom_targets=len(av_r2s),
        mean_r2_aero=round(float(np.mean(aero_r2s)), 4),
        median_r2_aero=round(float(np.median(aero_r2s)), 4),
        mean_r2_aero_raw_no_te=round(float(np.mean(aero_r2s_raw)), 4),
        median_r2_aero_raw_no_te=round(float(np.median(aero_r2s_raw)), 4),
        mean_r2_av_boom=round(float(np.mean(av_r2s)), 4),
        median_r2_av_boom=round(float(np.median(av_r2s)), 4),
        per_target_cv=per_target_cv,
        end_to_end_mission_cv=oof_mission_cv,
        end_to_end_mission_cv_raw_no_te=oof_mission_cv_raw,
    )
    return ConcordeV2Surrogate16D(U_geom, full_models, eval_te_gap=0.0), audit


# ---------------------------------------------------------------------------
# Stage 2.2: Strict 5D-Isolated 172-Task 5-Layer Diagnostic Suite (d_w >= 0.14)
# ---------------------------------------------------------------------------
def _characterize_task_5d(eval_records: list[dict[str, Any]], tau_5d: np.ndarray, shift: HiddenShiftConfig = SHIFT_NOMINAL) -> dict[str, Any]:
    tk = ConcordeV2TLARTask(
        "probe", float(tau_5d[0]), float(tau_5d[1]), float(tau_5d[2]) * 1000.0,
        float(tau_5d[3]), float(tau_5d[4]), shift=shift,
    )
    n_ok = n_feas = 0
    dom_counts = {c: 0 for c in CONSTRAINT_NAMES_V2}
    best_fuel = float("inf")
    for ev in eval_records:
        if ev.get("status") != "OK":
            continue
        n_ok += 1
        r = evaluate_concorde_v2_mission(ev, tk)
        if r.is_feasible:
            n_feas += 1
            if r.fuel_burn_kg is not None and r.fuel_burn_kg < best_fuel:
                best_fuel = r.fuel_burn_kg
        elif r.dominant_constraint in dom_counts:
            dom_counts[r.dominant_constraint] += 1
    dom_c = max(dom_counts, key=lambda k: dom_counts[k]) if sum(dom_counts.values()) > 0 else "NONE"
    return dict(
        n_ok=n_ok, n_feas=n_feas, feas_rate=n_feas / max(n_ok, 1),
        dominant_constraint=dom_c, dom_counts=dom_counts,
        best_source_fuel_kg=(round(best_fuel, 1) if math.isfinite(best_fuel) else None),
    )


def _fast_av_eval_records(eval_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip 101-station curve arrays in favor of exact precomputed av_features -> 40x faster identical mission eval!"""
    out = []
    for ev in eval_records:
        if ev.get("status") != "OK":
            continue
        av_f = (ev.get("mach_plane_av") or {}).get("av_features")
        if av_f:
            out.append(dict(
                design_id=ev["design_id"], status="OK", l0=ev["l0"],
                cases=ev.get("cases", []), mach_derivatives=ev.get("mach_derivatives", {}),
                mach_plane_av=dict(surrogate_av_features=av_f),
            ))
        else:
            out.append(ev)
    return out


_W_OK_RECS: list[dict[str, Any]] = []


def _init_char_worker(ok_recs: list[dict[str, Any]]) -> None:
    global _W_OK_RECS
    _W_OK_RECS = ok_recs


def _worker_char_batch(pts: np.ndarray) -> list[dict[str, Any]]:
    return [_characterize_task_5d(_W_OK_RECS, pt) for pt in pts]


def build_172_task_suite_5d(
    eval_records: list[dict[str, Any]],
    min_sep_dw: float = 0.14,
    seed: int = 20261226,
    workers: int = 16,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    ok_recs = _fast_av_eval_records(eval_records)
    rng = np.random.default_rng(seed)

    lo, hi = CORE_5D_BOUNDS[:, 0], CORE_5D_BOUNDS[:, 1]
    sobol_core = Sobol(d=5, scramble=True, seed=seed).random(1024)
    core_pool = lo[None, :] + sobol_core * (hi - lo)[None, :]
    # Enrich all 5 constraint boundary corners inside the core box
    extra = []
    for _ in range(512):
        u = rng.uniform(0.0, 1.0, size=5)
        mode = int(rng.integers(0, 5))
        if mode == 0:    # g1: heavy payload + long range
            u[1] = rng.uniform(0.65, 1.0); u[2] = rng.uniform(0.65, 1.0)
        elif mode == 1:  # g2: high Mach + long range + tight boom
            u[0] = rng.uniform(0.65, 1.0); u[4] = rng.uniform(0.0, 0.45)
        elif mode == 2:  # g3: tight TOFL
            u[3] = rng.uniform(0.0, 0.25)
        elif mode == 3:  # g4: stab/ctrl at high/mid Mach with loose boom & TOFL
            u[0] = rng.uniform(0.50, 1.0); u[3] = rng.uniform(0.50, 1.0); u[4] = rng.uniform(0.55, 1.0)
        else:            # g5: tight sonic boom [80, 88] Pa
            u[4] = rng.uniform(0.0, 0.28)
        extra.append(lo + u * (hi - lo))
    core_pool = np.vstack([core_pool, np.asarray(extra)])

    print(f"[STAGE 2.2] Characterizing {len(core_pool)} core 5D TLAR candidates on {len(ok_recs)} real SU2 designs (workers={workers})...", flush=True)
    chunks = np.array_split(core_pool, min(workers, 16))
    core_meta: list[dict[str, Any]] = []
    with ProcessPoolExecutor(max_workers=min(workers, 16), initializer=_init_char_worker, initargs=(ok_recs,)) as ex:
        for res_chunk in ex.map(_worker_char_batch, chunks):
            core_meta.extend(res_chunk)

    def _far_enough(pt: np.ndarray, others: list[np.ndarray], thr: float) -> bool:
        if not others:
            return True
        return float(np.min(weighted_5d_dist(pt, np.asarray(others)))) >= thr

    # 1. Test_ID_24: covers ALL 5 physical constraint groups (g1..g5) & 3 feas tiers ([2-12%, 12-35%, 35-65%])
    # Exact quota: 5 groups x [2, 2, 1] or balanced 24 tasks across 5 groups x 3 tiers (g5 gets 6, g1..g4 get 4-5)
    selected_id: list[dict[str, Any]] = []
    id_pts: list[np.ndarray] = []
    tiers = [
        ("T1_Tight_2_12pct",  0.02, 0.12),
        ("T2_Mid_12_35pct",   0.12, 0.35),
        ("T3_Broad_35_65pct", 0.35, 0.65),
    ]
    quotas = {
        ("g1_tank_payload_closure", "T1_Tight_2_12pct"): 2, ("g1_tank_payload_closure", "T2_Mid_12_35pct"): 1, ("g1_tank_payload_closure", "T3_Broad_35_65pct"): 1,
        ("g2_transonic_cruise_prop", "T1_Tight_2_12pct"): 1, ("g2_transonic_cruise_prop", "T2_Mid_12_35pct"): 2, ("g2_transonic_cruise_prop", "T3_Broad_35_65pct"): 1,
        ("g3_tofl_vapp_tailstrike", "T1_Tight_2_12pct"): 2, ("g3_tofl_vapp_tailstrike", "T2_Mid_12_35pct"): 2, ("g3_tofl_vapp_tailstrike", "T3_Broad_35_65pct"): 1,
        ("g4_tailless_stab_ctrl", "T1_Tight_2_12pct"): 1, ("g4_tailless_stab_ctrl", "T2_Mid_12_35pct"): 2, ("g4_tailless_stab_ctrl", "T3_Broad_35_65pct"): 2,
        ("g5_sonic_boom", "T1_Tight_2_12pct"): 2, ("g5_sonic_boom", "T2_Mid_12_35pct"): 2, ("g5_sonic_boom", "T3_Broad_35_65pct"): 2,
    }
    for c_name in CONSTRAINT_NAMES_V2:
        for t_label, f_lo, f_hi in tiers:
            q_need = quotas[(c_name, t_label)]
            cands = [
                (i, core_pool[i], core_meta[i])
                for i in range(len(core_pool))
                if core_meta[i]["dominant_constraint"] == c_name and f_lo <= core_meta[i]["feas_rate"] <= f_hi
            ]
            if len(cands) < q_need:
                cands = [
                    (i, core_pool[i], core_meta[i])
                    for i in range(len(core_pool))
                    if core_meta[i]["dominant_constraint"] == c_name and core_meta[i]["n_feas"] >= 4
                ]
                cands.sort(key=lambda x: abs(x[2]["feas_rate"] - 0.5 * (f_lo + f_hi)))
            if len(cands) < q_need:
                cands = [
                    (i, core_pool[i], core_meta[i])
                    for i in range(len(core_pool))
                    if f_lo <= core_meta[i]["feas_rate"] <= f_hi and core_meta[i]["dom_counts"][c_name] > 0
                ]
                cands.sort(key=lambda x: -x[2]["dom_counts"][c_name])
            picked = 0
            for _, pt_c, meta_c in cands:
                if picked >= q_need:
                    break
                if _far_enough(pt_c, id_pts, 0.08):
                    tid = f"ID_{len(selected_id)+1:02d}_{c_name[:2]}_{t_label[:2]}"
                    selected_id.append(dict(
                        task_id=tid, split="Test_ID_24", stratum=f"{c_name}|{t_label}",
                        M_cr=round(float(pt_c[0]), 4), R_cr_km=round(float(pt_c[1]), 1),
                        m_pay_kg=round(float(pt_c[2]) * 1000.0, 1), TOFL_max_m=round(float(pt_c[3]), 1),
                        boom_max_pa=round(float(pt_c[4]), 2),
                        shift_name="nominal", source_stats=meta_c,
                    ))
                    id_pts.append(pt_c)
                    picked += 1

    # 2. Test_FastAdapt_12: 3 hidden shifts x 4 tasks in core box (isolated >= 0.14 from ID)
    selected_adapt: list[dict[str, Any]] = []
    adapt_pts: list[np.ndarray] = []
    shift_specs = [
        ("hot_high", SHIFT_HOT_HIGH, "FA_HotHigh"),
        ("tsfc_plus8", SHIFT_TSFC_DEG, "FA_TSFC8"),
        ("cg_half_trim", SHIFT_CG_HALF, "FA_CGHalf"),
    ]
    fa_cands_idx = [i for i in range(len(core_pool)) if 0.08 <= core_meta[i]["feas_rate"] <= 0.70]
    rng.shuffle(fa_cands_idx)
    for s_name, s_cfg, prefix in shift_specs:
        picked = 0
        for pass_mode in (0, 1):
            for idx_c in fa_cands_idx:
                if picked >= 4:
                    break
                pt_c = core_pool[idx_c]
                if not _far_enough(pt_c, id_pts, min_sep_dw) or not _far_enough(pt_c, adapt_pts, 0.08):
                    continue
                st_sh = _characterize_task_5d(ok_recs, pt_c, shift=s_cfg)
                st_nom = core_meta[idx_c]
                cond = (st_sh["n_feas"] >= 2 and st_sh["feas_rate"] < st_nom["feas_rate"] - 0.01) if pass_mode == 0 else (st_sh["n_feas"] >= 1)
                if cond:
                    picked += 1
                    selected_adapt.append(dict(
                        task_id=f"{prefix}_{picked:02d}", split="Test_FastAdapt_12", stratum=s_name,
                        M_cr=round(float(pt_c[0]), 4), R_cr_km=round(float(pt_c[1]), 1),
                        m_pay_kg=round(float(pt_c[2]) * 1000.0, 1), TOFL_max_m=round(float(pt_c[3]), 1),
                        boom_max_pa=round(float(pt_c[4]), 2),
                        shift_name=s_name, source_stats_nominal=st_nom, source_stats=st_sh,
                    ))
                    adapt_pts.append(pt_c)

    # 3. Test_OOD_16: 4 orthogonal extrapolation rings x 4 (Issue #38 Section 3.2!)
    # OOD-A LowMach [1.22, 1.35], OOD-B HighMach [2.25, 2.40], OOD-C LowBoom [72, 78] Pa, OOD-D Corner!
    selected_ood: list[dict[str, Any]] = []
    ood_pts: list[np.ndarray] = []
    ring_names = ("OOD_A_LowMach", "OOD_B_HighMach", "OOD_C_LowBoom", "OOD_D_Corner")
    for ring_name in ring_names:
        ring_picked = 0
        for attempt in range(600):
            if ring_picked >= 4:
                break
            if ring_name == "OOD_A_LowMach":
                pt = np.array([rng.uniform(1.22, 1.35), rng.uniform(4500.0, 6200.0), rng.uniform(9.0, 12.0), rng.uniform(2750.0, 3500.0), rng.uniform(90.0, 118.0)])
            elif ring_name == "OOD_B_HighMach":
                pt = np.array([rng.uniform(2.25, 2.40), rng.uniform(5200.0, 6800.0), rng.uniform(9.0, 11.5), rng.uniform(3100.0, 3600.0), rng.uniform(82.0, 108.0)])
            elif ring_name == "OOD_C_LowBoom":
                # Strict low-boom extrapolation 72-78 Pa at core Mach!
                pt = np.array([rng.uniform(1.65, 2.12), rng.uniform(4500.0, 6000.0), rng.uniform(9.0, 11.2), rng.uniform(3000.0, 3550.0), rng.uniform(72.0, 78.0)])
            else:
                if attempt % 2 == 0:
                    # High Mach + tight boom + long range corner
                    pt = np.array([rng.uniform(2.25, 2.38), rng.uniform(6200.0, 7200.0), rng.uniform(9.0, 11.0), rng.uniform(3200.0, 3600.0), rng.uniform(75.0, 82.0)])
                else:
                    # Low Mach + ultra-short TOFL corner
                    pt = np.array([rng.uniform(1.22, 1.36), rng.uniform(4500.0, 5600.0), rng.uniform(9.0, 11.5), rng.uniform(2400.0, 2680.0), rng.uniform(95.0, 118.0)])

            if not _far_enough(pt, id_pts + adapt_pts, min_sep_dw) or not _far_enough(pt, ood_pts, 0.08):
                continue
            st = _characterize_task_5d(ok_recs, pt)
            min_f = 2 if attempt < 350 else 1
            if st["n_feas"] >= min_f:
                ring_picked += 1
                selected_ood.append(dict(
                    task_id=f"{ring_name}_{ring_picked:02d}", split="Test_OOD_16", stratum=ring_name,
                    M_cr=round(float(pt[0]), 4), R_cr_km=round(float(pt[1]), 1),
                    m_pay_kg=round(float(pt[2]) * 1000.0, 1), TOFL_max_m=round(float(pt[3]), 1),
                    boom_max_pa=round(float(pt[4]), 2),
                    shift_name="nominal", source_stats=st,
                ))
                ood_pts.append(pt)

    # 4. Val_24 & Train_96: core Sobol tasks with >= 4 feasible source designs & strict d_w >= 0.14 from ALL test splits!
    all_test_pts = id_pts + adapt_pts + ood_pts
    selected_val: list[dict[str, Any]] = []
    val_pts: list[np.ndarray] = []
    selected_train: list[dict[str, Any]] = []
    train_pts: list[np.ndarray] = []

    extra_sobol = lo[None, :] + Sobol(d=5, scramble=True, seed=seed + 77).random(4096) * (hi - lo)[None, :]
    tv_pool = np.vstack([core_pool, extra_sobol])
    tv_meta_cache: dict[int, dict[str, Any]] = {i: core_meta[i] for i in range(len(core_meta))}

    def _get_meta(idx: int) -> dict[str, Any]:
        if idx not in tv_meta_cache:
            tv_meta_cache[idx] = _characterize_task_5d(ok_recs, tv_pool[idx])
        return tv_meta_cache[idx]

    for idx in range(len(tv_pool)):
        if len(selected_val) >= 24:
            break
        pt = tv_pool[idx]
        if not _far_enough(pt, all_test_pts, min_sep_dw) or not _far_enough(pt, val_pts, 0.08):
            continue
        st = _get_meta(idx)
        if st["n_feas"] >= 4:
            selected_val.append(dict(
                task_id=f"VAL_{len(selected_val)+1:02d}", split="Val_24", stratum=st["dominant_constraint"],
                M_cr=round(float(pt[0]), 4), R_cr_km=round(float(pt[1]), 1),
                m_pay_kg=round(float(pt[2]) * 1000.0, 1), TOFL_max_m=round(float(pt[3]), 1),
                boom_max_pa=round(float(pt[4]), 2),
                shift_name="nominal", source_stats=st,
            ))
            val_pts.append(pt)

    forbidden_for_train = all_test_pts + val_pts
    for idx in range(len(tv_pool)):
        if len(selected_train) >= 96:
            break
        pt = tv_pool[idx]
        if not _far_enough(pt, forbidden_for_train, min_sep_dw) or not _far_enough(pt, train_pts, 0.06):
            continue
        st = _get_meta(idx)
        if st["n_feas"] >= 4:
            selected_train.append(dict(
                task_id=f"TRN_{len(selected_train)+1:03d}", split="Train_96", stratum=st["dominant_constraint"],
                M_cr=round(float(pt[0]), 4), R_cr_km=round(float(pt[1]), 1),
                m_pay_kg=round(float(pt[2]) * 1000.0, 1), TOFL_max_m=round(float(pt[3]), 1),
                boom_max_pa=round(float(pt[4]), 2),
                shift_name="nominal", source_stats=st,
            ))
            train_pts.append(pt)

    # Audit exact 5D weighted transfer radii & isolation
    train_arr = np.asarray(train_pts, dtype=np.float64)
    val_arr = np.asarray(val_pts, dtype=np.float64)
    all_splits = {
        "Train_96": selected_train,
        "Val_24": selected_val,
        "Test_ID_24": selected_id,
        "Test_OOD_16": selected_ood,
        "Test_FastAdapt_12": selected_adapt,
    }
    isolation_audit: dict[str, float] = {}
    for sp_name, lst in all_splits.items():
        if not lst:
            continue
        pts_sp = np.array([[t["M_cr"], t["R_cr_km"], t["m_pay_kg"] / 1000.0, t["TOFL_max_m"], t["boom_max_pa"]] for t in lst])
        if sp_name != "Train_96":
            min_per_task = np.min(weighted_5d_dist(pts_sp, train_arr), axis=1)
            for t, dv in zip(lst, min_per_task):
                t["d_w_to_train_min"] = round(float(dv), 4)
            isolation_audit[f"min_dw_{sp_name}_vs_Train_96"] = round(float(np.min(min_per_task)), 4)
            isolation_audit[f"mean_dw_{sp_name}_vs_Train_96"] = round(float(np.mean(min_per_task)), 4)
        else:
            for t in lst:
                t["d_w_to_train_min"] = 0.0

    for sp_name in ("Test_ID_24", "Test_OOD_16", "Test_FastAdapt_12"):
        pts_sp = np.array([[t["M_cr"], t["R_cr_km"], t["m_pay_kg"] / 1000.0, t["TOFL_max_m"], t["boom_max_pa"]] for t in all_splits[sp_name]])
        isolation_audit[f"min_dw_{sp_name}_vs_Val_24"] = round(float(np.min(weighted_5d_dist(pts_sp, val_arr))), 4)

    return dict(
        schema="concorde_v2_172_tasks_5d_5layer_v1",
        generated_at=now_iso(),
        total_tasks=sum(len(v) for v in all_splits.values()),
        counts={k: len(v) for k, v in all_splits.items()},
        min_sep_dw_target=min_sep_dw,
        isolation_audit=isolation_audit,
        core_5d_bounds=CORE_5D_BOUNDS.tolist(),
        dist_5d_weights=DIST_5D_WEIGHTS.tolist(),
        elapsed_s=round(time.perf_counter() - t0, 2),
        splits=all_splits,
    )


def task_dict_to_obj_v2(td: dict[str, Any]) -> ConcordeV2TLARTask:
    return ConcordeV2TLARTask(
        task_id=str(td["task_id"]),
        M_cr=float(td["M_cr"]),
        R_cr_km=float(td["R_cr_km"]),
        m_pay_kg=float(td["m_pay_kg"]),
        TOFL_max_m=float(td["TOFL_max_m"]),
        boom_max_pa=float(td["boom_max_pa"]),
        split=str(td.get("split", "concorde_v2")),
        shift=SHIFT_MAP_V2.get(str(td.get("shift_name", "nominal")), SHIFT_NOMINAL),
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 2.1 & 2.2: 16D ARD GP Aero+Boom Surrogate CV + 5D 172-Task Suite")
    ap.add_argument("--eval-dir", type=Path, default=HERE / "runs" / "source240" / "evals")
    ap.add_argument("--val-dir", type=Path, default=HERE / "validation")
    ap.add_argument("--n-folds", type=int, default=5)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--skip-cv", action="store_true", help="Skip Stage 2.1 if already saved on disk")
    args = ap.parse_args()

    eval_files = sorted(args.eval_dir.glob("CON240_*.json"))
    assert len(eval_files) >= 50, f"Expected Stage 1 evals in {args.eval_dir}, found {len(eval_files)}"
    eval_records = [json.loads(p.read_text(encoding="utf-8")) for p in eval_files]

    if not args.skip_cv or not (args.val_dir / "stage2_aero_boom_gp_16d.json").is_file():
        print(f"[STAGE 2.1] Fitting 16D ARD Matérn-5/2 GP aero+boom surrogate on {len(eval_records)} equal-area configs ({args.n_folds}-fold CV)...", flush=True)
        surr, cv_audit = fit_and_audit_surrogate_cv_v2(eval_records, n_folds=args.n_folds, workers=args.workers)
        surr.save(args.val_dir / "stage2_aero_boom_gp_16d.json")
        (args.val_dir / "stage2_surrogate_cv_audit_v2.json").write_text(json.dumps(cv_audit, indent=2), encoding="utf-8")

        print("\n=== STAGE 2.1 16D AERO + BOOM GP 5-FOLD CV SUMMARY ===", flush=True)
        print(f"  Aero ({cv_audit['n_aero_targets']} tgts): mean R^2={cv_audit['mean_r2_aero']} | median R^2={cv_audit['median_r2_aero']}", flush=True)
        print(f"  Boom AV ({cv_audit['n_av_boom_targets']} tgts): mean R^2={cv_audit['mean_r2_av_boom']} | median R^2={cv_audit['median_r2_av_boom']}", flush=True)
        print("  End-to-end mission & boom CV:", json.dumps(cv_audit["end_to_end_mission_cv"], indent=2), flush=True)
    else:
        print("[STAGE 2.1] Reusing existing stage2_aero_boom_gp_16d.json on disk (--skip-cv).", flush=True)

    print("\n[STAGE 2.2] Constructing strict 5D-isolated 172-task 5-layer suite (d_w >= 0.14)...", flush=True)
    suite = build_172_task_suite_5d(eval_records, min_sep_dw=0.14, workers=args.workers)
    (args.val_dir / "tasks_172_concorde_v2.json").write_text(json.dumps(suite, indent=2), encoding="utf-8")
    print(f"  Total tasks = {suite['total_tasks']} | Counts = {suite['counts']} | wall={suite['elapsed_s']}s", flush=True)
    print("  Isolation audit:", json.dumps(suite["isolation_audit"], indent=2), flush=True)


if __name__ == "__main__":
    main()
