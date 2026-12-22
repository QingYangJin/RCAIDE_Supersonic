"""Task 2.1: Continuous 18D broad-speed physics-hybrid surrogate environment,
5-fold cross-validation audit, and strictly isolated 4D TLAR task splits.

Architecture (never black-box fits MTOW):
  1. Fits 36 independent ARD Matérn-5/2 GPs on the 157 converged half-model SU2 designs
     (6 Mach stations x 2 AoAs x {CL, log(CD_pressure), CMy}) from
     `datasets/source_160_broad_speed.parquet`.
  2. Couples predicted aerodynamics with READ-ONLY Phase 1 exact physics modules:
       - `evaluator/l0_gate.py::evaluate_l0_gate` (exact L0 geometry, cargo, fuel volume, CG)
       - `su2_dual_regime_verify.py::skin_friction_cd` (exact compressible Cf closure)
       - `evaluator/su2_broad_speed.py::compute_mach_derivatives` (exact polar & stability slopes)
       - `evaluator/mission_tlar.py::evaluate_mission_tlar` (exact iso-q altitude, TBCC TSFC,
         weight closure, active fuel trim, balanced TOFL & 4-class constraints g1..g4 <= 0).

Zero hardcoded filesystem paths.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import pickle
import sys
import threading
import time
import warnings
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from scipy.stats.qmc import Sobol
from sklearn.exceptions import ConvergenceWarning
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, Matern, WhiteKernel
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import KFold

HERE = Path(__file__).resolve().parent
V52_DIR = HERE.parent
PKG_PARENT = V52_DIR.parent
if str(PKG_PARENT) not in sys.path:
    sys.path.insert(0, str(PKG_PARENT))

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52 import su2_dual_regime_verify as su2v
from broad_speed_v52.evaluator.l0_gate import (
    L0Report,
    REF_AREA_FULL_M2,
    REF_LEN_M,
    evaluate_l0_gate,
)
from broad_speed_v52.evaluator.mission_tlar import (
    CONSTRAINT_NAMES,
    TLARResult,
    TLARTask,
    evaluate_mission_tlar,
    iso_q_altitude_m,
    wide_speed_tsfc_kg_Ns,
)
from broad_speed_v52.evaluator.su2_broad_speed import (
    BROAD_SPEED_MACH_GRID,
    compute_mach_derivatives,
)

# ---------------------------------------------------------------------------
# 18D Design Space Helpers (exact match to airframe_v52.VAR_SPECS)
# ---------------------------------------------------------------------------
DIM_18D = len(af.VAR_SPECS)
VAR_NAMES_18D = tuple(s[0] for s in af.VAR_SPECS)
VAR_LO_18D = np.array([float(s[1]) for s in af.VAR_SPECS], dtype=np.float64)
VAR_HI_18D = np.array([float(s[2]) for s in af.VAR_SPECS], dtype=np.float64)
VAR_SPAN_18D = VAR_HI_18D - VAR_LO_18D
IDX_L_FB = VAR_NAMES_18D.index("L_fb_m")
IDX_X_ROOT = VAR_NAMES_18D.index("x_root_m")
IDX_SWEEP_IN = VAR_NAMES_18D.index("sweep_in_deg")
IDX_SWEEP_OUT = VAR_NAMES_18D.index("sweep_out_deg")
IDX_ETA_KINK = VAR_NAMES_18D.index("eta_kink")
IDX_HALF_SPAN = VAR_NAMES_18D.index("half_span_m")

# Canonical 12 (mach, aoa, altitude, regime) cases matching Phase 1 source_160_broad_speed.parquet
AERO_STATIONS: tuple[tuple[float, float, float, str], ...] = tuple(
    (float(m["mach"]), float(a), float(m["altitude_m"]), str(m["regime"]))
    for m in BROAD_SPEED_MACH_GRID
    for a in m["aoas_deg"]
)
AERO_TARGETS: tuple[str, ...] = ("CL", "log_CD_pressure", "CMy")

# Canonical 4D TLAR bounds matching mission_tlar.py
TAU_BOUNDS = {
    "M_cr": (1.2, 4.0),
    "R_cr_km": (4000.0, 9000.0),
    "m_pay_t": (20.0, 45.0),
    "TOFL_max_m": (2600.0, 3600.0),
}
MACH_ID_BUFFER = 0.08
CORE_TRAIN_BOUNDS = {
    "M_cr": (1.45, 3.45),
    "R_cr_km": (4800.0, 8200.0),
    "m_pay_t": (22.0, 42.0),
    "TOFL_max_m": (2650.0, 3450.0),
}


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def x_to_u(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    return np.clip((x - VAR_LO_18D) / VAR_SPAN_18D, 0.0, 1.0)


def u_to_x(u: np.ndarray) -> np.ndarray:
    u = np.asarray(u, dtype=np.float64)
    return VAR_LO_18D + np.clip(u, 0.0, 1.0) * VAR_SPAN_18D


def project_legal_18d_u(U: np.ndarray) -> np.ndarray:
    """Enforce exact 18D box bounds [0, 1]^18 AND sweep_out_deg <= sweep_in_deg - 4.0 deg.

    Preserves nonlinear L0 geometry checks (cargo clearance, lower-surface kappa, V-groove,
    CG envelope, wing_aft_of_forebody) for the optimizer to learn and avoid via g4.
    """
    arr = np.asarray(U, dtype=np.float64)
    single = (arr.ndim == 1)
    if single:
        arr = arr[None, :]
    out = np.clip(arr.copy(), 0.0, 1.0)
    x_in = VAR_LO_18D[IDX_SWEEP_IN] + out[:, IDX_SWEEP_IN] * VAR_SPAN_18D[IDX_SWEEP_IN]
    x_out = VAR_LO_18D[IDX_SWEEP_OUT] + out[:, IDX_SWEEP_OUT] * VAR_SPAN_18D[IDX_SWEEP_OUT]
    max_out = np.minimum(VAR_HI_18D[IDX_SWEEP_OUT], x_in - 4.0)
    x_out_clamped = np.minimum(x_out, max_out)
    out[:, IDX_SWEEP_OUT] = np.clip(
        (x_out_clamped - VAR_LO_18D[IDX_SWEEP_OUT]) / VAR_SPAN_18D[IDX_SWEEP_OUT],
        0.0,
        1.0,
    )
    return out[0] if single else out


def u_to_design(u: np.ndarray) -> af.Design18D:
    return af.Design18D.from_vector(u_to_x(u))


def encode_task_raw4d(task: TLARTask) -> np.ndarray:
    """Normalized 4D TLAR vector in [0, 1]^4."""
    return np.array([
        (task.M_cr - 1.2) / 2.8,
        (task.R_cr_km - 4000.0) / 5000.0,
        (task.m_pay_kg / 1000.0 - 20.0) / 25.0,
        (task.TOFL_max_m - 2600.0) / 1000.0,
    ], dtype=np.float64)


def encode_task_phys10d(task: TLARTask) -> np.ndarray:
    """10D wide-speed physical task encoding phi_phys(tau) (Issue #33 Task 2.2 #1).

    Features:
      0..3: Normalized 4D TLAR (M_cr, R_cr, m_pay, TOFL_max)
      4   : Normalized iso-q cruise altitude H_cr(M_cr) / 30 km
      5   : Normalized Prandtl-Glauert factor beta = sqrt(M^2 - 1) / 4
      6   : Transonic / low-supersonic Mach-tuck indicator 1 / (1 + (M^2 - 1))
      7   : Near-hypersonic waverider/TPS regime activation sigmoid(3 * (M - 3.0))
      8   : Dimensionless Breguet range-propulsion parameter R * g0 * TSFC(M) / V_cr(M)
      9   : Takeoff payload-to-runway severity index (m_pay / 30t) * (3000 / TOFL_max) - 1
    """
    raw4 = encode_task_raw4d(task)
    m = float(task.M_cr)
    h_cr = iso_q_altitude_m(m, task.q_cr_pa)
    t_cr, _, _ = su2v.isa_atmosphere(h_cr)
    a_cr = math.sqrt(1.4 * 287.058 * t_cr)
    v_cr = m * a_cr
    tsfc = wide_speed_tsfc_kg_Ns(m)

    h_norm = h_cr / 30000.0
    m2_m1 = max(m * m - 1.0, 0.05)
    beta_norm = math.sqrt(m2_m1) / 4.0
    transonic_ind = 1.0 / (1.0 + m2_m1)
    hypersonic_ind = 1.0 / (1.0 + math.exp(-3.0 * (m - 3.0)))
    # Typical Breguet numerator (R * g0 * TSFC / V_cr) is ~ 2.0..4.5 -> scale by 4.0
    breguet_param = (task.R_cr_km * 1000.0 * 9.80665 * tsfc) / max(v_cr, 1.0) / 4.0
    tofl_severity = (task.m_pay_kg / 30000.0) * (3000.0 / max(task.TOFL_max_m, 1.0)) - 1.0

    return np.array([
        raw4[0], raw4[1], raw4[2], raw4[3],
        h_norm, beta_norm, transonic_ind, hypersonic_ind,
        breguet_param, tofl_severity,
    ], dtype=np.float64)


# ---------------------------------------------------------------------------
# Strict 4D TLAR Task Splits (Issue #33 Task 2.1 #3)
# ---------------------------------------------------------------------------
def official_test_id_tasks() -> list[TLARTask]:
    return [
        TLARTask("ID_M160_LongRange",  M_cr=1.60, R_cr_km=6500.0, m_pay_kg=30000.0, TOFL_max_m=3100.0, split="test_id"),
        TLARTask("ID_M200_Baseline",   M_cr=2.00, R_cr_km=6500.0, m_pay_kg=32000.0, TOFL_max_m=3000.0, split="test_id"),
        TLARTask("ID_M200_ShortField", M_cr=2.00, R_cr_km=5500.0, m_pay_kg=28000.0, TOFL_max_m=2650.0, split="test_id"),
        TLARTask("ID_M220_HeavyLong",  M_cr=2.20, R_cr_km=7500.0, m_pay_kg=40000.0, TOFL_max_m=3200.0, split="test_id"),
        TLARTask("ID_M280_MidRange",   M_cr=2.80, R_cr_km=6500.0, m_pay_kg=30000.0, TOFL_max_m=3100.0, split="test_id"),
        TLARTask("ID_M320_HighFast",   M_cr=3.20, R_cr_km=7200.0, m_pay_kg=26000.0, TOFL_max_m=3250.0, split="test_id"),
    ]


def official_test_ood_tasks() -> list[TLARTask]:
    return [
        TLARTask("OOD_M125_ShortField", M_cr=1.25, R_cr_km=5000.0, m_pay_kg=30000.0, TOFL_max_m=2700.0, split="test_ood"),
        TLARTask("OOD_M135_HeavyPay",   M_cr=1.35, R_cr_km=5500.0, m_pay_kg=40000.0, TOFL_max_m=2950.0, split="test_ood"),
        TLARTask("OOD_M380_HeavyFast",  M_cr=3.80, R_cr_km=7500.0, m_pay_kg=35000.0, TOFL_max_m=3500.0, split="test_ood"),
        TLARTask("OOD_M400_Extreme",    M_cr=4.00, R_cr_km=6000.0, m_pay_kg=20000.0, TOFL_max_m=3500.0, split="test_ood"),
    ]


def _allowed_mach_intervals(test_id_machs: list[float], lo: float = 1.45, hi: float = 3.45, buf: float = MACH_ID_BUFFER):
    """Partition [lo, hi] minus +/- buf around every Test_ID Mach into disjoint allowed intervals."""
    ex = sorted((m - buf, m + buf) for m in test_id_machs)
    intervals = []
    cur = lo
    for a, b in ex:
        if a > cur + 1e-6:
            intervals.append((cur, min(a, hi)))
        cur = max(cur, b)
    if cur < hi - 1e-6:
        intervals.append((cur, hi))
    return intervals


def _map_u_to_allowed_mach(u_m: float, intervals: list[tuple[float, float]]) -> float:
    lengths = [b - a for a, b in intervals]
    tot = sum(lengths)
    pos = float(np.clip(u_m, 0.0, 1.0)) * tot
    acc = 0.0
    for (a, b), ln in zip(intervals, lengths):
        if pos <= acc + ln + 1e-12:
            return float(np.clip(a + (pos - acc), a + 1e-4, b - 1e-4))
        acc += ln
    return float(intervals[-1][1] - 1e-4)


def _load_real_source_eval_records(v52_dir: Path = V52_DIR) -> list[dict[str, Any]]:
    eval_dir = v52_dir / "datasets" / "source_160_evals"
    records = []
    for p in sorted(eval_dir.glob("BS160_*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        if rec.get("status") == "OK":
            records.append(rec)
    return records


def build_broad_speed_task_splits(
    n_train: int = 48,
    n_val: int = 12,
    seed: int = 20261222,
    verify_nonempty_on_source: bool = True,
    v52_dir: Path = V52_DIR,
) -> dict[str, list[TLARTask]]:
    """Construct deterministic, strictly isolated train_48 / val_12 / test_id_6 / test_ood_4 splits."""
    test_id = official_test_id_tasks()
    test_ood = official_test_ood_tasks()
    id_machs = sorted({t.M_cr for t in test_id})
    intervals = _allowed_mach_intervals(
        id_machs,
        lo=CORE_TRAIN_BOUNDS["M_cr"][0],
        hi=CORE_TRAIN_BOUNDS["M_cr"][1],
        buf=MACH_ID_BUFFER,
    )

    src_recs = _load_real_source_eval_records(v52_dir) if verify_nonempty_on_source else []

    def _has_enough_feasible(tk: TLARTask, min_feas: int = 3) -> bool:
        if not src_recs:
            return True
        cnt = 0
        for rec in src_recs:
            r = evaluate_mission_tlar(rec, tk)
            if r.is_feasible:
                cnt += 1
                if cnt >= min_feas:
                    return True
        return False

    # Use scrambled Sobol in 4D to guarantee stratified broad-speed coverage
    sob = Sobol(d=4, scramble=True, seed=seed)
    raw_pts = sob.random(512)
    accepted: list[TLARTask] = []
    accepted_vecs: list[np.ndarray] = []

    for idx, pt in enumerate(raw_pts):
        if len(accepted) >= n_train + n_val:
            break
        m_cr = round(_map_u_to_allowed_mach(pt[0], intervals), 4)
        # Double-check buffer strictly after rounding
        if any(abs(m_cr - mid) < MACH_ID_BUFFER - 1e-9 for mid in id_machs):
            continue
        r_km = round(CORE_TRAIN_BOUNDS["R_cr_km"][0] + pt[1] * (CORE_TRAIN_BOUNDS["R_cr_km"][1] - CORE_TRAIN_BOUNDS["R_cr_km"][0]), 1)
        pay_kg = round((CORE_TRAIN_BOUNDS["m_pay_t"][0] + pt[2] * (CORE_TRAIN_BOUNDS["m_pay_t"][1] - CORE_TRAIN_BOUNDS["m_pay_t"][0])) * 1000.0, 1)
        tofl = round(CORE_TRAIN_BOUNDS["TOFL_max_m"][0] + pt[3] * (CORE_TRAIN_BOUNDS["TOFL_max_m"][1] - CORE_TRAIN_BOUNDS["TOFL_max_m"][0]), 1)

        cand = TLARTask(f"CAND_{idx:03d}", M_cr=m_cr, R_cr_km=r_km, m_pay_kg=pay_kg, TOFL_max_m=tofl, split="cand")
        v4 = encode_task_raw4d(cand)
        if accepted_vecs and min(float(np.linalg.norm(v4 - av)) for av in accepted_vecs) < 0.06:
            continue
        if not _has_enough_feasible(cand, min_feas=3):
            continue
        accepted.append(cand)
        accepted_vecs.append(v4)

    if len(accepted) < n_train + n_val:
        raise RuntimeError(f"Only generated {len(accepted)} feasible tasks, expected {n_train + n_val}")

    # Deterministic stratified split into val_12 (evenly spaced across Mach) and train_48
    order = sorted(range(len(accepted)), key=lambda i: accepted[i].M_cr)
    val_positions = set(int(round(j * (len(order) - 1) / float(n_val - 1))) for j in range(n_val))
    # Guarantee exact n_val count
    ptr = 1
    while len(val_positions) < n_val:
        val_positions.add(ptr)
        ptr += 2
    val_idx_set = {order[p] for p in sorted(val_positions)[:n_val]}

    train_tasks: list[TLARTask] = []
    val_tasks: list[TLARTask] = []
    tr_k, va_k = 0, 0
    for i in order:
        c = accepted[i]
        if i in val_idx_set:
            va_k += 1
            val_tasks.append(TLARTask(
                f"VAL_{va_k:02d}_M{int(round(c.M_cr * 100)):03d}",
                M_cr=c.M_cr, R_cr_km=c.R_cr_km, m_pay_kg=c.m_pay_kg, TOFL_max_m=c.TOFL_max_m, split="val",
            ))
        else:
            tr_k += 1
            train_tasks.append(TLARTask(
                f"TR_{tr_k:02d}_M{int(round(c.M_cr * 100)):03d}",
                M_cr=c.M_cr, R_cr_km=c.R_cr_km, m_pay_kg=c.m_pay_kg, TOFL_max_m=c.TOFL_max_m, split="train",
            ))

    splits = dict(train=train_tasks, val=val_tasks, test_id=test_id, test_ood=test_ood)
    verify_task_splits_isolation(splits)
    return splits


def verify_task_splits_isolation(splits: dict[str, list[TLARTask]]) -> dict[str, Any]:
    """Strict isolation & buffer check across train_48 / val_12 / test_id_6 / test_ood_4 (Unit Test #10)."""
    tr = splits["train"]
    va = splits["val"]
    tid = splits["test_id"]
    tood = splits["test_ood"]

    assert len(tr) == 48, f"Expected 48 train tasks, got {len(tr)}"
    assert len(va) == 12, f"Expected 12 val tasks, got {len(va)}"
    assert len(tid) == 6, f"Expected 6 test_id tasks, got {len(tid)}"
    assert len(tood) == 4, f"Expected 4 test_ood tasks, got {len(tood)}"

    all_ids = [t.task_id for grp in (tr, va, tid, tood) for t in grp]
    assert len(all_ids) == len(set(all_ids)), "Duplicate task_id across splits"

    def _sig(t: TLARTask):
        return (round(t.M_cr, 4), round(t.R_cr_km, 1), round(t.m_pay_kg, 1), round(t.TOFL_max_m, 1))

    sets = {k: {_sig(t) for t in grp} for k, grp in splits.items()}
    keys = list(sets.keys())
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            inter = sets[keys[i]] & sets[keys[j]]
            assert not inter, f"Leakage between {keys[i]} and {keys[j]}: {inter}"

    id_machs = sorted({t.M_cr for t in tid})
    min_tr_id_dm = float("inf")
    min_va_id_dm = float("inf")
    for t in tr:
        assert 1.45 - 1e-6 <= t.M_cr <= 3.45 + 1e-6, f"Train task {t.task_id} Mach {t.M_cr} outside [1.45, 3.45]"
        dm = min(abs(t.M_cr - m) for m in id_machs)
        min_tr_id_dm = min(min_tr_id_dm, dm)
        assert dm >= MACH_ID_BUFFER - 1e-6, f"Train task {t.task_id} violates +/-0.08 buffer: dm={dm}"
    for t in va:
        assert 1.45 - 1e-6 <= t.M_cr <= 3.45 + 1e-6, f"Val task {t.task_id} Mach {t.M_cr} outside [1.45, 3.45]"
        dm = min(abs(t.M_cr - m) for m in id_machs)
        min_va_id_dm = min(min_va_id_dm, dm)
        assert dm >= MACH_ID_BUFFER - 1e-6, f"Val task {t.task_id} violates +/-0.08 buffer: dm={dm}"
    for t in tood:
        assert (t.M_cr < 1.45 - 1e-6) or (t.M_cr > 3.45 + 1e-6), f"OOD task {t.task_id} inside train Mach range!"

    # Min 4D L2 distance between train and val
    tr_v = np.array([encode_task_raw4d(t) for t in tr])
    va_v = np.array([encode_task_raw4d(t) for t in va])
    min_tr_va_l2 = float(np.min(np.linalg.norm(tr_v[:, None, :] - va_v[None, :, :], axis=-1)))
    assert min_tr_va_l2 > 0.01, f"Train and Val too close: {min_tr_va_l2}"

    return dict(
        n_train=len(tr),
        n_val=len(va),
        n_test_id=len(tid),
        n_test_ood=len(tood),
        min_train_to_testid_dMach=round(min_tr_id_dm, 5),
        min_val_to_testid_dMach=round(min_va_id_dm, 5),
        min_train_to_val_l2=round(min_tr_va_l2, 5),
        passed=True,
    )


# ---------------------------------------------------------------------------
# Multi-Output ARD Matérn-5/2 Aerodynamic Surrogate
# ---------------------------------------------------------------------------
def _fit_one_ard_gp(args) -> tuple[int, dict[str, Any]]:
    idx, X, y, seed = args
    ym = float(np.mean(y))
    ys = float(np.std(y))
    if ys < 1e-10:
        ys = 1.0
    yn = (y - ym) / ys
    kernel = (
        ConstantKernel(1.0, (1e-2, 1e2))
        * Matern(length_scale=np.full(X.shape[1], 1.5), length_scale_bounds=(0.08, 100.0), nu=2.5)
        + WhiteKernel(noise_level=1e-3, noise_level_bounds=(1e-6, 0.5))
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        gp = GaussianProcessRegressor(
            kernel=kernel,
            n_restarts_optimizer=2,
            normalize_y=False,
            random_state=seed + idx,
        )
        gp.fit(X, yn)
    return idx, dict(gp=gp, y_mean=ym, y_std=ys)


class BroadSpeedAeroSurrogate:
    """36-output ARD Matérn-5/2 GP ensemble predicting (CL, CD_pressure, CMy) over all 12 (Mach, AoA) cases."""

    def __init__(self, models: list[dict[str, Any]], U_train: np.ndarray, cv_rmse: np.ndarray | None = None):
        self.models = models  # length 36: station_idx * 3 + target_idx
        self.U_train = U_train
        self.cv_rmse = cv_rmse

    @classmethod
    def fit_from_parquet(
        cls,
        parquet_path: Path | None = None,
        seed: int = 20261222,
        n_workers: int = 12,
    ) -> "BroadSpeedAeroSurrogate":
        p = Path(parquet_path) if parquet_path else (V52_DIR / "datasets" / "source_160_broad_speed.parquet")
        U, Y, _ = load_source_design_aero_matrix(p)
        jobs = [(j, U, Y[:, j], seed) for j in range(Y.shape[1])]
        models: list[dict[str, Any] | None] = [None] * Y.shape[1]
        if n_workers > 1:
            with ProcessPoolExecutor(max_workers=min(n_workers, len(jobs))) as ex:
                for idx, mod in ex.map(_fit_one_ard_gp, jobs):
                    models[idx] = mod
        else:
            for job in jobs:
                idx, mod = _fit_one_ard_gp(job)
                models[idx] = mod
        return cls(models=models, U_train=U)

    def predict_raw(self, U: np.ndarray, return_std: bool = False):
        """Predict all 12 stations x 3 outputs: returns (CL, CD_pressure, CMy) of shape (N, 12)."""
        U = np.asarray(U, dtype=np.float64)
        single = (U.ndim == 1)
        if single:
            U = U[None, :]
        n = U.shape[0]
        n_st = len(AERO_STATIONS)
        cl = np.empty((n, n_st), dtype=np.float64)
        cdp = np.empty((n, n_st), dtype=np.float64)
        cmy = np.empty((n, n_st), dtype=np.float64)
        if return_std:
            cl_s = np.empty_like(cl)
            cdp_s = np.empty_like(cdp)
            cmy_s = np.empty_like(cmy)
        for s_idx in range(n_st):
            m_cl = self.models[s_idx * 3 + 0]
            m_cd = self.models[s_idx * 3 + 1]
            m_cm = self.models[s_idx * 3 + 2]
            if return_std:
                p0, s0 = m_cl["gp"].predict(U, return_std=True)
                p1, s1 = m_cd["gp"].predict(U, return_std=True)
                p2, s2 = m_cm["gp"].predict(U, return_std=True)
                cl[:, s_idx] = p0 * m_cl["y_std"] + m_cl["y_mean"]
                cl_s[:, s_idx] = s0 * m_cl["y_std"]
                log_cd = np.clip(p1 * m_cd["y_std"] + m_cd["y_mean"], math.log(1e-4), math.log(2.0))
                cdp[:, s_idx] = np.exp(log_cd)
                cdp_s[:, s_idx] = cdp[:, s_idx] * (s1 * m_cd["y_std"])
                cmy[:, s_idx] = p2 * m_cm["y_std"] + m_cm["y_mean"]
                cmy_s[:, s_idx] = s2 * m_cm["y_std"]
            else:
                p0 = m_cl["gp"].predict(U)
                p1 = m_cd["gp"].predict(U)
                p2 = m_cm["gp"].predict(U)
                cl[:, s_idx] = p0 * m_cl["y_std"] + m_cl["y_mean"]
                log_cd = np.clip(p1 * m_cd["y_std"] + m_cd["y_mean"], math.log(1e-4), math.log(2.0))
                cdp[:, s_idx] = np.exp(log_cd)
                cmy[:, s_idx] = p2 * m_cm["y_std"] + m_cm["y_mean"]
        if single:
            if return_std:
                return (cl[0], cdp[0], cmy[0]), (cl_s[0], cdp_s[0], cmy_s[0])
            return cl[0], cdp[0], cmy[0]
        if return_std:
            return (cl, cdp, cmy), (cl_s, cdp_s, cmy_s)
        return cl, cdp, cmy


def load_source_design_aero_matrix(parquet_path: Path | None = None) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Load 157 converged SU2 designs -> U [157, 18], Y [157, 36], design_ids."""
    p = Path(parquet_path) if parquet_path else (V52_DIR / "datasets" / "source_160_broad_speed.parquet")
    df = pd.read_parquet(p)
    df = df[(df["design_status"] == "OK") & (df["case_status"] == "OK")].copy()
    designs = df.drop_duplicates("design_id").sort_values("design_id")
    design_ids = designs["design_id"].tolist()
    X_raw = designs[list(VAR_NAMES_18D)].to_numpy(dtype=np.float64)
    U = x_to_u(X_raw)

    n = len(design_ids)
    Y = np.empty((n, len(AERO_STATIONS) * 3), dtype=np.float64)
    for s_idx, (mach, aoa, _, _) in enumerate(AERO_STATIONS):
        sub = df[(np.isclose(df["mach"], mach)) & (np.isclose(df["aoa_deg"], aoa))].set_index("design_id").loc[design_ids]
        Y[:, s_idx * 3 + 0] = sub["CL"].to_numpy(dtype=np.float64)
        Y[:, s_idx * 3 + 1] = np.log(np.maximum(sub["CD_pressure"].to_numpy(dtype=np.float64), 1e-5))
        Y[:, s_idx * 3 + 2] = sub["CMy"].to_numpy(dtype=np.float64)
    return U, Y, design_ids


def build_eval_record_from_aero(
    l0_dict: dict[str, Any],
    cl_12: np.ndarray,
    cdp_12: np.ndarray,
    cmy_12: np.ndarray,
    design_id: str = "surr",
) -> dict[str, Any]:
    """Assemble exact Phase 1 eval_record schema for read-only `evaluate_mission_tlar`."""
    if not l0_dict.get("passed", False):
        return dict(
            schema="broad_speed_v52_surrogate_eval_v1",
            design_id=design_id,
            status="L0_FAIL",
            l0=l0_dict,
            cases=[],
            mach_derivatives={},
        )

    wet_full_m2 = float(l0_dict["geometry_metrics"]["est_full_wetted_area_m2"])
    # Cache per-Mach skin friction once
    cdf_cache: dict[tuple[float, float], float] = {}
    cases: list[dict[str, Any]] = []
    by_mach: dict[float, list[dict[str, Any]]] = {}

    for s_idx, (mach, aoa, alt_m, regime) in enumerate(AERO_STATIONS):
        mkey = (mach, alt_m)
        if mkey not in cdf_cache:
            t_k, _, rho = su2v.isa_atmosphere(alt_m)
            cdf_val, _, _ = su2v.skin_friction_cd(
                mach=mach, temp_k=t_k, rho=rho,
                wet_area_full_m2=wet_full_m2,
                sref_full_m2=REF_AREA_FULL_M2,
                ref_len_m=REF_LEN_M,
            )
            cdf_cache[mkey] = float(cdf_val)
        cdf = cdf_cache[mkey]
        cl_v = float(cl_12[s_idx])
        cdp_v = max(float(cdp_12[s_idx]), 1e-4)
        cd_tot = cdp_v + cdf
        cmy_v = float(cmy_12[s_idx])
        rec = dict(
            mach=mach,
            altitude_m=alt_m,
            aoa_deg=aoa,
            regime=regime,
            status="OK",
            CL=cl_v,
            CD_pressure=cdp_v,
            CD_friction=cdf,
            CD_total=cd_tot,
            LD_pressure=cl_v / cdp_v,
            LD_total=cl_v / cd_tot,
            CMy=cmy_v,
        )
        cases.append(rec)
        by_mach.setdefault(mach, []).append(rec)

    mach_derivs: dict[str, Any] = {}
    for m_val, clist in sorted(by_mach.items()):
        clist_sorted = sorted(clist, key=lambda r: float(r["aoa_deg"]))
        mach_derivs[f"{m_val:.2f}"] = compute_mach_derivatives(clist_sorted[0], clist_sorted[-1])

    return dict(
        schema="broad_speed_v52_surrogate_eval_v1",
        design_id=design_id,
        status="OK",
        l0=l0_dict,
        cases=cases,
        mach_derivatives=mach_derivs,
    )


class BroadSpeedHybridEnv:
    """Continuous 18D broad-speed physics-hybrid environment (zero new SU2 runs).

    Always evaluates geometry via exact Phase 1 `evaluate_l0_gate` and mission physics via
    exact Phase 1 `evaluate_mission_tlar`. Supports optional shared precomputed L0 dictionary
    (keyed by rounded 18D vector) to eliminate redundant identical geometry builds.
    """

    def __init__(
        self,
        surrogate: BroadSpeedAeroSurrogate,
        l0_cache: dict[tuple[float, ...], dict[str, Any]] | None = None,
    ):
        self.surrogate = surrogate
        self._l0_cache: dict[tuple[float, ...], dict[str, Any]] = l0_cache if l0_cache is not None else {}
        self._aero_cache: dict[tuple[float, ...], tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _u_key(u: np.ndarray) -> tuple[float, ...]:
        return tuple(np.round(np.asarray(u, dtype=np.float64), 7).tolist())

    def get_l0_dict(self, u: np.ndarray) -> dict[str, Any]:
        key = self._u_key(u)
        with self._lock:
            hit = self._l0_cache.get(key)
        if hit is not None:
            return hit
        rep = evaluate_l0_gate(u_to_design(u), verify_manifold3d=False)
        d = rep.to_dict()
        with self._lock:
            self._l0_cache[key] = d
        return d

    def get_aero_12(self, u: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        key = self._u_key(u)
        with self._lock:
            hit = self._aero_cache.get(key)
        if hit is not None:
            return hit
        cl, cdp, cmy = self.surrogate.predict_raw(u)
        with self._lock:
            self._aero_cache[key] = (cl, cdp, cmy)
        return cl, cdp, cmy

    def evaluate_one(self, u: np.ndarray, task: TLARTask) -> tuple[float, np.ndarray, float, dict[str, Any]]:
        """Evaluate one continuous 18D point u in [0, 1]^18 on task tau.

        Returns:
          y      : feasible MTOW [kg] (np.nan if infeasible or L0_FAIL)
          g4_obs : [g1, g2, g3, g4] where g1..g3 are np.nan on L0_FAIL (zero dummy pollution!)
          v      : max_violation >= 0.0 (0.0 iff feasible)
          info   : rich physical diagnostic dict (l0_passed, status, mtow, fuel, ld, sm, tofl, dom)
        """
        u = np.asarray(u, dtype=np.float64)
        l0_dict = self.get_l0_dict(u)
        if not l0_dict["passed"]:
            eval_rec = build_eval_record_from_aero(l0_dict, np.zeros(12), np.ones(12), np.zeros(12))
            res: TLARResult = evaluate_mission_tlar(eval_rec, task)
            g4_obs = np.array([math.nan, math.nan, math.nan, float(res.g[3])], dtype=np.float64)
            return (
                math.nan,
                g4_obs,
                float(res.max_violation),
                dict(
                    status=res.status,
                    l0_passed=False,
                    is_feasible=False,
                    MTOW_kg=None,
                    m_fuel_kg=None,
                    LD_cr=None,
                    SM=None,
                    TOFL_m=None,
                    dominant_constraint=res.dominant_constraint,
                    raw_g=res.g,
                ),
            )

        cl, cdp, cmy = self.get_aero_12(u)
        eval_rec = build_eval_record_from_aero(l0_dict, cl, cdp, cmy)
        res = evaluate_mission_tlar(eval_rec, task)
        y_val = float(res.MTOW_kg) if (res.is_feasible and res.MTOW_kg is not None) else math.nan
        g4_obs = np.asarray(res.g, dtype=np.float64)
        return (
            y_val,
            g4_obs,
            float(res.max_violation),
            dict(
                status=res.status,
                l0_passed=True,
                is_feasible=bool(res.is_feasible),
                MTOW_kg=res.MTOW_kg,
                m_fuel_kg=res.m_fuel_kg,
                LD_cr=res.LD_cr,
                SM=res.SM,
                TOFL_m=res.TOFL_m,
                dominant_constraint=res.dominant_constraint,
                raw_g=res.g,
            ),
        )

    def evaluate_batch(self, U: np.ndarray, task: TLARTask):
        U = np.asarray(U, dtype=np.float64)
        n = len(U)
        Y = np.empty(n, dtype=np.float64)
        G4 = np.empty((n, 4), dtype=np.float64)
        V = np.empty(n, dtype=np.float64)
        infos = []
        for i in range(n):
            y, g4, v, info = self.evaluate_one(U[i], task)
            Y[i] = y
            G4[i] = g4
            V[i] = v
            infos.append(info)
        return Y, G4, V, infos


# ---------------------------------------------------------------------------
# Task 2.1 #2: 5-Fold Cross-Validation Fidelity Audit
# ---------------------------------------------------------------------------
def _fit_cv_fold_job(args):
    fold_i, tr_idx, va_idx, U, Y, seed = args
    n_out = Y.shape[1]
    preds = np.empty((len(va_idx), n_out), dtype=np.float64)
    stds = np.empty((len(va_idx), n_out), dtype=np.float64)
    for j in range(n_out):
        _, mod = _fit_one_ard_gp((j, U[tr_idx], Y[tr_idx, j], seed + 100 * fold_i))
        p, s = mod["gp"].predict(U[va_idx], return_std=True)
        preds[:, j] = p * mod["y_std"] + mod["y_mean"]
        stds[:, j] = s * mod["y_std"]
    return fold_i, va_idx, preds, stds


def run_5fold_cv_audit(
    v52_dir: Path = V52_DIR,
    out_dir: Path | None = None,
    seed: int = 20261222,
    n_workers: int = 5,
) -> dict[str, Any]:
    """Run strict 5-fold CV over all 157 real SU2 designs for aero + coupled MTOW/SM/TOFL fidelity."""
    t0 = time.perf_counter()
    parquet_path = v52_dir / "datasets" / "source_160_broad_speed.parquet"
    U, Y, design_ids = load_source_design_aero_matrix(parquet_path)

    # Load exact Phase 1 real eval records for exact true MTOW/SM/TOFL & L0 dict
    real_recs: dict[str, dict[str, Any]] = {}
    for did in design_ids:
        p = v52_dir / "datasets" / "source_160_evals" / f"{did}.json"
        real_recs[did] = json.loads(p.read_text(encoding="utf-8"))

    kf = KFold(n_splits=5, shuffle=True, random_state=seed)
    oof_Y = np.empty_like(Y)
    oof_S = np.empty_like(Y)
    jobs = [(fi, tr, va, U, Y, seed) for fi, (tr, va) in enumerate(kf.split(U))]

    if n_workers > 1:
        with ProcessPoolExecutor(max_workers=min(n_workers, 5)) as ex:
            for _, va_idx, pr, sd in ex.map(_fit_cv_fold_job, jobs):
                oof_Y[va_idx] = pr
                oof_S[va_idx] = sd
    else:
        for job in jobs:
            _, va_idx, pr, sd = _fit_cv_fold_job(job)
            oof_Y[va_idx] = pr
            oof_S[va_idx] = sd

    # Per-station aerodynamic metrics (back-transforming log_CD_pressure -> CD_pressure)
    per_station = []
    scatter_rows = []
    for s_idx, (mach, aoa, alt_m, regime) in enumerate(AERO_STATIONS):
        yt_cl, yp_cl = Y[:, s_idx * 3 + 0], oof_Y[:, s_idx * 3 + 0]
        yt_cd, yp_cd = np.exp(Y[:, s_idx * 3 + 1]), np.exp(np.clip(oof_Y[:, s_idx * 3 + 1], math.log(1e-4), math.log(2.0)))
        yt_cm, yp_cm = Y[:, s_idx * 3 + 2], oof_Y[:, s_idx * 3 + 2]

        st_row = dict(mach=mach, aoa_deg=aoa, altitude_m=alt_m, regime=regime)
        for cname, yt, yp in (("CL", yt_cl, yp_cl), ("CD_pressure", yt_cd, yp_cd), ("CMy", yt_cm, yp_cm)):
            st_row[f"{cname}_R2"] = round(float(r2_score(yt, yp)), 5)
            st_row[f"{cname}_RMSE"] = round(float(math.sqrt(mean_squared_error(yt, yp))), 6)
            st_row[f"{cname}_MAE"] = round(float(mean_absolute_error(yt, yp)), 6)
            rho_val = spearmanr(yt, yp).statistic
            st_row[f"{cname}_spearman"] = round(float(rho_val), 5)
        per_station.append(st_row)

        for i, did in enumerate(design_ids):
            scatter_rows.append(dict(
                kind="aero",
                design_id=did,
                mach=mach,
                aoa_deg=aoa,
                CL_true=float(yt_cl[i]), CL_pred=float(yp_cl[i]),
                CDp_true=float(yt_cd[i]), CDp_pred=float(yp_cd[i]),
                CMy_true=float(yt_cm[i]), CMy_pred=float(yp_cm[i]),
            ))

    # Per-Mach aggregated aero metrics (pooling both AoAs at each Mach)
    per_mach_aero = {}
    for mach in sorted({st[0] for st in AERO_STATIONS}):
        s_idxs = [i for i, st in enumerate(AERO_STATIONS) if abs(st[0] - mach) < 1e-6]
        m_dict = {}
        for c_off, cname in ((0, "CL"), (1, "CD_pressure"), (2, "CMy")):
            yt = np.concatenate([
                np.exp(Y[:, si * 3 + c_off]) if c_off == 1 else Y[:, si * 3 + c_off]
                for si in s_idxs
            ])
            yp = np.concatenate([
                np.exp(np.clip(oof_Y[:, si * 3 + c_off], math.log(1e-4), math.log(2.0))) if c_off == 1 else oof_Y[:, si * 3 + c_off]
                for si in s_idxs
            ])
            m_dict[cname] = dict(
                R2=round(float(r2_score(yt, yp)), 5),
                RMSE=round(float(math.sqrt(mean_squared_error(yt, yp))), 6),
                MAE=round(float(mean_absolute_error(yt, yp)), 6),
                spearman=round(float(spearmanr(yt, yp).statistic), 5),
            )
        per_mach_aero[f"{mach:.2f}"] = m_dict

    # Coupled physics fidelity (MTOW, SM, TOFL, Top-10 Spearman rho) across 5 representative Mach tasks
    rep_tasks = [
        official_test_ood_tasks()[0],  # OOD_M125_ShortField (Ma 1.25)
        official_test_id_tasks()[0],   # ID_M160_LongRange   (Ma 1.60)
        official_test_id_tasks()[1],   # ID_M200_Baseline    (Ma 2.00)
        official_test_id_tasks()[4],   # ID_M280_MidRange    (Ma 2.80)
        official_test_ood_tasks()[2],  # OOD_M380_HeavyFast  (Ma 3.80)
    ]
    coupled_audit = {}
    coupled_scatter = []
    for tk in rep_tasks:
        mtow_t, mtow_p = [], []
        sm_t, sm_p = [], []
        tofl_t, tofl_p = [], []
        feas_t, feas_p = [], []
        for i, did in enumerate(design_ids):
            rec_true = real_recs[did]
            res_t = evaluate_mission_tlar(rec_true, tk)

            cl12 = oof_Y[i, 0::3]
            cdp12 = np.exp(np.clip(oof_Y[i, 1::3], math.log(1e-4), math.log(2.0)))
            cmy12 = oof_Y[i, 2::3]
            rec_pred = build_eval_record_from_aero(rec_true["l0"], cl12, cdp12, cmy12, design_id=did)
            res_p = evaluate_mission_tlar(rec_pred, tk)

            if res_t.MTOW_kg is not None and res_p.MTOW_kg is not None:
                mtow_t.append(float(res_t.MTOW_kg))
                mtow_p.append(float(res_p.MTOW_kg))
                sm_t.append(float(res_t.SM))
                sm_p.append(float(res_p.SM))
                tofl_t.append(float(res_t.TOFL_m))
                tofl_p.append(float(res_p.TOFL_m))
                feas_t.append(bool(res_t.is_feasible))
                feas_p.append(bool(res_p.is_feasible))
                coupled_scatter.append(dict(
                    task_id=tk.task_id, mach=tk.M_cr, design_id=did,
                    MTOW_true_t=float(res_t.MTOW_kg) / 1000.0,
                    MTOW_pred_t=float(res_p.MTOW_kg) / 1000.0,
                    SM_true=float(res_t.SM), SM_pred=float(res_p.SM),
                    TOFL_true_m=float(res_t.TOFL_m), TOFL_pred_m=float(res_p.TOFL_m),
                    feas_true=int(res_t.is_feasible), feas_pred=int(res_p.is_feasible),
                ))

        mtow_t_a, mtow_p_a = np.array(mtow_t), np.array(mtow_p)
        sm_t_a, sm_p_a = np.array(sm_t), np.array(sm_p)
        tofl_t_a, tofl_p_a = np.array(tofl_t), np.array(tofl_p)
        # Top-10 ranking Spearman rho on best 10 designs (or feasible + lowest violation top-10 by true MTOW)
        order_top10 = np.argsort(mtow_t_a)[:10]
        top10_rho = float(spearmanr(mtow_t_a[order_top10], mtow_p_a[order_top10]).statistic)
        all_rho = float(spearmanr(mtow_t_a, mtow_p_a).statistic)
        # Also evaluate top-10 overlap count between true top-10 and predicted top-10
        pred_top10 = set(np.argsort(mtow_p_a)[:10].tolist())
        top10_recall = len(set(order_top10.tolist()) & pred_top10) / 10.0
        feas_acc = float(np.mean(np.array(feas_t) == np.array(feas_p)))

        coupled_audit[tk.task_id] = dict(
            M_cr=tk.M_cr,
            n_compared=len(mtow_t),
            MTOW_R2=round(float(r2_score(mtow_t_a, mtow_p_a)), 5),
            MTOW_RMSE_t=round(float(math.sqrt(mean_squared_error(mtow_t_a, mtow_p_a))) / 1000.0, 3),
            MTOW_MAE_t=round(float(mean_absolute_error(mtow_t_a, mtow_p_a)) / 1000.0, 3),
            MTOW_spearman_all=round(all_rho, 5),
            MTOW_spearman_top10=round(top10_rho, 5),
            MTOW_top10_recall=round(top10_recall, 3),
            SM_R2=round(float(r2_score(sm_t_a, sm_p_a)), 5),
            SM_RMSE_pct=round(float(math.sqrt(mean_squared_error(sm_t_a, sm_p_a))) * 100.0, 3),
            SM_MAE_pct=round(float(mean_absolute_error(sm_t_a, sm_p_a)) * 100.0, 3),
            TOFL_R2=round(float(r2_score(tofl_t_a, tofl_p_a)), 5),
            TOFL_RMSE_m=round(float(math.sqrt(mean_squared_error(tofl_t_a, tofl_p_a))), 2),
            TOFL_MAE_m=round(float(mean_absolute_error(tofl_t_a, tofl_p_a)), 2),
            feas_classification_acc=round(feas_acc, 4),
        )

    audit = dict(
        schema="broad_speed_p2_surrogate_cv_audit_v1",
        generated_at=now_iso(),
        n_designs=len(design_ids),
        n_folds=5,
        surrogate_model="36x ARD Matérn-5/2 GP on (CL, log_CD_pressure, CMy) + exact Phase-1 L0 & Mission TLAR",
        elapsed_s=round(time.perf_counter() - t0, 2),
        mean_aero_R2=dict(
            CL=round(float(np.mean([r["CL_R2"] for r in per_station])), 5),
            CD_pressure=round(float(np.mean([r["CD_pressure_R2"] for r in per_station])), 5),
            CMy=round(float(np.mean([r["CMy_R2"] for r in per_station])), 5),
        ),
        mean_coupled_R2=dict(
            MTOW=round(float(np.mean([v["MTOW_R2"] for v in coupled_audit.values()])), 5),
            SM=round(float(np.mean([v["SM_R2"] for v in coupled_audit.values()])), 5),
            TOFL=round(float(np.mean([v["TOFL_R2"] for v in coupled_audit.values()])), 5),
            MTOW_spearman_all=round(float(np.mean([v["MTOW_spearman_all"] for v in coupled_audit.values()])), 5),
            MTOW_spearman_top10=round(float(np.mean([v["MTOW_spearman_top10"] for v in coupled_audit.values()])), 5),
        ),
        per_mach_aero=per_mach_aero,
        per_station_aero=per_station,
        coupled_mission_audit=coupled_audit,
    )

    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "p2_surrogate_cv_audit.json").write_text(
            json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        pd.DataFrame(scatter_rows).to_csv(out_dir / "p2_surrogate_cv_aero_scatter.csv", index=False)
        pd.DataFrame(coupled_scatter).to_csv(out_dir / "p2_surrogate_cv_coupled_scatter.csv", index=False)
    return audit


def get_or_build_surrogate(cache_path: Path | None = None, n_workers: int = 12) -> BroadSpeedAeroSurrogate:
    p = Path(cache_path) if cache_path else (HERE / "runs" / "broad_speed_surrogate.pkl")
    if p.is_file():
        with p.open("rb") as fh:
            obj = pickle.load(fh)
        if isinstance(obj, dict) and "models" in obj:
            return BroadSpeedAeroSurrogate(models=obj["models"], U_train=obj["U_train"], cv_rmse=obj.get("cv_rmse"))
        if isinstance(obj, BroadSpeedAeroSurrogate):
            return obj
    surr = BroadSpeedAeroSurrogate.fit_from_parquet(n_workers=n_workers)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("wb") as fh:
        pickle.dump(dict(models=surr.models, U_train=surr.U_train, cv_rmse=surr.cv_rmse), fh)
    return surr


def _eval_l0_worker(u_chunk: np.ndarray) -> list[tuple[tuple[float, ...], dict[str, Any]]]:
    out = []
    for u in u_chunk:
        key = BroadSpeedHybridEnv._u_key(u)
        rep = evaluate_l0_gate(u_to_design(u), verify_manifold3d=False)
        out.append((key, rep.to_dict()))
    return out


def get_or_build_l0_global_pool(
    n_sobol: int = 2048,
    seed: int = 20261222,
    n_workers: int = 16,
    cache_path: Path | None = None,
) -> tuple[np.ndarray, dict[tuple[float, ...], dict[str, Any]]]:
    """Build (or load cached) exact Phase 1 L0 evaluation pool for dense reference optima & fast global menus."""
    p = Path(cache_path) if cache_path else (HERE / "runs" / f"l0_pool_{n_sobol}.pkl")
    if p.is_file():
        with p.open("rb") as fh:
            return pickle.load(fh)

    t0 = time.perf_counter()
    # Include the 157 real source designs + n_sobol projected Sobol designs
    U_src, _, _ = load_source_design_aero_matrix()
    sob = Sobol(d=DIM_18D, scramble=True, seed=seed)
    m_pow = 1 << (int(n_sobol) - 1).bit_length()
    U_sob = project_legal_18d_u(sob.random(m_pow)[:n_sobol])
    U_all = np.vstack([U_src, U_sob])

    # Pre-seed the 157 source designs directly from Phase 1 verified JSONs
    l0_map: dict[tuple[float, ...], dict[str, Any]] = {}
    eval_dir = V52_DIR / "datasets" / "source_160_evals"
    for fpath in sorted(eval_dir.glob("BS160_*.json")):
        rec = json.loads(fpath.read_text(encoding="utf-8"))
        l0d = rec.get("l0")
        if l0d and "design_18d" in l0d:
            d18 = l0d["design_18d"]
            x = np.array([float(d18[nm]) for nm in VAR_NAMES_18D], dtype=np.float64)
            l0_map[BroadSpeedHybridEnv._u_key(x_to_u(x))] = l0d

    todo = [u for u in U_all if BroadSpeedHybridEnv._u_key(u) not in l0_map]
    if todo:
        chunks = np.array_split(np.asarray(todo, dtype=np.float64), max(1, min(n_workers * 2, len(todo))))
        with ProcessPoolExecutor(max_workers=n_workers) as ex:
            for res_list in ex.map(_eval_l0_worker, chunks):
                for k, d in res_list:
                    l0_map[k] = d

    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("wb") as fh:
        pickle.dump((U_all, l0_map), fh)
    n_pass = sum(1 for u in U_sob if l0_map[BroadSpeedHybridEnv._u_key(u)]["passed"])
    print(
        f"[Task 2.1] Built exact L0 pool ({len(U_all)} pts; Sobol L0 pass rate {n_pass}/{len(U_sob)} = {n_pass/len(U_sob):.1%}) "
        f"in {time.perf_counter()-t0:.1f}s",
        flush=True,
    )
    return U_all, l0_map


if __name__ == "__main__":
    print("=== Running Task 2.1: 5-Fold CV Fidelity Audit & Task Splits Verification ===", flush=True)
    audit = run_5fold_cv_audit(out_dir=HERE / "validation", n_workers=5)
    print(json.dumps({
        "mean_aero_R2": audit["mean_aero_R2"],
        "mean_coupled_R2": audit["mean_coupled_R2"],
        "coupled_mission_audit": audit["coupled_mission_audit"],
        "elapsed_s": audit["elapsed_s"],
    }, indent=2, ensure_ascii=False))
    splits = build_broad_speed_task_splits()
    iso = verify_task_splits_isolation(splits)
    print("Task splits isolation:", json.dumps(iso, indent=2))
    surr = get_or_build_surrogate(n_workers=12)
    print("Full 36-GP surrogate fitted & cached successfully.")
