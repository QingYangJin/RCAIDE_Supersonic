"""BroadSpeed-P3 common configuration, frozen checkpoint SHA-256 guard,
4 official unseen 4D TLAR target tasks, and thread-safe single-flight SU2 evaluator.

Zero hardcoded filesystem paths. Read-only reuse of Phase 1 datasets/evaluator and
Phase 2 msca_p2 modules and frozen checkpoint.
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import hashlib
import json
import math
from pathlib import Path
import sys
import threading
import time
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
V52_DIR = HERE.parent
PKG_PARENT = V52_DIR.parent
P2_DIR = V52_DIR / "msca_p2"

for _p in (str(PKG_PARENT), str(P2_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from broad_speed_v52 import airframe_v52 as af
from broad_speed_v52.evaluator.l0_gate import L0Report, evaluate_l0_gate
from broad_speed_v52.evaluator.mission_tlar import (
    TLARResult,
    TLARTask,
    evaluate_mission_tlar,
    iso_q_altitude_m,
)
from broad_speed_v52.evaluator.su2_broad_speed import (
    SU2BroadSpeedRunner,
    canonical_design_key,
    now_iso,
)
from msca_v2_model import MSCAModuleV2, load_checkpoint

# ---------------------------------------------------------------------------
# Strict Frozen Phase 2 Winner Contract (Issue #34 Section 1)
# ---------------------------------------------------------------------------
FROZEN_CKPT_PATH = P2_DIR / "runs" / "frozen_p3" / "msca_p2_frozen_winner.pt"
EXPECTED_FROZEN_SHA256 = "677061d2803e915b0f797de57fbe0fad361b0f96b98a4fe1fbd40893e981724a"
LC_PROD_M = 0.35
N_INIT = 6
BUDGET = 40
PRIMARY_SEED = 601

# Phase 1 & Phase 2 measured offline compute baselines (for Task 3.4 total ledger)
PHASE1_OFFLINE_CORE_H = 107.399
PHASE2_TRAIN_CORE_H = 0.0219


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest().lower()


def verify_frozen_checkpoint(
    ckpt_path: Path = FROZEN_CKPT_PATH,
    expected_sha256: str = EXPECTED_FROZEN_SHA256,
) -> tuple[MSCAModuleV2, dict[str, Any]]:
    """Strictly verify SHA-256 of frozen Phase 2 winner checkpoint before loading."""
    p = Path(ckpt_path)
    if not p.is_file():
        raise FileNotFoundError(f"Frozen Phase 2 checkpoint missing: {p}")
    actual = sha256_file(p)
    if actual != expected_sha256.lower():
        raise RuntimeError(
            f"FROZEN CHECKPOINT SHA-256 MISMATCH! expected={expected_sha256}, actual={actual}"
        )
    model, step, ck = load_checkpoint(p)
    extra = ck.get("extra") or {}
    meta = dict(
        path=str(p),
        sha256=actual,
        step=step,
        config=ck.get("config"),
        n_params=model.n_params(),
        winner_arm_name=extra.get("winner_arm_name"),
        adapt_steps=int(extra.get("adapt_steps", 0)),
        inner_lr=float(extra.get("inner_lr", 0.05)),
        hybrid_switch_step=extra.get("hybrid_switch_step"),
        hybrid_switch_nfeas=int(extra.get("hybrid_switch_nfeas", 4)),
    )
    model.eval()
    return model, meta


def official_p3_tasks() -> list[TLARTask]:
    """Exact 4 unseen broad-speed target tasks locked by Issue #33 & #34."""
    return [
        TLARTask("P3_M140_LowSup_ShortField", M_cr=1.40, R_cr_km=5200.0, m_pay_kg=32000.0, TOFL_max_m=2750.0, split="p3_ood_low"),
        TLARTask("P3_M220_MidSup_HeavyLong",  M_cr=2.20, R_cr_km=7500.0, m_pay_kg=38000.0, TOFL_max_m=3150.0, split="p3_id_mid"),
        TLARTask("P3_M320_HighSup_FastRange", M_cr=3.20, R_cr_km=7200.0, m_pay_kg=26000.0, TOFL_max_m=3250.0, split="p3_id_high"),
        TLARTask("P3_M380_NearHyp_Waverider", M_cr=3.80, R_cr_km=7000.0, m_pay_kg=28000.0, TOFL_max_m=3450.0, split="p3_ood_high"),
    ]


