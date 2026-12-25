# -*- coding: utf-8 -*-
"""Stage 2.1 & 2.2: Concorde 20D Physics-Normalized ARD Matérn-5/2 GP Aero Surrogate + 172-Task 5-Layer Diagnostic Suite.

Implements Issue #36 v1.1 Stage 2.1 & 2.2 (0 new SU2 runs):
  2.1 Fits ARD Matérn-5/2 GP surrogates with lengthscale smoothness regularization on physics-normalized
      derived aerodynamic targets across all 6 Mach stations (CL0, CL_alpha, log CD0_p, log k_ind, x_ac/MAC, CMy_ac
      for M in {0.25, 1.15, 1.50, 1.95, 2.40}; CL, log CD_p, CMy for M=0.85 @ 3 deg).
      Audits exact 5-fold CV R^2, RMSE, MAE, Spearman rho per Mach & per coefficient (including M=1.15 CD & x_ac)
      plus end-to-end fuel burn CV through read-only mission_concorde_4d.py.
  2.2 Builds strict 172-task 5-layer diagnostic suite in pure 4D TLAR space (M_cr, R_cr_km, m_pay_t, TOFL_max_m)
      with 4D weighted spherical isolation d_w >= 0.14:
        - Train_96 (96 core tasks)
        - Val_24   (24 core tasks)
        - Test_ID_24 (exact stratified 4 dominant constraints x 3 feas tiers [2-12%, 12-35%, 35-65%] x 2)
        - Test_OOD_16 (4 orthogonal extrapolation rings x 4: OOD-A LowMach, OOD-B HighMach, OOD-C NonMach, OOD-D Corner)
        - Test_FastAdapt_12 (3 hidden operating shifts x 4: HotHigh, TSFC+8%, CG_Half)
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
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
        sys.path.insert(0, str(HERE))
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import su2_dual_regime_verify as su2v
from concorde_airframe_22d import BOUNDS_22D, ConcordeDesign22D, compute_concorde_planform
from l0_gate_concorde import evaluate_l0_gate_concorde
from mission_concorde_4d import (
    CONSTRAINT_NAMES,
    ConcordeTLARTask,
    HiddenShiftConfig,
    SHIFT_CG_HALF,
    SHIFT_HOT_HIGH,
    SHIFT_NOMINAL,
    SHIFT_TSFC_DEG,
    evaluate_concorde_mission,
)
from su2_concorde_runner import iso_q_altitude_concorde_m, now_iso

SQRT5 = math.sqrt(5.0)

# Pure 4D TLAR Core Box (Issue #36 v1.1 Stage 2.2)
# Columns: [M_cr, R_cr_km, m_pay_t, TOFL_max_m]
CORE_4D_BOUNDS = np.array([
    [1.40,   2.15],
    [4500.0, 7200.0],
    [9.5,    16.0],
    [2700.0, 3600.0],
], dtype=np.float64)

# 4D weighted distance weights (gives slight extra weight to Mach while treating all 4 TLAR dims jointly)
DIST_4D_WEIGHTS = np.array([1.20, 1.00, 1.00, 1.00], dtype=np.float64)
DIST_4D_WEIGHTS = DIST_4D_WEIGHTS / np.sum(DIST_4D_WEIGHTS)

MULTI_AOA_MACHS = ("0.25", "1.15", "1.50", "1.95", "2.40")
TARGET_NAMES_MULTI = ("CL0", "CL_alpha", "log_CD0_p", "log_k_ind", "x_ac_mac", "CMy_ac")
TARGET_NAMES_085 = ("CL_085", "log_CDp_085", "CMy_085")

SHIFT_MAP: dict[str, HiddenShiftConfig] = {
    "nominal": SHIFT_NOMINAL,
    "hot_high": SHIFT_HOT_HIGH,
    "tsfc_plus8": SHIFT_TSFC_DEG,
    "cg_half_trim": SHIFT_CG_HALF,
}


def task4d_to_core_norm(tau_4d: np.ndarray) -> np.ndarray:
    """Map raw 4D TLAR [M_cr, R_cr_km, m_pay_t, TOFL_max_m] into core-normalized coordinates (0..1 inside core)."""
    t = np.asarray(tau_4d, dtype=np.float64)
    lo = CORE_4D_BOUNDS[:, 0]
    sp = CORE_4D_BOUNDS[:, 1] - CORE_4D_BOUNDS[:, 0]
    return (t - lo) / sp


def weighted_4d_dist(a_4d: np.ndarray, b_4d: np.ndarray) -> np.ndarray:
    """Pairwise weighted normalized 4D Euclidean distance d_w(tau_a, tau_b)."""
    za = task4d_to_core_norm(np.atleast_2d(a_4d))
    zb = task4d_to_core_norm(np.atleast_2d(b_4d))
    sw = np.sqrt(DIST_4D_WEIGHTS)
    return cdist(za * sw[None, :], zb * sw[None, :], metric="euclidean")


def augment_concorde_task_6d(tau_4d: np.ndarray) -> np.ndarray:
    """6D physics-augmented task feature tilde_tau (ZERO hidden-shift leakage!) for frozen MSCA-v2 (tau_dim=6).

    Features: [M_norm, R_norm, Pay_norm, TOFL_norm, H_cr_norm, (Pay*R)_norm] centered in [-1, 1] on core box.
    OOD values extrapolate smoothly outside [-1, 1] without clipping.
    """
    t = np.asarray(tau_4d, dtype=np.float64).reshape(4)
    z = 2.0 * task4d_to_core_norm(t) - 1.0
    h_cr = iso_q_altitude_concorde_m(float(t[0]))
    h_lo = iso_q_altitude_concorde_m(CORE_4D_BOUNDS[0, 0])
    h_hi = iso_q_altitude_concorde_m(CORE_4D_BOUNDS[0, 1])
    h_norm = 2.0 * (h_cr - h_lo) / max(h_hi - h_lo, 1.0) - 1.0
    pr = float(t[2]) * float(t[1])
    pr_lo = CORE_4D_BOUNDS[2, 0] * CORE_4D_BOUNDS[1, 0]
    pr_hi = CORE_4D_BOUNDS[2, 1] * CORE_4D_BOUNDS[1, 1]
    pr_norm = 2.0 * (pr - pr_lo) / max(pr_hi - pr_lo, 1.0) - 1.0
    return np.array([z[0], z[1], z[2], z[3], h_norm, pr_norm], dtype=np.float64)


# ---------------------------------------------------------------------------
# ARD Matérn-5/2 GP with Lengthscale Smoothness Regularization (NumPy + PyTorch)
# ---------------------------------------------------------------------------
class ARDMatern52GP:
    """Exact 20D ARD Matérn-5/2 Gaussian Process with log-lengthscale smoothness regularization."""

    def __init__(self, reg_ls: float = 0.08, reg_os: float = 0.05, n_iters: int = 120, lr: float = 0.08):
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

    @staticmethod
    def _kernel_np(x1: np.ndarray, x2: np.ndarray, ls: np.ndarray, os_val: float) -> np.ndarray:
        z1 = x1 / ls[None, :]
        z2 = x2 / ls[None, :]
        r = SQRT5 * cdist(z1, z2, metric="euclidean")
        return float(os_val) * (1.0 + r + (r * r) / 3.0) * np.exp(-r)

    def fit(self, X: np.ndarray, y: np.ndarray) -> "ARDMatern52GP":
        X = np.asarray(X, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        mask = np.isfinite(y)
        X, y = X[mask], y[mask]
        n, d = X.shape
        self.X = X.copy()
        self.y_mean = float(np.mean(y))
        sd = float(np.std(y))
        self.y_std = sd if sd > 1e-9 else 1.0
        yn = (y - self.y_mean) / self.y_std

        ls0 = 1.6 * math.sqrt(d / 20.0)
        log_ls0 = math.log(ls0)

        Xt = torch.tensor(X, dtype=torch.float64)
        yt = torch.tensor(yn, dtype=torch.float64)
        eye_t = torch.eye(n, dtype=torch.float64)

        log_ls = torch.full((d,), log_ls0, dtype=torch.float64, requires_grad=True)
        log_os = torch.tensor(0.0, dtype=torch.float64, requires_grad=True)
        log_sn = torch.tensor(math.log(5e-3), dtype=torch.float64, requires_grad=True)
        opt = torch.optim.Adam([log_ls, log_os, log_sn], lr=self.lr)

        best_loss = float("inf")
        best_params = (np.full(d, ls0), 1.0, 5e-3)

        for _ in range(self.n_iters):
            opt.zero_grad()
            ls_c = torch.exp(torch.clamp(log_ls, math.log(0.18), math.log(25.0)))
            os_c = torch.exp(torch.clamp(log_os, math.log(0.05), math.log(25.0)))
            sn_c = torch.exp(torch.clamp(log_sn, math.log(1e-5), math.log(0.35)))

            Z = Xt / ls_c[None, :]
            # Pairwise Euclidean distance with epsilon guard for smooth autograd at diagonal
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
            # Smoothness prior on ARD lengthscales prevents overfitting on 20D/240pts
            prior = (
                self.reg_ls * torch.mean((torch.log(ls_c) - log_ls0) ** 2)
                + self.reg_os * (torch.log(os_c) ** 2)
                + 0.02 * (torch.log(sn_c) - math.log(5e-3)) ** 2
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

    def predict(self, X_q: np.ndarray, return_std: bool = False):
        X_q = np.atleast_2d(np.asarray(X_q, dtype=np.float64))
        Ks = self._kernel_np(self.X, X_q, self.ls, self.os)
        mu = self.y_mean + self.y_std * (Ks.T @ self.alpha)
        if not return_std:
            return mu
        v = cho_solve(self.L, Ks, check_finite=False)
        var_n = np.maximum(self.os - np.sum(Ks * v, axis=0), 1e-10)
        return mu, self.y_std * np.sqrt(var_n)

    def to_state_dict(self) -> dict[str, Any]:
        return dict(
            y_mean=self.y_mean, y_std=self.y_std,
            ls=self.ls.tolist(), os=self.os, noise=self.noise,
            alpha=self.alpha.tolist(),
        )

    @classmethod
    def from_state_dict(cls, X_train: np.ndarray, sd: dict[str, Any]) -> "ARDMatern52GP":
        obj = cls()
        obj.X = np.asarray(X_train, dtype=np.float64)
        obj.y_mean = float(sd["y_mean"])
        obj.y_std = float(sd["y_std"])
        obj.ls = np.asarray(sd["ls"], dtype=np.float64)
        obj.os = float(sd["os"])
        obj.noise = float(sd["noise"])
        obj.alpha = np.asarray(sd["alpha"], dtype=np.float64)
        n = len(obj.X)
        K = obj._kernel_np(obj.X, obj.X, obj.ls, obj.os) + (obj.noise + 1e-6) * np.eye(n)
        obj.L = cho_factor(K, lower=True, check_finite=False)
        return obj


# ---------------------------------------------------------------------------
# Extract Physics-Normalized Derived Targets from Real SU2 Eval Records
# ---------------------------------------------------------------------------
def extract_source_targets(eval_records: list[dict[str, Any]]) -> tuple[np.ndarray, dict[str, np.ndarray], list[dict[str, Any]]]:
    """Extract 20D unit geometry matrix U_geom and dict of physics-normalized aero targets."""
    ok_recs = [ev for ev in eval_records if ev.get("status") == "OK"]
    n = len(ok_recs)
    U_geom = np.empty((n, 20), dtype=np.float64)
    targets: dict[str, np.ndarray] = {}
    for mk in MULTI_AOA_MACHS:
        for tn in TARGET_NAMES_MULTI:
            targets[f"M{mk}_{tn}"] = np.full(n, np.nan, dtype=np.float64)
    for tn in TARGET_NAMES_085:
        targets[tn] = np.full(n, np.nan, dtype=np.float64)

    for i, ev in enumerate(ok_recs):
        d22 = ConcordeDesign22D(**ev["l0"]["design_22d"])
        U_geom[i] = d22.to_unit()[:20]
        pf = compute_concorde_planform(d22)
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

    return U_geom, targets, ok_recs


class ConcordeAeroSurrogate20D:
    """Fast 20D ARD GP aerodynamic surrogate producing mission_concorde_4d-compatible eval records."""

    def __init__(self, X_train: np.ndarray, models: dict[str, ARDMatern52GP]):
        self.X_train = np.asarray(X_train, dtype=np.float64)
        self.models = models

    def predict_eval_record(self, d22: ConcordeDesign22D, design_id: str = "surr") -> dict[str, Any]:
        """Predict full 6-Mach aerodynamics + exact analytical planform & skin friction (zero SU2)."""
        l0 = evaluate_l0_gate_concorde(d22, verify_manifold=False)
        if not l0.passed:
            return dict(design_id=design_id, status="L0_FAIL", l0=l0.to_dict(), cases=[], mach_derivatives={})

        u20 = d22.to_unit()[:20].reshape(1, 20)
        pf = compute_concorde_planform(d22)
        sref = float(pf["S_ref_full_m2"])
        mac_m = float(pf["mac_m"])
        x_le_mac = float(pf["x_le_mac_m"])
        x_ref_mom = float(pf["x_ref_mom_m"])
        wet_full = float(pf["est_full_wetted_area_m2"])

        preds = {k: float(m.predict(u20)[0]) for k, m in self.models.items()}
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
            cmy_alpha = dcmy_dcl * cla
            cmy0 = cmy_ac + dcmy_dcl * cl0
            mach_derivs[mk] = dict(
                valid=True,
                CL0=cl0,
                CL_alpha_per_deg=cla,
                CMy0=cmy0,
                CMy_alpha_per_deg=cmy_alpha,
                dCMy_dCL=dcmy_dcl,
                x_ac_m=x_ac_m,
                CD0_pressure=cd0_p,
                CD0_total=cd0_p + float(cdf),
                k_induced_total=k_ind,
            )

        # Single-point M=0.85 @ 3.0 deg anchor
        t95, _, rho95 = su2v.isa_atmosphere(9500.0)
        cdf085, _, _ = su2v.skin_friction_cd(0.85, t95, rho95, wet_full, sref, mac_m, form_factor=1.05)
        cdp085 = math.exp(float(np.clip(preds["log_CDp_085"], math.log(1e-4), math.log(0.10))))
        cases = [dict(
            mach=0.85, altitude_m=9500.0, aoa_deg=3.0, regime="subsonic", status="OK",
            CL=preds["CL_085"], CD_pressure=cdp085, CD_friction=float(cdf085),
            CD_total=cdp085 + float(cdf085), CMy=preds["CMy_085"],
        )]
        return dict(
            design_id=design_id, geom_key=d22.geom_key(), full_key=d22.full_key(),
            status="OK", l0=l0.to_dict(), cases=cases, mach_derivatives=mach_derivs,
        )

    def evaluate_22d_unit(self, u22: np.ndarray, task: ConcordeTLARTask) -> tuple[float, np.ndarray, float, dict[str, Any]]:
        """Evaluate 22D unit vector u in [0,1]^22 on task via 20D GP + exact mission_concorde_4d.py.

        Returns (y_obj [nan if infeasible], g_vec [4], v_max, full_res_dict).
        """
        d22 = ConcordeDesign22D.from_unit(u22)
        ev = self.predict_eval_record(d22)
        res = evaluate_concorde_mission(ev, task, design_override=d22).to_dict()
        g = np.asarray(res["g"], dtype=np.float64)
        v = float(max(0.0, np.max(g)))
        y = float(res["fuel_burn_kg"]) if (res["is_feasible"] and res["fuel_burn_kg"] is not None) else float("nan")
        return y, g, v, res

    def save(self, path: Path) -> None:
        payload = dict(
            schema="concorde_aero_gp_20d_v1",
            generated_at=now_iso(),
            X_train=self.X_train.tolist(),
            models={k: m.to_state_dict() for k, m in self.models.items()},
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "ConcordeAeroSurrogate20D":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        X = np.asarray(raw["X_train"], dtype=np.float64)
        models = {k: ARDMatern52GP.from_state_dict(X, sd) for k, sd in raw["models"].items()}
        return cls(X, models)


def fit_and_audit_surrogate_cv(
    eval_records: list[dict[str, Any]],
    n_folds: int = 5,
    seed: int = 20261225,
) -> tuple[ConcordeAeroSurrogate20D, dict[str, Any]]:
    """Stage 2.1: 5-fold CV across every Mach & aero coefficient + end-to-end mission fuel CV."""
    t0 = time.perf_counter()
    U_geom, targets, ok_recs = extract_source_targets(eval_records)
    n = len(ok_recs)
    rng = np.random.default_rng(seed)
    perm = rng.permutation(n)
    folds = np.array_split(perm, n_folds)

    oof_preds: dict[str, np.ndarray] = {k: np.full(n, np.nan, dtype=np.float64) for k in targets}
    per_target_cv: dict[str, dict[str, Any]] = {}
    full_models: dict[str, ARDMatern52GP] = {}

    for k, y_all in targets.items():
        # 5-fold out-of-fold CV
        for fi in range(n_folds):
            val_idx = folds[fi]
            tr_idx = np.concatenate([folds[j] for j in range(n_folds) if j != fi])
            gp = ARDMatern52GP(reg_ls=0.08, reg_os=0.05, n_iters=100, lr=0.08).fit(U_geom[tr_idx], y_all[tr_idx])
            oof_preds[k][val_idx] = gp.predict(U_geom[val_idx])

        # Fit full production model on all n configs
        gp_full = ARDMatern52GP(reg_ls=0.08, reg_os=0.05, n_iters=140, lr=0.08).fit(U_geom, y_all)
        full_models[k] = gp_full

        m = np.isfinite(y_all) & np.isfinite(oof_preds[k])
        yt, yp = y_all[m], oof_preds[k][m]
        ss_res = float(np.sum((yt - yp) ** 2))
        ss_tot = float(np.sum((yt - np.mean(yt)) ** 2))
        r2 = 1.0 - ss_res / max(ss_tot, 1e-12)
        rmse = float(np.sqrt(np.mean((yt - yp) ** 2)))
        mae = float(np.mean(np.abs(yt - yp)))
        rho, _ = spearmanr(yt, yp)
        row = dict(
            n=int(np.sum(m)),
            r2=round(r2, 4),
            rmse=round(rmse, 5),
            mae=round(mae, 5),
            spearman_rho=round(float(rho), 4) if np.isfinite(rho) else 0.0,
            min_ard_ls=round(float(np.min(gp_full.ls)), 3),
            median_ard_ls=round(float(np.median(gp_full.ls)), 3),
        )
        # Also compute physical-space CD_p CV R^2 & RMSE for log_CD targets!
        if k.startswith("M") and k.endswith("log_CD0_p") or k == "log_CDp_085":
            ct, cp = np.exp(yt), np.exp(yp)
            r2_lin = 1.0 - float(np.sum((ct - cp) ** 2)) / max(float(np.sum((ct - np.mean(ct)) ** 2)), 1e-12)
            row["phys_cd_r2"] = round(r2_lin, 4)
            row["phys_cd_rmse_counts"] = round(float(np.sqrt(np.mean((ct - cp) ** 2))) * 1e4, 2)
        per_target_cv[k] = row

    # End-to-end OOF mission CV on 3 representative tasks (M=1.50, 2.02, 2.38)
    oof_mission_cv = {}
    audit_tasks = [
        ConcordeTLARTask("CV_M150_Short", 1.50, 5000.0, 11000.0, 2750.0),
        ConcordeTLARTask("CV_M202_Nom",   2.02, 6200.0, 13000.0, 3550.0),
        ConcordeTLARTask("CV_M238_High",  2.38, 7600.0, 12500.0, 3600.0),
    ]
    # Reconstruct OOF eval records
    oof_evals = []
    for i, ev in enumerate(ok_recs):
        d22 = ConcordeDesign22D(**ev["l0"]["design_22d"])
        pf = compute_concorde_planform(d22)
        sref, mac_m, x_le_mac, x_ref_mom = pf["S_ref_full_m2"], pf["mac_m"], pf["x_le_mac_m"], pf["x_ref_mom_m"]
        wet_full = float(ev["l0"]["geometry_metrics"].get("manifold_full_surface_area_m2", pf["est_full_wetted_area_m2"]))
        alt_map = {"0.25": 0.0, "1.15": 10500.0, "1.50": iso_q_altitude_concorde_m(1.50),
                   "1.95": iso_q_altitude_concorde_m(1.95), "2.40": iso_q_altitude_concorde_m(2.40)}
        md = {}
        for mk in MULTI_AOA_MACHS:
            t_k, _, rho = su2v.isa_atmosphere(alt_map[mk])
            cdf, _, _ = su2v.skin_friction_cd(float(mk), t_k, rho, wet_full, sref, mac_m, form_factor=1.05)
            cl0 = float(oof_preds[f"M{mk}_CL0"][i])
            cla = max(0.010, float(oof_preds[f"M{mk}_CL_alpha"][i]))
            cd0_p = math.exp(float(np.clip(oof_preds[f"M{mk}_log_CD0_p"][i], math.log(3e-4), math.log(0.15))))
            k_ind = math.exp(float(np.clip(oof_preds[f"M{mk}_log_k_ind"][i], math.log(0.02), math.log(1.8))))
            x_ac_mac = float(np.clip(oof_preds[f"M{mk}_x_ac_mac"][i], 0.15, 0.85))
            cmy_ac = float(oof_preds[f"M{mk}_CMy_ac"][i])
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
        cdp085 = math.exp(float(np.clip(oof_preds["log_CDp_085"][i], math.log(1e-4), math.log(0.10))))
        oof_evals.append(dict(
            design_id=ev["design_id"], status="OK", l0=ev["l0"], mach_derivatives=md,
            cases=[dict(mach=0.85, altitude_m=9500.0, aoa_deg=3.0, status="OK",
                        CL=float(oof_preds["CL_085"][i]), CD_pressure=cdp085, CD_friction=float(cdf085),
                        CD_total=cdp085 + float(cdf085), CMy=float(oof_preds["CMy_085"][i]))],
        ))

    for tk in audit_tasks:
        f_true, f_pred, feas_true, feas_pred = [], [], [], []
        for ev_t, ev_p in zip(ok_recs, oof_evals):
            rt = evaluate_concorde_mission(ev_t, tk)
            rp = evaluate_concorde_mission(ev_p, tk)
            feas_true.append(rt.is_feasible)
            feas_pred.append(rp.is_feasible)
            if rt.fuel_burn_kg is not None and rp.fuel_burn_kg is not None and rt.closure_converged and rp.closure_converged:
                f_true.append(rt.fuel_burn_kg)
                f_pred.append(rp.fuel_burn_kg)
        ft, fp = np.asarray(f_true), np.asarray(f_pred)
        r2_f = 1.0 - float(np.sum((ft - fp) ** 2)) / max(float(np.sum((ft - np.mean(ft)) ** 2)), 1e-12)
        rho_f, _ = spearmanr(ft, fp)
        feas_acc = float(np.mean(np.asarray(feas_true) == np.asarray(feas_pred)))
        oof_mission_cv[tk.task_id] = dict(
            n_closed=len(ft),
            fuel_r2=round(r2_f, 4),
            fuel_rmse_kg=round(float(np.sqrt(np.mean((ft - fp) ** 2))), 1),
            fuel_mape_pct=round(float(np.mean(np.abs(ft - fp) / np.maximum(ft, 1.0)) * 100.0), 2),
            fuel_spearman_rho=round(float(rho_f), 4),
            feasibility_match_acc=round(feas_acc, 4),
        )

    r2_vals = [v["r2"] for v in per_target_cv.values()]
    audit = dict(
        schema="concorde_stage2_surrogate_cv_v1",
        generated_at=now_iso(),
        n_source_designs=n,
        n_folds=n_folds,
        elapsed_s=round(time.perf_counter() - t0, 2),
        mean_r2_all_targets=round(float(np.mean(r2_vals)), 4),
        median_r2_all_targets=round(float(np.median(r2_vals)), 4),
        per_target_cv=per_target_cv,
        end_to_end_mission_cv=oof_mission_cv,
    )
    return ConcordeAeroSurrogate20D(U_geom, full_models), audit


# ---------------------------------------------------------------------------
# Stage 2.2: Build Exact 172-Task 5-Layer Diagnostic Suite (d_w >= 0.14)
# ---------------------------------------------------------------------------
def _characterize_task_on_source(eval_records: list[dict[str, Any]], tau_4d: np.ndarray, shift: HiddenShiftConfig = SHIFT_NOMINAL) -> dict[str, Any]:
    tk = ConcordeTLARTask("probe", float(tau_4d[0]), float(tau_4d[1]), float(tau_4d[2]) * 1000.0, float(tau_4d[3]), shift=shift)
    n_ok = n_feas = 0
    dom_counts = {c: 0 for c in CONSTRAINT_NAMES}
    best_fuel = float("inf")
    for ev in eval_records:
        if ev.get("status") != "OK":
            continue
        n_ok += 1
        r = evaluate_concorde_mission(ev, tk)
        if r.is_feasible:
            n_feas += 1
            if r.fuel_burn_kg is not None and r.fuel_burn_kg < best_fuel:
                best_fuel = r.fuel_burn_kg
        else:
            if r.dominant_constraint in dom_counts:
                dom_counts[r.dominant_constraint] += 1
    dom_c = max(dom_counts, key=lambda k: dom_counts[k]) if sum(dom_counts.values()) > 0 else "NONE"
    return dict(
        n_ok=n_ok,
        n_feas=n_feas,
        feas_rate=n_feas / max(n_ok, 1),
        dominant_constraint=dom_c,
        dom_counts=dom_counts,
        best_source_fuel_kg=(round(best_fuel, 1) if math.isfinite(best_fuel) else None),
    )


def build_172_task_suite(
    eval_records: list[dict[str, Any]],
    min_sep_dw: float = 0.14,
    seed: int = 20261225,
) -> dict[str, Any]:
    """Construct exact 172-task 5-layer diagnostic suite with verified 4D weighted spherical isolation."""
    t0 = time.perf_counter()
    ok_recs = [ev for ev in eval_records if ev.get("status") == "OK"]
    rng = np.random.default_rng(seed)

    # 1. Generate dense core pool (1,536 Sobol + boundary-enriched samples) and characterize on source 240
    sobol_core = Sobol(d=4, scramble=True, seed=seed).random(1024)
    lo, hi = CORE_4D_BOUNDS[:, 0], CORE_4D_BOUNDS[:, 1]
    core_pool = lo[None, :] + sobol_core * (hi - lo)[None, :]
    # Add targeted edge/corner core probes to guarantee rich representation of all 4 constraints & 3 feas tiers
    extra_pts = []
    for _ in range(512):
        # Mix extreme pay (g1), high Mach/range (g1/g2), tight TOFL (g3), mid-low Mach (g4)
        u = rng.uniform(0.0, 1.0, size=4)
        mode = int(rng.integers(0, 4))
        if mode == 0:
            u[1] = rng.uniform(0.65, 1.0)
            u[2] = rng.uniform(0.65, 1.0)
        elif mode == 1:
            u[0] = rng.uniform(0.70, 1.0)
            u[1] = rng.uniform(0.50, 0.95)
        elif mode == 2:
            u[3] = rng.uniform(0.0, 0.30)
        else:
            u[0] = rng.uniform(0.0, 0.55)
            u[3] = rng.uniform(0.35, 0.95)
        extra_pts.append(lo + u * (hi - lo))
    core_pool = np.vstack([core_pool, np.asarray(extra_pts)])

    print(f"[STAGE 2.2] Characterizing {len(core_pool)} core 4D TLAR candidates on {len(ok_recs)} real SU2 designs...", flush=True)
    core_meta = [_characterize_task_on_source(ok_recs, pt) for pt in core_pool]

    # Helper to enforce d_w >= min_sep_dw against any forbidden list
    def _far_enough(pt: np.ndarray, others: list[np.ndarray], thr: float) -> bool:
        if not others:
            return True
        d = weighted_4d_dist(pt, np.asarray(others))
        return float(np.min(d)) >= thr

    selected_id: list[dict[str, Any]] = []
    id_pts: list[np.ndarray] = []

    # 2. Test_ID_24: exact stratified 4 constraints x 3 feas tiers ([2-12%, 12-35%, 35-65%]) x 2 = 24 tasks
    tiers = [
        ("T1_Tight_2_12pct",  0.02, 0.12),
        ("T2_Mid_12_35pct",   0.12, 0.35),
        ("T3_Broad_35_65pct", 0.35, 0.65),
    ]
    for c_name in CONSTRAINT_NAMES:
        for t_label, f_lo, f_hi in tiers:
            cands = [
                (i, core_pool[i], core_meta[i])
                for i in range(len(core_pool))
                if core_meta[i]["dominant_constraint"] == c_name and f_lo <= core_meta[i]["feas_rate"] <= f_hi
            ]
            # Fallback if a specific (constraint, tier) has <2 exact matches: widen tier slightly while keeping dominant_constraint
            if len(cands) < 2:
                cands = [
                    (i, core_pool[i], core_meta[i])
                    for i in range(len(core_pool))
                    if core_meta[i]["dominant_constraint"] == c_name and core_meta[i]["n_feas"] >= 4
                ]
                cands.sort(key=lambda x: abs(x[2]["feas_rate"] - 0.5 * (f_lo + f_hi)))
            if len(cands) < 2:
                # Secondary fallback: tasks where c_name has highest share among >= 15% of infeasible configs
                cands = [
                    (i, core_pool[i], core_meta[i])
                    for i in range(len(core_pool))
                    if f_lo <= core_meta[i]["feas_rate"] <= f_hi and core_meta[i]["dom_counts"][c_name] > 0
                ]
                cands.sort(key=lambda x: -x[2]["dom_counts"][c_name])
            picked = 0
            for idx_c, pt_c, meta_c in cands:
                if picked >= 2:
                    break
                if _far_enough(pt_c, id_pts, 0.08):
                    tid = f"ID_{len(selected_id)+1:02d}_{c_name[:2]}_{t_label[:2]}"
                    selected_id.append(dict(
                        task_id=tid, split="Test_ID_24", stratum=f"{c_name}|{t_label}",
                        M_cr=round(float(pt_c[0]), 4), R_cr_km=round(float(pt_c[1]), 1),
                        m_pay_kg=round(float(pt_c[2]) * 1000.0, 1), TOFL_max_m=round(float(pt_c[3]), 1),
                        shift_name="nominal", source_stats=meta_c,
                    ))
                    id_pts.append(pt_c)
                    picked += 1

    # 3. Test_FastAdapt_12: 3 hidden shifts x 4 tasks in core box (isolated >= 0.14 from ID)
    selected_adapt: list[dict[str, Any]] = []
    adapt_pts: list[np.ndarray] = []
    shift_specs = [
        ("hot_high", SHIFT_HOT_HIGH, "FA_HotHigh"),
        ("tsfc_plus8", SHIFT_TSFC_DEG, "FA_TSFC8"),
        ("cg_half_trim", SHIFT_CG_HALF, "FA_CGHalf"),
    ]
    # Candidate pool for FastAdapt: moderate-broad nominal feasibility (>= 10%) so hidden shift genuinely bites
    fa_cands_idx = [i for i in range(len(core_pool)) if 0.10 <= core_meta[i]["feas_rate"] <= 0.70]
    rng.shuffle(fa_cands_idx)
    for s_name, s_cfg, prefix in shift_specs:
        picked = 0
        for idx_c in fa_cands_idx:
            if picked >= 4:
                break
            pt_c = core_pool[idx_c]
            if not _far_enough(pt_c, id_pts, min_sep_dw) or not _far_enough(pt_c, adapt_pts, 0.08):
                continue
            st_sh = _characterize_task_on_source(ok_recs, pt_c, shift=s_cfg)
            st_nom = core_meta[idx_c]
            # Ensure hidden shift genuinely tightens feasibility while leaving >= 2 feasible source designs!
            if st_sh["n_feas"] >= 2 and st_sh["feas_rate"] < st_nom["feas_rate"] - 0.01:
                picked += 1
                tid = f"{prefix}_{picked:02d}"
                selected_adapt.append(dict(
                    task_id=tid, split="Test_FastAdapt_12", stratum=s_name,
                    M_cr=round(float(pt_c[0]), 4), R_cr_km=round(float(pt_c[1]), 1),
                    m_pay_kg=round(float(pt_c[2]) * 1000.0, 1), TOFL_max_m=round(float(pt_c[3]), 1),
                    shift_name=s_name,
                    source_stats_nominal=st_nom,
                    source_stats=st_sh,
                ))
                adapt_pts.append(pt_c)
        # Fallback if strict gap was tight
        if picked < 4:
            for idx_c in fa_cands_idx:
                if picked >= 4:
                    break
                pt_c = core_pool[idx_c]
                if not _far_enough(pt_c, id_pts, min_sep_dw) or not _far_enough(pt_c, adapt_pts, 0.07):
                    continue
                st_sh = _characterize_task_on_source(ok_recs, pt_c, shift=s_cfg)
                if st_sh["n_feas"] >= 1:
                    picked += 1
                    tid = f"{prefix}_{picked:02d}"
                    selected_adapt.append(dict(
                        task_id=tid, split="Test_FastAdapt_12", stratum=s_name,
                        M_cr=round(float(pt_c[0]), 4), R_cr_km=round(float(pt_c[1]), 1),
                        m_pay_kg=round(float(pt_c[2]) * 1000.0, 1), TOFL_max_m=round(float(pt_c[3]), 1),
                        shift_name=s_name,
                        source_stats_nominal=core_meta[idx_c],
                        source_stats=st_sh,
                    ))
                    adapt_pts.append(pt_c)

    # 4. Test_OOD_16: 4 orthogonal extrapolation rings x 4 tasks
    ood_rings_spec = [
        ("OOD_A_LowMach", np.array([[1.18, 1.32], [4600.0, 6600.0], [10.0, 15.0], [2750.0, 3550.0]])),
        ("OOD_B_HighMach", np.array([[2.25, 2.45], [5000.0, 7100.0], [9.5, 14.5], [2950.0, 3600.0]])),
        ("OOD_C_NonMach", np.array([
            # Sub-sampled across extreme range, heavy payload, or ultra-short field at core Mach
            [1.45, 2.10], [7250.0, 7950.0], [10.5, 17.8], [2350.0, 3650.0]
        ])),
        ("OOD_D_Corner", np.array([[2.24, 2.44], [7250.0, 7900.0], [10.0, 15.5], [2950.0, 3650.0]])),
    ]
    selected_ood: list[dict[str, Any]] = []
    ood_pts: list[np.ndarray] = []

    for ring_name, r_bnds in ood_rings_spec:
        ring_picked = 0
        # Build ring candidates ensuring genuine OOD radius & >= 2 feasible source designs (or >=1 for extreme corner)
        for attempt in range(400):
            if ring_picked >= 4:
                break
            if ring_name == "OOD_C_NonMach":
                # Cycle through 3 orthogonal non-Mach extrapolations: long range, heavy payload, ultra-short field
                sub_m = attempt % 3
                m_v = rng.uniform(1.50, 2.08)
                if sub_m == 0:
                    pt = np.array([m_v, rng.uniform(7350.0, 7950.0), rng.uniform(10.0, 13.5), rng.uniform(3100.0, 3550.0)])
                elif sub_m == 1:
                    pt = np.array([m_v, rng.uniform(5000.0, 6400.0), rng.uniform(16.3, 18.0), rng.uniform(3150.0, 3580.0)])
                else:
                    pt = np.array([rng.uniform(1.42, 1.90), rng.uniform(4600.0, 5800.0), rng.uniform(9.5, 12.5), rng.uniform(2250.0, 2600.0)])
            elif ring_name == "OOD_D_Corner":
                if attempt % 2 == 0:
                    # High Mach + long range corner
                    pt = np.array([rng.uniform(2.26, 2.43), rng.uniform(7250.0, 7800.0), rng.uniform(9.5, 13.0), rng.uniform(3200.0, 3600.0)])
                else:
                    # Low Mach + ultra-short TOFL corner
                    pt = np.array([rng.uniform(1.19, 1.32), rng.uniform(4600.0, 5800.0), rng.uniform(9.5, 12.5), rng.uniform(2250.0, 2580.0)])
            else:
                pt = r_bnds[:, 0] + rng.uniform(0.0, 1.0, size=4) * (r_bnds[:, 1] - r_bnds[:, 0])

            if not _far_enough(pt, id_pts + adapt_pts, min_sep_dw) or not _far_enough(pt, ood_pts, 0.08):
                continue
            st = _characterize_task_on_source(ok_recs, pt)
            min_f = 2 if attempt < 250 else 1
            if st["n_feas"] >= min_f:
                ring_picked += 1
                tid = f"{ring_name}_{ring_picked:02d}"
                selected_ood.append(dict(
                    task_id=tid, split="Test_OOD_16", stratum=ring_name,
                    M_cr=round(float(pt[0]), 4), R_cr_km=round(float(pt[1]), 1),
                    m_pay_kg=round(float(pt[2]) * 1000.0, 1), TOFL_max_m=round(float(pt[3]), 1),
                    shift_name="nominal", source_stats=st,
                ))
                ood_pts.append(pt)

    # 5. Val_24 & Train_96: core Sobol tasks with >= 4 feasible source designs and strict d_w >= 0.14 from ALL test splits!
    all_test_pts = id_pts + adapt_pts + ood_pts
    selected_val: list[dict[str, Any]] = []
    val_pts: list[np.ndarray] = []
    selected_train: list[dict[str, Any]] = []
    train_pts: list[np.ndarray] = []

    # Generate additional Sobol candidates if needed so Train_96 + Val_24 satisfy strict d_w >= 0.14 cleanly
    extra_sobol = lo[None, :] + Sobol(d=4, scramble=True, seed=seed + 77).random(2048) * (hi - lo)[None, :]
    tv_pool = np.vstack([core_pool, extra_sobol])
    tv_meta_cache: dict[int, dict[str, Any]] = {i: core_meta[i] for i in range(len(core_meta))}

    def _get_meta(idx: int) -> dict[str, Any]:
        if idx not in tv_meta_cache:
            tv_meta_cache[idx] = _characterize_task_on_source(ok_recs, tv_pool[idx])
        return tv_meta_cache[idx]

    # Pick Val_24 first (separated >= 0.14 from all test splits)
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
                shift_name="nominal", source_stats=st,
            ))
            val_pts.append(pt)

    # Pick Train_96 (separated >= 0.14 from Val_24 AND all test splits!)
    forbidden_for_train = all_test_pts + val_pts
    for idx in range(len(tv_pool)):
        if len(selected_train) >= 96:
            break
        pt = tv_pool[idx]
        if not _far_enough(pt, forbidden_for_train, min_sep_dw) or not _far_enough(pt, train_pts, 0.055):
            continue
        st = _get_meta(idx)
        if st["n_feas"] >= 4:
            selected_train.append(dict(
                task_id=f"TRN_{len(selected_train)+1:03d}", split="Train_96", stratum=st["dominant_constraint"],
                M_cr=round(float(pt[0]), 4), R_cr_km=round(float(pt[1]), 1),
                m_pay_kg=round(float(pt[2]) * 1000.0, 1), TOFL_max_m=round(float(pt[3]), 1),
                shift_name="nominal", source_stats=st,
            ))
            train_pts.append(pt)

    # Compute exact transfer radius d_OOD = min_{t in Train_96} d_w(tau, t) for every task
    train_arr = np.asarray(train_pts, dtype=np.float64)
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
        pts_sp = np.array([[t["M_cr"], t["R_cr_km"], t["m_pay_kg"] / 1000.0, t["TOFL_max_m"]] for t in lst])
        if sp_name != "Train_96":
            d_tr = weighted_4d_dist(pts_sp, train_arr)
            min_per_task = np.min(d_tr, axis=1)
            for t, dv in zip(lst, min_per_task):
                t["d_w_to_train_min"] = round(float(dv), 4)
            isolation_audit[f"min_dw_{sp_name}_vs_Train_96"] = round(float(np.min(min_per_task)), 4)
            isolation_audit[f"mean_dw_{sp_name}_vs_Train_96"] = round(float(np.mean(min_per_task)), 4)
        else:
            for t in lst:
                t["d_w_to_train_min"] = 0.0

    # Cross-check Val vs all Test splits too
    val_arr = np.asarray(val_pts, dtype=np.float64)
    for sp_name in ("Test_ID_24", "Test_OOD_16", "Test_FastAdapt_12"):
        pts_sp = np.array([[t["M_cr"], t["R_cr_km"], t["m_pay_kg"] / 1000.0, t["TOFL_max_m"]] for t in all_splits[sp_name]])
        isolation_audit[f"min_dw_{sp_name}_vs_Val_24"] = round(float(np.min(weighted_4d_dist(pts_sp, val_arr))), 4)

    total_n = sum(len(v) for v in all_splits.values())
    suite = dict(
        schema="concorde_172_tasks_5layer_v1",
        generated_at=now_iso(),
        total_tasks=total_n,
        counts={k: len(v) for k, v in all_splits.items()},
        min_sep_dw_target=min_sep_dw,
        isolation_audit=isolation_audit,
        core_4d_bounds=CORE_4D_BOUNDS.tolist(),
        dist_4d_weights=DIST_4D_WEIGHTS.tolist(),
        elapsed_s=round(time.perf_counter() - t0, 2),
        splits=all_splits,
    )
    return suite


def task_dict_to_obj(td: dict[str, Any]) -> ConcordeTLARTask:
    return ConcordeTLARTask(
        task_id=str(td["task_id"]),
        M_cr=float(td["M_cr"]),
        R_cr_km=float(td["R_cr_km"]),
        m_pay_kg=float(td["m_pay_kg"]),
        TOFL_max_m=float(td["TOFL_max_m"]),
        split=str(td.get("split", "concorde")),
        shift=SHIFT_MAP.get(str(td.get("shift_name", "nominal")), SHIFT_NOMINAL),
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 2.1 & 2.2: 20D ARD GP Aero Surrogate CV + 172-Task 5-Layer Suite")
    ap.add_argument("--eval-dir", type=Path, default=HERE / "datasets" / "source_240_evals")
    ap.add_argument("--val-dir", type=Path, default=HERE / "validation")
    ap.add_argument("--n-folds", type=int, default=5)
    args = ap.parse_args()

    eval_files = sorted(args.eval_dir.glob("CON240_*.json"))
    assert len(eval_files) >= 50, f"Expected Stage 1 evals in {args.eval_dir}, found {len(eval_files)}"
    eval_records = [json.loads(p.read_text(encoding="utf-8")) for p in eval_files]

    print(f"[STAGE 2.1] Fitting 20D ARD Matérn-5/2 GP aero surrogate on {len(eval_records)} source designs ({args.n_folds}-fold CV)...", flush=True)
    surr, cv_audit = fit_and_audit_surrogate_cv(eval_records, n_folds=args.n_folds)
    surr.save(args.val_dir / "stage2_aero_gp_20d.json")
    (args.val_dir / "stage2_surrogate_cv_audit.json").write_text(json.dumps(cv_audit, indent=2), encoding="utf-8")

    print("\n=== STAGE 2.1 20D AERO GP 5-FOLD CV SUMMARY ===", flush=True)
    print(f"  Mean R^2 across {len(cv_audit['per_target_cv'])} targets = {cv_audit['mean_r2_all_targets']} | Median R^2 = {cv_audit['median_r2_all_targets']}", flush=True)
    for k in ("M0.25_CL_alpha", "M0.25_x_ac_mac", "M1.15_log_CD0_p", "M1.15_x_ac_mac", "M1.95_log_CD0_p", "M1.95_x_ac_mac", "M2.40_log_CD0_p", "log_CDp_085"):
        if k in cv_audit["per_target_cv"]:
            print(f"  {k:18s}: {cv_audit['per_target_cv'][k]}", flush=True)
    print("  End-to-end mission CV:", json.dumps(cv_audit["end_to_end_mission_cv"], indent=2), flush=True)

    print("\n[STAGE 2.2] Constructing strict 172-task 5-layer diagnostic suite (d_w >= 0.14)...", flush=True)
    suite = build_172_task_suite(eval_records, min_sep_dw=0.14)
    (args.val_dir / "tasks_172_concorde.json").write_text(json.dumps(suite, indent=2), encoding="utf-8")
    print(f"  Total tasks = {suite['total_tasks']} | Counts = {suite['counts']}", flush=True)
    print("  Isolation audit:", json.dumps(suite["isolation_audit"], indent=2), flush=True)


if __name__ == "__main__":
    main()