def make_p3_mach_grid(m_cr: float) -> tuple[dict[str, Any], ...]:
    """Exact 4-case online real-time SU2 sweep for one target cruise Mach."""
    h_cr = round(iso_q_altitude_m(float(m_cr)), 1)
    return (
        {"mach": 0.25, "altitude_m": 0.0,  "aoas_deg": (6.0, 10.0), "regime": "lowspeed"},
        {"mach": float(round(m_cr, 2)), "altitude_m": h_cr, "aoas_deg": (2.0, 5.0), "regime": "supersonic"},
    )


def build_p3_result_from_eval(eval_rec: dict[str, Any], task: TLARTask) -> tuple[float, np.ndarray, float, dict[str, Any]]:
    """Map an SU2 evaluation record + TLARTask to (y, g4_obs, v, info) without mixing
    numerical failures (`L0_FAIL / MESH_FAIL / CFD_DIVERGED / CFD_UNCONVERGED`) into
    physical infeasibility counts.
    """
    status = str(eval_rec.get("status", "UNKNOWN"))
    l0_dict = eval_rec.get("l0") or {}
    l0_passed = bool(l0_dict.get("passed", False))
    g4_val = float(l0_dict.get("g4_violation", 1.0))

    if status == "L0_FAIL" or not l0_passed:
        res: TLARResult = evaluate_mission_tlar(eval_rec, task)
        g4_obs = np.array([math.nan, math.nan, math.nan, float(res.g[3])], dtype=np.float64)
        return (
            math.nan,
            g4_obs,
            float(res.max_violation),
            dict(
                status="L0_FAIL",
                l0_passed=False,
                numerical_failure=False,
                is_feasible=False,
                MTOW_kg=None,
                m_fuel_kg=None,
                m_empty_kg=None,
                LD_cr=None,
                CL_cr=None,
                CD_cr=None,
                alpha_cr_deg=None,
                SM=None,
                delta_trim_deg=None,
                TOFL_m=None,
                V_app_ms=None,
                dominant_constraint="L0_FAIL",
                raw_g=res.g,
                timing=eval_rec.get("timing", {}),
                n_cases_total=0,
                n_cases_ok=0,
                cache_hits=0,
                new_su2_runs=0,
            ),
        )

    if status != "OK":
        res = evaluate_mission_tlar(eval_rec, task)
        g4_obs = np.array([math.nan, math.nan, math.nan, g4_val], dtype=np.float64)
        tm = eval_rec.get("timing", {})
        return (
            math.nan,
            g4_obs,
            float(max(1.0, g4_val)),
            dict(
                status=status,
                l0_passed=True,
                numerical_failure=True,
                is_feasible=False,
                MTOW_kg=None,
                m_fuel_kg=None,
                m_empty_kg=None,
                LD_cr=None,
                CL_cr=None,
                CD_cr=None,
                alpha_cr_deg=None,
                SM=None,
                delta_trim_deg=None,
                TOFL_m=None,
                V_app_ms=None,
                dominant_constraint=status,
                raw_g=res.g,
                timing=tm,
                n_cases_total=int(eval_rec.get("n_cases_total", 0)),
                n_cases_ok=int(eval_rec.get("n_cases_ok", 0)),
                cache_hits=int(tm.get("cache_hits", 0)),
                new_su2_runs=int(tm.get("new_su2_runs", 0)),
            ),
        )

    res = evaluate_mission_tlar(eval_rec, task)
    tm = eval_rec.get("timing", {})
    y_val = float(res.MTOW_kg) if (res.is_feasible and res.MTOW_kg is not None) else math.nan
    g4_obs = np.asarray(res.g, dtype=np.float64)
    return (
        y_val,
        g4_obs,
        float(res.max_violation),
        dict(
            status="OK",
            l0_passed=True,
            numerical_failure=False,
            is_feasible=bool(res.is_feasible),
            MTOW_kg=round(float(res.MTOW_kg), 2) if res.MTOW_kg is not None else None,
            m_fuel_kg=round(float(res.m_fuel_kg), 2) if res.m_fuel_kg is not None else None,
            m_empty_kg=round(float(res.m_empty_kg), 2) if res.m_empty_kg is not None else None,
            LD_cr=round(float(res.LD_cr), 4) if res.LD_cr is not None else None,
            CL_cr=round(float(res.CL_cr), 5) if res.CL_cr is not None else None,
            CD_cr=round(float(res.CD_cr), 6) if res.CD_cr is not None else None,
            alpha_cr_deg=round(float(res.alpha_cr_deg), 3) if res.alpha_cr_deg is not None else None,
            SM=round(float(res.SM), 5) if res.SM is not None else None,
            delta_trim_deg=round(float(res.delta_trim_deg), 3) if res.delta_trim_deg is not None else None,
            TOFL_m=round(float(res.TOFL_m), 2) if res.TOFL_m is not None else None,
            V_app_ms=round(float(res.V_app_ms), 2) if res.V_app_ms is not None else None,
            dominant_constraint=res.dominant_constraint,
            raw_g=[round(float(x), 5) for x in res.g],
            timing=tm,
            n_cases_total=int(eval_rec.get("n_cases_total", 0)),
            n_cases_ok=int(eval_rec.get("n_cases_ok", 0)),
            cache_hits=int(tm.get("cache_hits", 0)),
            new_su2_runs=int(tm.get("new_su2_runs", 0)),
        ),
    )


class SingleFlightSU2Evaluator:
    """Thread-safe online evaluator with L0 hard pre-gate, per-design single-flight
    deduplication across concurrent arms, content-addressed cache, and JSONL audit ledger.
    """

    def __init__(
        self,
        runner: SU2BroadSpeedRunner,
        eval_ledger_path: Path,
        eval_records_dir: Path | None = None,
    ):
        self.runner = runner
        self.eval_ledger_path = Path(eval_ledger_path)
        self.eval_records_dir = Path(eval_records_dir) if eval_records_dir else None
        self._key_locks_guard = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}
        self._ledger_lock = threading.Lock()
        self._mesh_fail_keys: dict[str, dict[str, Any]] = {}

    def _get_key_lock(self, dkey: str) -> threading.Lock:
        with self._key_locks_guard:
            lk = self._key_locks.get(dkey)
            if lk is None:
                lk = threading.Lock()
                self._key_locks[dkey] = lk
            return lk

    def _append_eval_ledger(self, rec: dict[str, Any]) -> None:
        self.eval_ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self._ledger_lock:
            with self.eval_ledger_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def _save_eval_record(self, dkey: str, m_cr: float, rec: dict[str, Any]) -> None:
        if self.eval_records_dir is None:
            return
        self.eval_records_dir.mkdir(parents=True, exist_ok=True)
        p = self.eval_records_dir / f"{dkey}_m{int(round(m_cr * 100)):03d}.json"
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)

    def _load_cached_eval_record(self, dkey: str, m_cr: float) -> dict[str, Any] | None:
        if self.eval_records_dir is None:
            return None
        p = self.eval_records_dir / f"{dkey}_m{int(round(m_cr * 100)):03d}.json"
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return None
        return None

    def evaluate_design_on_task(
        self,
        design: af.Design18D,
        task: TLARTask,
        arm_name: str,
        step_idx: int,
    ) -> tuple[float, np.ndarray, float, dict[str, Any], dict[str, Any]]:
        """Run L0 -> (single-flight cached) 4-case SU2 -> exact mission_tlar."""
        t0 = time.perf_counter()
        dkey = canonical_design_key(design)
        did = f"{task.task_id}_{arm_name}_s{step_idx:02d}_{dkey[:8]}"

        # 1. Fast L0 hard gate (< 0.5 s): L0_FAIL NEVER calls Gmsh or SU2!
        l0: L0Report = evaluate_l0_gate(design, verify_manifold3d=False)
        if not l0.passed:
            ev = dict(
                schema="broad_speed_v52_eval_v1",
                generated_at=now_iso(),
                design_id=did,
                design_key=dkey,
                lc_airframe=self.runner.lc_airframe,
                status="L0_FAIL",
                n_cases_total=0,
                n_cases_ok=0,
                l0=l0.to_dict(),
                mesh=None,
                cases=[],
                mach_derivatives={},
                timing=dict(
                    l0_s=l0.elapsed_s, boolean_s=0.0, gmsh_s=0.0, gmsh_core_s=0.0,
                    su2_wall_s=0.0, su2_core_s=0.0, total_wall_s=round(time.perf_counter() - t0, 3),
                    cache_hits=0, new_su2_runs=0,
                ),
            )
            y, g4, v, info = build_p3_result_from_eval(ev, task)
            self._append_eval_ledger(dict(
                ts=now_iso(), task_id=task.task_id, arm=arm_name, step=step_idx,
                design_key=dkey, status="L0_FAIL", is_feasible=False,
                MTOW_kg=None, l0_s=l0.elapsed_s, boolean_s=0.0, gmsh_s=0.0, gmsh_core_s=0.0,
                su2_wall_s=0.0, su2_core_s=0.0, wall_s=round(time.perf_counter() - t0, 3),
                cache_hits=0, new_su2_runs=0, reused_record=False,
            ))
            return y, g4, v, info, ev

        # 2. Single-flight lock on design_key so concurrent arms NEVER duplicate meshing/SU2
        mach_grid = make_p3_mach_grid(task.M_cr)
        lk = self._get_key_lock(dkey)
        reused_record = False
        with lk:
            cached = self._load_cached_eval_record(dkey, task.M_cr)
            if cached is not None and cached.get("status") == "OK":
                ev = dict(cached)
                reused_record = True
                # Zero out new compute cost when reusing full already-solved record
                orig_tm = cached.get("timing", {})
                ev["timing"] = dict(
                    l0_s=l0.elapsed_s, boolean_s=0.0, gmsh_s=0.0, gmsh_core_s=0.0,
                    su2_wall_s=0.0, su2_core_s=0.0, total_wall_s=round(time.perf_counter() - t0, 3),
                    cache_hits=int(cached.get("n_cases_total", 4)), new_su2_runs=0,
                    orig_su2_core_s=orig_tm.get("su2_core_s", 0.0),
                )
            elif dkey in self._mesh_fail_keys:
                ev = dict(self._mesh_fail_keys[dkey])
                reused_record = True
                ev["timing"] = dict(
                    l0_s=l0.elapsed_s, boolean_s=0.0, gmsh_s=0.0, gmsh_core_s=0.0,
                    su2_wall_s=0.0, su2_core_s=0.0, total_wall_s=round(time.perf_counter() - t0, 3),
                    cache_hits=0, new_su2_runs=0,
                )
            else:
                ev = self.runner.evaluate_design(
                    design,
                    design_id=did,
                    mach_grid=mach_grid,
                    skip_l0_if_passed=l0,
                )
                if ev.get("status") == "OK":
                    self._save_eval_record(dkey, task.M_cr, ev)
                elif ev.get("status") == "MESH_FAIL":
                    self._mesh_fail_keys[dkey] = ev

        y, g4, v, info = build_p3_result_from_eval(ev, task)
        tm = ev.get("timing", {})
        self._append_eval_ledger(dict(
            ts=now_iso(),
            task_id=task.task_id,
            arm=arm_name,
            step=step_idx,
            design_key=dkey,
            status=ev.get("status"),
            is_feasible=bool(info["is_feasible"]),
            numerical_failure=bool(info["numerical_failure"]),
            MTOW_kg=info["MTOW_kg"],
            m_fuel_kg=info["m_fuel_kg"],
            LD_cr=info["LD_cr"],
            SM=info["SM"],
            TOFL_m=info["TOFL_m"],
            dominant_constraint=info["dominant_constraint"],
            l0_s=round(float(tm.get("l0_s", l0.elapsed_s)), 3),
            boolean_s=round(float(tm.get("boolean_s", 0.0)), 3),
            gmsh_s=round(float(tm.get("gmsh_s", 0.0)), 3),
            gmsh_core_s=round(float(tm.get("gmsh_core_s", 0.0)), 3),
            su2_wall_s=round(float(tm.get("su2_wall_s", 0.0)), 3),
            su2_core_s=round(float(tm.get("su2_core_s", 0.0)), 3),
            wall_s=round(time.perf_counter() - t0, 3),
            n_cases_total=int(ev.get("n_cases_total", 0)),
            n_cases_ok=int(ev.get("n_cases_ok", 0)),
            cache_hits=int(tm.get("cache_hits", 0)),
            new_su2_runs=int(tm.get("new_su2_runs", 0)),
            reused_record=reused_record,
        ))
        return y, g4, v, info, ev
