# -*- coding: utf-8 -*-
"""Stage 2A-5Seeds (Issue #40 Phase 2): 19D Strict Equal-Area Concorde Live Half-Model SU2 5-Target x 5-Seed Paired Campaign.

Core engineering & statistical guarantees (Issue #40):
  1. Seed #0 (`seed_idx=0, base_seed=20261226`) is 100% REUSED read-only from #38 (`LogCEI, SCBO, WarmStart_CEI`)
     + Stage 2A (`105c3278`: `MSCA_Unified, WarmStart_MSCA`) -> ZERO redundant CFD!
  2. Waves 1..4 (`seed_idx=1..4`, base_seeds `20261327, 20261428, 20261529, 20261630`) execute strictly wave-by-wave
     across ALL 5 locked targets x 5 core arms (`LogCEI, SCBO, WarmStart_CEI, MSCA_Unified, WarmStart_MSCA`).
  3. ZERO DUPLICATE CFD GUARANTEE:
     - Pre-warms each wave's 4 unique shared `n_0=6` Sobol prefixes (`P3_ID_M202_Nom` & `P3_ADAPT_M202_HiddenShift`
       share offset=0 and identical `M_cr=2.02` 5-case mach grids!) ONCE into `su2_cache` BEFORE starting arms;
     - Also enforces an in-flight per-`(geom_key, mach_grid_sig)` threading lock inside `LockSafeDualCacheSU2Runner`
       so concurrent arms requesting the exact same design (e.g. WarmStart top-k or overlapping candidates) wait for
       thread #1 and hit cache at 100%!
  4. Per-step atomic `.json.tmp -> .json` checkpoints for instant crash-safe resume; strict RAM guard `>= 6.5 GiB`.
  5. Complete 5-seed paired statistics: per-target `Mean ± SD`, `Median [IQR]`, `FeasHit (/5)`, `FirstFeas`,
     `EarlyFeasRate_15 (%)`, `Step15` & `Step40` best feasible fuel / min-violation; cross-`N=25` & `N=20` paired
     `W/T/L`, Holm-Bonferroni corrected Wilcoxon p-values, Bootstrap 95% CI, and automatic champion upgrade audit
     (full 11-13 case polar + RCAIDE 1.5.0 9-seg + watertight STL + L3 SA-RANS)!
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import hashlib
import json
import math
from pathlib import Path
import sys
import threading
import time
from typing import Any

import numpy as np
from scipy.stats import wilcoxon
import torch

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
CONCORDE_V2_DIR = REPO_ROOT / "supersonic_mdo_cfd" / "concorde_mdo_v2"
CONCORDE_V2_RO_RUNS = Path(r"D:\RCAIDE\.worktrees\concorde-mdo-v2\supersonic_mdo_cfd\concorde_mdo_v2\runs")
for _p in (str(HERE), str(CONCORDE_V2_DIR), str(CONCORDE_V2_DIR.parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from concorde_airframe_v2 import ConcordeDesign19D
from concorde_v2_policies import (
    L0FilteredCandidateMenu19D,
    LogCEIConcordeV2Policy,
    SCBOConcordeV2Policy,
    WarmStartCEIConcordeV2Policy,
    is_l0_valid_unit_19d,
    sample_l0_valid_sobol_19d,
)
from mission_concorde_5d import ConcordeV2TLARTask, evaluate_concorde_v2_mission
from stage2_surrogate_and_tasks_v2 import encode_concorde_task_5d
from stage3_live_su2_concorde_v2 import get_free_ram_gib, load_locked_stage3_5_targets
from su2_concorde_v2_runner import live_5case_mach_grid, now_iso

from msca_core import load_unified_checkpoint
from policies_unified import MSCAUnifiedPolicy, WarmStartMSCAPolicy
from stage2a_concorde19d_live_su2 import (
    DualCacheSU2ConcordeV2Runner,
    audit_new_champions_and_rans,
    wait_ram_guard,
)

N_INIT = 6
BUDGET = 40
ARMS_5 = ["LogCEI", "SCBO", "WarmStart_CEI", "MSCA_Unified", "WarmStart_MSCA"]
SEED_SCHEDULE = {
    0: 20261226,  # Seed #1: 100% REUSED from #38 + 105c3278 (ZERO re-runs!)
    1: 20261327,  # Wave 1
    2: 20261428,  # Wave 2
    3: 20261529,  # Wave 3
    4: 20261630,  # Wave 4
}
TARGET_OFFSETS = {
    "P3_ID_M202_Nom": 0,
    "P3_ID_M202_LowBoom": 1000,
    "P3_ID_M150_ShortField": 2000,
    "P3_OOD_M238_HighMach": 3000,
    "P3_ADAPT_M202_HiddenShift": 0,  # Exact same 5D tau & n_0=6 prefix as Nom across ALL 5 seeds!
}


class LockSafeDualCacheSU2Runner(DualCacheSU2ConcordeV2Runner):
    """Adds per-(geom_key, mach_grid) in-flight locking so concurrent threads NEVER duplicate identical SU2 solves."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._meta_lock = threading.Lock()
        self._key_locks: dict[str, threading.Lock] = {}

    def _get_key_lock(self, lock_key: str) -> threading.Lock:
        with self._meta_lock:
            lk = self._key_locks.get(lock_key)
            if lk is None:
                lk = threading.Lock()
                self._key_locks[lock_key] = lk
            return lk

    def evaluate_design(self, design: ConcordeDesign19D, *args, **kwargs) -> dict[str, Any]:
        mg = kwargs.get("mach_grid")
        mg_sig = hashlib.sha1(json.dumps(mg, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:10] if mg is not None else "def"
        lk = self._get_key_lock(f"{design.geom_key()}__{mg_sig}")
        with lk:
            return super().evaluate_design(design, *args, **kwargs)


def prewarm_wave_shared_prefixes(
    all_tasks: list[ConcordeV2TLARTask],
    seed_idx: int,
    base_seed: int,
    runner: LockSafeDualCacheSU2Runner,
    lc_prod: float,
    max_workers: int,
) -> dict[str, Any]:
    """Pre-evaluate each wave's 4 unique shared n_0=6 Sobol prefixes ONCE into su2_cache before launching arms."""
    # Deduplicate by (offset, M_cr) -> P3_ID_M202_Nom & P3_ADAPT_M202_HiddenShift share BOTH offset=0 and M_cr=2.02!
    unique_jobs = []
    seen_keys: set[tuple[str, float]] = set()
    for tk in all_tasks:
        t_sd = base_seed + TARGET_OFFSETS[tk.task_id]
        init_U = sample_l0_valid_sobol_19d(N_INIT, t_sd, dim=19)
        mg = live_5case_mach_grid(tk.M_cr)
        for st_i in range(N_INIT):
            d19 = ConcordeDesign19D.from_unit(init_U[st_i])
            uk = (d19.geom_key(), round(float(tk.M_cr), 3))
            if uk in seen_keys:
                continue
            seen_keys.add(uk)
            unique_jobs.append((tk.task_id, st_i + 1, d19, mg))

    print(
        f"[WAVE {seed_idx} PRE-WARM] Pre-evaluating {len(unique_jobs)} unique shared n_0=6 Sobol designs "
        f"({len(unique_jobs)*5} SU2 cases, base_seed={base_seed}, freeRAM={get_free_ram_gib():.1f} GiB)...",
        flush=True,
    )
    t0 = time.perf_counter()
    hits = new_runs = ok_cases = 0
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = [
            ex.submit(
                runner.evaluate_design, d19,
                design_id=f"W{seed_idx}_PRE_{tid}_s{st_i:02d}",
                mach_grid=mg, lc_override=lc_prod, cleanup_work=True,
            )
            for tid, st_i, d19, mg in unique_jobs
        ]
        for f in as_completed(futs):
            ev = f.result()
            hits += int(ev["timing"]["cache_hits"])
            new_runs += int(ev["timing"]["new_su2_runs"])
            ok_cases += int(ev["n_cases_ok"])
    dt = round(time.perf_counter() - t0, 1)
    print(
        f"[WAVE {seed_idx} PRE-WARM DONE] {len(unique_jobs)} unique designs in {dt}s | "
        f"ok={ok_cases}/{len(unique_jobs)*5} | hits={hits} | new_su2={new_runs} | freeRAM={get_free_ram_gib():.1f} GiB",
        flush=True,
    )
    return dict(unique_designs=len(unique_jobs), ok_cases=ok_cases, cache_hits=hits, new_su2_runs=new_runs, wall_s=dt)


def run_5seed_episode(
    task: ConcordeV2TLARTask,
    seed_idx: int,
    t_sd: int,
    arm: str,
    runner: LockSafeDualCacheSU2Runner,
    model_u,
    cfg_u: dict[str, Any],
    source_bank: list[dict[str, Any]],
    ep_path: Path,
    lc_prod: float,
) -> dict[str, Any]:
    torch.set_num_threads(1)
    mach_grid = live_5case_mach_grid(task.M_cr)
    tau_feat = encode_concorde_task_5d(task.to_vector())
    k_steps = int(cfg_u.get("k_steps", 4))
    sigma_x = float(cfg_u.get("sigma_x", 0.20))

    steps_log: list[dict[str, Any]] = []
    if ep_path.is_file():
        ep_old = json.loads(ep_path.read_text(encoding="utf-8"))
        if ep_old.get("is_complete") and len(ep_old.get("steps", [])) >= BUDGET:
            return ep_old
        steps_log = list(ep_old.get("steps", []))

    init_U = sample_l0_valid_sobol_19d(N_INIT, t_sd, dim=19)
    menu_gen = L0FilteredCandidateMenu19D(dim=19, n_global=128, n_local=128, seed=t_sd)

    if arm == "LogCEI":
        pol = LogCEIConcordeV2Policy(fit_hypers=True)
    elif arm == "SCBO":
        pol = SCBOConcordeV2Policy(dim=19, seed=t_sd, fit_hypers=True)
    elif arm == "WarmStart_CEI":
        pol = WarmStartCEIConcordeV2Policy(source_bank=source_bank, top_k=3, fit_hypers=True)
    elif arm == "MSCA_Unified":
        pol = MSCAUnifiedPolicy(
            model_u, source_bank=source_bank, k_steps=k_steps, use_rollback=True,
            min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=sigma_x,
            seed=t_sd, log_weights=True,
        )
    elif arm == "WarmStart_MSCA":
        pol = WarmStartMSCAPolicy(
            model_u, source_bank=source_bank, top_k=3, n_init=N_INIT, use_shift_abort=True,
            l0_valid_fn=is_l0_valid_unit_19d, k_steps=k_steps, use_rollback=True,
            min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=sigma_x,
            seed=t_sd, log_weights=True,
        )
    else:
        raise ValueError(f"Unknown 5-seed arm: {arm}")

    U_l = [np.asarray(s["u19"], dtype=np.float64) for s in steps_log]
    Y_l = [float(s["y_obj"]) if s["y_obj"] is not None else float("nan") for s in steps_log]
    G_l = [np.asarray(s["g"], dtype=np.float64) for s in steps_log]
    V_l = [float(s["max_violation"]) for s in steps_log]
    if len(steps_log) > N_INIT:
        for st_prev in range(N_INIT, len(steps_log)):
            _ = menu_gen.generate(np.asarray(U_l[:st_prev]), np.asarray(Y_l[:st_prev]), np.asarray(V_l[:st_prev]), step=st_prev, budget=BUDGET)
        if arm == "SCBO":
            pol.fast_forward_from_history(np.asarray(Y_l), np.asarray(V_l), N_INIT)

    def _save_progress():
        ep_path.parent.mkdir(parents=True, exist_ok=True)
        feas_steps = [s for s in steps_log if s["is_feasible"] and s["fuel_burn_kg"] is not None]
        best_s = min(feas_steps, key=lambda x: x["fuel_burn_kg"]) if feas_steps else None
        payload = dict(
            schema="msca_unified_stage2a_5seeds_episode_v1",
            updated_at=now_iso(),
            task=task.to_dict(), arm=arm, seed_idx=seed_idx, seed=t_sd,
            budget=BUDGET, n_init=N_INIT,
            n_completed=len(steps_log), is_complete=(len(steps_log) >= BUDGET),
            is_feasible_found=(best_s is not None),
            first_feas_step=(next((s["step"] for s in steps_log if s["is_feasible"]), None)),
            n_feasible=len(feas_steps),
            early_feas_rate_15_pct=round(100.0 * sum(1 for s in steps_log[:15] if s["is_feasible"]) / max(len(steps_log[:15]), 1), 2),
            best_fuel_kg=(best_s["fuel_burn_kg"] if best_s else None),
            best_mtow_kg=(best_s["MTOW_kg"] if best_s else None),
            best_ld_cr=(best_s["LD_cr"] if best_s else None),
            best_tofl_m=(best_s["TOFL_m"] if best_s else None),
            best_sm_low=(best_s["SM_low"] if best_s else None),
            best_sm_cr=(best_s["SM_cr"] if best_s else None),
            best_cnb=(best_s["Cn_beta_cr_per_deg"] if best_s else None),
            best_boom_pa=(best_s["boom_dp_max_pa"] if best_s else None),
            best_ar=(best_s["AR"] if best_s else None),
            best_alpha_cr_deg=(best_s["alpha_cr_deg"] if best_s else None),
            best_design_19d=(best_s["design_19d"] if best_s else None),
            best_u19=(best_s["u19"] if best_s else None),
            min_violation=min((s["max_violation"] for s in steps_log), default=1.0),
            steps=steps_log,
            weight_trace=(pol.weight_trace if hasattr(pol, "weight_trace") else []),
        )
        tmp = ep_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        tmp.replace(ep_path)
        return payload

    for st in range(len(steps_log), BUDGET):
        if st < N_INIT:
            u_next = init_U[st].copy()
            pol_info = dict(phase="shared_init_sobol")
            select_ms = 0.0
        else:
            U_a, Y_a, G_a, V_a = np.asarray(U_l), np.asarray(Y_l), np.asarray(G_l), np.asarray(V_l)
            ts0 = time.perf_counter()
            menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
            u_next, pol_info = pol.select(U_a, Y_a, G_a, V_a, menu, tau_feat, step=st, budget=BUDGET)
            select_ms = round((time.perf_counter() - ts0) * 1000.0, 2)

        d19 = ConcordeDesign19D.from_unit(u_next)
        did = f"W{seed_idx}_{task.task_id}__{arm}__s{st+1:02d}"
        ev = runner.evaluate_design(d19, design_id=did, mach_grid=mach_grid, lc_override=lc_prod, cleanup_work=True)
        mres = evaluate_concorde_v2_mission(ev, task, design_override=d19).to_dict()

        g_vec = mres["g"]
        v_max = float(mres["max_violation"])
        is_f = bool(mres["is_feasible"])
        y_obj = float(mres["fuel_burn_kg"]) if (is_f and mres["fuel_burn_kg"] is not None) else None

        U_l.append(u_next.copy())
        Y_l.append(y_obj if y_obj is not None else float("nan"))
        G_l.append(np.asarray(g_vec, dtype=np.float64))
        V_l.append(v_max)

        gm = ev.get("l0", {}).get("geometry_metrics") or {}
        step_rec = dict(
            step=st + 1, design_id=did, geom_key=d19.geom_key(), full_key=d19.full_key(),
            u19=[round(float(x), 6) for x in u_next], design_19d=d19.to_dict(),
            S_ref_full_m2=gm.get("S_ref_full_m2"), half_span_m=gm.get("half_span_m"), AR=gm.get("AR"),
            cfd_status=ev["status"], n_cases_ok=ev["n_cases_ok"], n_cases_total=ev["n_cases_total"],
            n_cases_diverged=sum(1 for c in ev.get("cases", []) if c.get("status") == "CFD_DIVERGED"),
            n_cases_unconverged=sum(1 for c in ev.get("cases", []) if c.get("status") == "CFD_UNCONVERGED"),
            n_cases_fallback=sum(1 for c in ev.get("cases", []) if c.get("fallback_triggered")),
            cache_hits=ev["timing"]["cache_hits"], ro_hydrated_cases=ev["timing"].get("ro_hydrated_cases", 0),
            new_su2_runs=ev["timing"]["new_su2_runs"], su2_wall_s=ev["timing"]["su2_wall_s"],
            su2_core_s=ev["timing"]["su2_core_s"], gmsh_core_s=ev["timing"]["gmsh_core_s"],
            select_ms=select_ms, is_feasible=is_f, y_obj=y_obj,
            fuel_burn_kg=mres["fuel_burn_kg"], fuel_total_kg=mres["fuel_total_kg"],
            MTOW_kg=mres["MTOW_kg"], OEW_kg=mres["OEW_kg"], LD_cr=mres["LD_cr"],
            dCD_trim_cr=mres["dCD_trim_cr"], alpha_cr_deg=mres["alpha_cr_deg"],
            TOFL_m=mres["TOFL_m"], V_app_ms=mres["V_app_ms"],
            SM_cr=mres["SM_cr"], SM_low=mres["SM_low"],
            delta_e_cr_deg=mres["delta_e_cr_deg"], delta_e_rot_deg=mres["delta_e_rot_deg"],
            Cn_beta_cr_per_deg=mres["Cn_beta_cr_per_deg"], V_vtail=mres["V_vtail"],
            boom_dp_max_pa=mres["boom_dp_max_pa"], boom_pldb=mres["boom_pldb"],
            g=g_vec, max_violation=v_max, dominant_constraint=mres["dominant_constraint"],
            pol_info=pol_info,
        )
        steps_log.append(step_rec)
        cur_p = _save_progress()
        if (st + 1) in (6, 15, 25, 40):
            print(
                f"  [W{seed_idx} {task.task_id:25s} | {arm:14s} | {st+1:2d}/{BUDGET}] "
                f"hits={ev['timing']['cache_hits']}/5 feas={str(is_f):5s} EF15={cur_p['early_feas_rate_15_pct']:4.1f}% "
                f"best={cur_p['best_fuel_kg']}kg minV={cur_p['min_violation']:.4f} RAM={get_free_ram_gib():.1f}GiB",
                flush=True,
            )

    return _save_progress()


def _bootstrap_ci95(arr: list[float], n_boot: int = 4000, seed: int = 2026) -> list[float] | None:
    if len(arr) < 2:
        return None
    rng = np.random.default_rng(seed)
    a = np.asarray(arr, dtype=np.float64)
    idx = rng.integers(0, len(a), size=(n_boot, len(a)))
    means = np.mean(a[idx], axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return [round(float(lo), 4), round(float(hi), 4)]


def _holm_correct(p_map: dict[str, float | None]) -> dict[str, float | None]:
    valid = [(k, v) for k, v in p_map.items() if v is not None]
    valid.sort(key=lambda kv: kv[1])
    m = len(valid)
    out: dict[str, float | None] = {k: None for k in p_map}
    running = 0.0
    for rank, (k, p) in enumerate(valid):
        adj = min(1.0, p * (m - rank))
        running = max(running, adj)
        out[k] = round(float(running), 6)
    return out


def synthesize_5seed_audit(
    all_tasks: list[ConcordeV2TLARTask],
    seed_indices: list[int],
    ep_dir: Path,
    archived_p3: dict[str, Any],
    s2a_seed0: dict[str, Any],
    out_path: Path,
    min_free_ram: float,
    wall_elapsed_s: float,
    prewarm_logs: dict[str, Any],
) -> dict[str, Any]:
    """Build full multi-seed statistical summary (works cleanly for both 3-seed interim and 5-seed final!)."""
    # Gather all completed episodes: episodes[tid][seed_idx][arm]
    episodes: dict[str, dict[int, dict[str, dict[str, Any]]]] = {tk.task_id: {} for tk in all_tasks}
    for tk in all_tasks:
        tid = tk.task_id
        for sidx in seed_indices:
            episodes[tid][sidx] = {}
            for arm in ARMS_5:
                if sidx == 0:
                    if arm in ("MSCA_Unified", "WarmStart_MSCA"):
                        episodes[tid][0][arm] = s2a_seed0["new_episodes"][tid][arm]
                    else:
                        episodes[tid][0][arm] = archived_p3["tasks"][tid]["arms"][arm]
                else:
                    p = ep_dir / f"{tid}__seed{sidx}__{arm}.json"
                    if p.is_file():
                        d = json.loads(p.read_text(encoding="utf-8"))
                        if d.get("is_complete") and len(d.get("steps", [])) >= BUDGET:
                            episodes[tid][sidx][arm] = d

    # Reference best-known strictly feasible fuel per target across ALL seeds & ALL 5 arms
    ref_fuel: dict[str, float | None] = {}
    for tk in all_tasks:
        tid = tk.task_id
        fs = [
            float(st["fuel_burn_kg"])
            for sidx in episodes[tid]
            for ad in episodes[tid][sidx].values()
            for st in ad.get("steps", [])[:BUDGET]
            if st.get("is_feasible") and st.get("fuel_burn_kg") is not None
        ]
        ref_fuel[tid] = min(fs) if fs else None

    def _ep_stats(tid: str, ad: dict[str, Any]) -> dict[str, Any]:
        ref = ref_fuel[tid]
        steps = ad.get("steps", [])[:BUDGET]
        ef15 = 100.0 * sum(1 for s in steps[:15] if s.get("is_feasible")) / max(len(steps[:15]), 1)
        ff = next((int(s["step"]) for s in steps if s.get("is_feasible")), BUDGET + 1)
        best_f_curve, min_v_curve, pen_gap_curve, wall_curve = [], [], [], []
        bf, mv, t_acc = math.inf, math.inf, 0.0
        # Real wall-clock per step (if cache hit, attribute median uncached 5-case SU2 wall time ~40s so wall-clock is uncached-fair!)
        uncached_w = [float(s.get("su2_wall_s", 0.0)) for s in steps if int(s.get("new_su2_runs", 0)) >= 5 and float(s.get("su2_wall_s", 0.0)) > 1.0]
        med_w = float(np.median(uncached_w)) if uncached_w else 40.0
        for s in steps:
            ws = float(s.get("su2_wall_s", 0.0))
            if int(s.get("new_su2_runs", 0)) < 5 or ws < 1.0:
                ws = med_w
            t_acc += ws + float(s.get("select_ms", 0.0)) / 1000.0
            wall_curve.append(round(t_acc, 1))
            v = float(s.get("max_violation", 1.0))
            mv = min(mv, v)
            if s.get("is_feasible") and s.get("fuel_burn_kg") is not None:
                bf = min(bf, float(s["fuel_burn_kg"]))
            best_f_curve.append(bf if math.isfinite(bf) else None)
            min_v_curve.append(mv)
            if math.isfinite(bf) and ref is not None:
                pen_gap_curve.append((bf - ref) / ref * 100.0)
            else:
                pen_gap_curve.append(60.0 + 100.0 * mv)
        # Penalized fuel for boxplots (feasible fuel or ref*(1.6 + minV) if infeasible)
        s15_f = best_f_curve[min(14, len(best_f_curve)-1)]
        s40_f = best_f_curve[-1]
        pen_f15 = s15_f if s15_f is not None else ((ref or 50000.0) * (1.6 + min_v_curve[min(14, len(min_v_curve)-1)]))
        pen_f40 = s40_f if s40_f is not None else ((ref or 50000.0) * (1.6 + min_v_curve[-1]))
        return dict(
            feas_hit=(s40_f is not None),
            first_feas_pen=ff,
            early_feas_rate_15_pct=round(ef15, 2),
            step15_best_fuel_kg=s15_f,
            final_best_fuel_kg=s40_f,
            step15_pen_fuel_kg=round(pen_f15, 2),
            final_pen_fuel_kg=round(pen_f40, 2),
            step15_min_viol=round(min_v_curve[min(14, len(min_v_curve)-1)], 5),
            final_min_viol=round(min_v_curve[-1], 5),
            step15_pen_gap_pct=round(pen_gap_curve[min(14, len(pen_gap_curve)-1)], 3),
            final_pen_gap_pct=round(pen_gap_curve[-1], 3),
            pen_gap_curve=[round(x, 3) for x in pen_gap_curve],
            min_viol_curve=[round(x, 5) for x in min_v_curve],
            wall_s_curve=wall_curve,
        )

    # Per-target summary
    by_target = {}
    ep_metrics_table = {}  # (tid, sidx, arm) -> stats
    for tk in all_tasks:
        tid = tk.task_id
        t_arms = {}
        for arm in ARMS_5:
            rows = []
            for sidx in seed_indices:
                ad = episodes[tid].get(sidx, {}).get(arm)
                if ad is not None:
                    st = _ep_stats(tid, ad)
                    ep_metrics_table[(tid, sidx, arm)] = st
                    rows.append(st)
            if not rows:
                continue
            f40_ok = [r["final_best_fuel_kg"] for r in rows if r["final_best_fuel_kg"] is not None]
            f15_ok = [r["step15_best_fuel_kg"] for r in rows if r["step15_best_fuel_kg"] is not None]
            pg40 = [r["final_pen_gap_pct"] for r in rows]
            mv40 = [r["final_min_viol"] for r in rows]
            pg_mat = np.array([r["pen_gap_curve"] for r in rows], dtype=float)
            mv_mat = np.array([r["min_viol_curve"] for r in rows], dtype=float)
            wc_mat = np.array([r["wall_s_curve"] for r in rows], dtype=float)
            t_arms[arm] = dict(
                n_seeds=len(rows),
                feas_hit_count=sum(1 for r in rows if r["feas_hit"]),
                feas_hit_rate=round(sum(1 for r in rows if r["feas_hit"]) / len(rows), 4),
                first_feas_mean=round(float(np.mean([r["first_feas_pen"] for r in rows])), 2),
                early_feas_rate_15_mean_pct=round(float(np.mean([r["early_feas_rate_15_pct"] for r in rows])), 2),
                step15_best_fuel_mean_kg=(round(float(np.mean(f15_ok)), 2) if f15_ok else None),
                final_best_fuel_mean_kg=(round(float(np.mean(f40_ok)), 2) if f40_ok else None),
                final_best_fuel_sd_kg=(round(float(np.std(f40_ok, ddof=1)), 2) if len(f40_ok) > 1 else 0.0),
                final_best_fuel_median_kg=(round(float(np.median(f40_ok)), 2) if f40_ok else None),
                final_best_fuel_iqr_kg=(round(float(np.subtract(*np.percentile(f40_ok, [75, 25]))), 2) if len(f40_ok) > 1 else 0.0),
                final_pen_gap_mean_pct=round(float(np.mean(pg40)), 3),
                final_pen_gap_sd_pct=round(float(np.std(pg40, ddof=1)), 3) if len(pg40) > 1 else 0.0,
                final_pen_gap_ci95=_bootstrap_ci95(pg40),
                min_viol_mean=round(float(np.mean(mv40)), 5),
                min_viol_sd=round(float(np.std(mv40, ddof=1)), 5) if len(mv40) > 1 else 0.0,
                step15_pen_fuel_vals_kg=[r["step15_pen_fuel_kg"] for r in rows],
                final_pen_fuel_vals_kg=[r["final_pen_fuel_kg"] for r in rows],
                step15_min_viol_vals=[r["step15_min_viol"] for r in rows],
                final_min_viol_vals=[r["final_min_viol"] for r in rows],
                pen_gap_curve_mean=[round(float(x), 3) for x in np.mean(pg_mat, axis=0)],
                pen_gap_curve_se=[round(float(x), 3) for x in (np.std(pg_mat, axis=0, ddof=1) / math.sqrt(len(rows)) if len(rows) > 1 else np.zeros(BUDGET))],
                min_viol_curve_mean=[round(float(x), 5) for x in np.mean(mv_mat, axis=0)],
                min_viol_curve_se=[round(float(x), 5) for x in (np.std(mv_mat, axis=0, ddof=1) / math.sqrt(len(rows)) if len(rows) > 1 else np.zeros(BUDGET))],
                wall_s_curve_mean=[round(float(x), 1) for x in np.mean(wc_mat, axis=0)],
            )
        by_target[tid] = dict(task=tk.to_dict(), ref_fuel_kg=ref_fuel[tid], arms=t_arms)

    # Cross-target paired summaries: overall_all25 (5 targets x n_seeds) & overall_feasible20 (4 feasible targets x n_seeds)
    def _aggregate_subset(tids: list[str]) -> dict[str, Any]:
        arms_sum = {}
        for arm in ARMS_5:
            rows = [ep_metrics_table[(tid, sidx, arm)] for tid in tids for sidx in seed_indices if (tid, sidx, arm) in ep_metrics_table]
            if not rows:
                continue
            pg40 = [r["final_pen_gap_pct"] for r in rows]
            pg15 = [r["step15_pen_gap_pct"] for r in rows]
            ef15 = [r["early_feas_rate_15_pct"] for r in rows]
            ff = [r["first_feas_pen"] for r in rows]
            mv = [r["final_min_viol"] for r in rows]
            arms_sum[arm] = dict(
                n_episodes=len(rows),
                feas_hit_rate=round(sum(1 for r in rows if r["feas_hit"]) / len(rows), 4),
                first_feas_mean=round(float(np.mean(ff)), 2),
                early_feas_rate_15_mean_pct=round(float(np.mean(ef15)), 2),
                step15_pen_gap_mean_pct=round(float(np.mean(pg15)), 3),
                final_pen_gap_mean_pct=round(float(np.mean(pg40)), 3),
                final_pen_gap_sd_pct=round(float(np.std(pg40, ddof=1)), 3) if len(pg40) > 1 else 0.0,
                final_pen_gap_median_pct=round(float(np.median(pg40)), 3),
                final_pen_gap_iqr_pct=round(float(np.subtract(*np.percentile(pg40, [75, 25]))), 3) if len(pg40) > 1 else 0.0,
                final_pen_gap_ci95=_bootstrap_ci95(pg40),
                min_viol_mean=round(float(np.mean(mv)), 5),
            )
        paired = {}
        for focus in ("MSCA_Unified", "WarmStart_MSCA"):
            paired[focus] = {}
            raw_p_two = {}
            for other in ARMS_5:
                if other == focus:
                    continue
                pairs = [
                    (ep_metrics_table[(tid, sidx, focus)]["final_pen_gap_pct"], ep_metrics_table[(tid, sidx, other)]["final_pen_gap_pct"])
                    for tid in tids for sidx in seed_indices
                    if (tid, sidx, focus) in ep_metrics_table and (tid, sidx, other) in ep_metrics_table
                ]
                if not pairs:
                    continue
                va = np.array([p[0] for p in pairs]); vb = np.array([p[1] for p in pairs])
                diffs = va - vb
                w = int(np.sum(diffs < -1e-6)); l = int(np.sum(diffs > 1e-6)); t = len(pairs) - w - l
                nz = diffs[np.abs(diffs) > 1e-9]
                p_two = p_less = None
                if len(nz) >= 5:
                    try:
                        _, p_two = wilcoxon(nz, alternative="two-sided", zero_method="wilcox")
                        _, p_less = wilcoxon(nz, alternative="less", zero_method="wilcox")
                    except Exception:
                        pass
                raw_p_two[other] = float(p_two) if p_two is not None else None
                paired[focus][other] = dict(
                    n=len(pairs), win=w, tie=t, loss=l,
                    win_rate=round((w + 0.5 * t) / len(pairs), 4),
                    mean_diff_pct=round(float(np.mean(diffs)), 4),
                    diff_ci95=_bootstrap_ci95(diffs.tolist()),
                    p_two=(round(float(p_two), 6) if p_two is not None else None),
                    p_less=(round(float(p_less), 6) if p_less is not None else None),
                )
            holm = _holm_correct(raw_p_two)
            for other, hp in holm.items():
                if other in paired[focus]:
                    paired[focus][other]["p_holm"] = hp
        return dict(arms=arms_sum, paired=paired)

    # Compute exact new Waves 1..4 SU2 compute & cache ledger
    tot_des = tot_ok = tot_tot = tot_div = tot_unc = tot_new = tot_hits = tot_ro = 0
    tot_su2_cs = tot_gmsh_cs = 0.0
    for tk in all_tasks:
        for sidx in seed_indices:
            if sidx == 0:
                continue
            for arm, ep in episodes[tk.task_id].get(sidx, {}).items():
                for s in ep.get("steps", []):
                    tot_des += 1
                    tot_ok += int(s.get("n_cases_ok", 0)); tot_tot += int(s.get("n_cases_total", 0))
                    tot_div += int(s.get("n_cases_diverged", 0)); tot_unc += int(s.get("n_cases_unconverged", 0))
                    tot_new += int(s.get("new_su2_runs", 0)); tot_hits += int(s.get("cache_hits", 0))
                    tot_ro += int(s.get("ro_hydrated_cases", 0))
                    tot_su2_cs += float(s.get("su2_core_s", 0.0)); tot_gmsh_cs += float(s.get("gmsh_core_s", 0.0))

    feas_4 = [tk.task_id for tk in all_tasks if tk.task_id != "P3_ADAPT_M202_HiddenShift"]
    all_5 = [tk.task_id for tk in all_tasks]
    doc = dict(
        schema="msca_unified_stage2a_concorde19d_5seeds_v1",
        generated_at=now_iso(),
        completed_seed_indices=seed_indices,
        seed_schedule={str(k): SEED_SCHEDULE[k] for k in seed_indices},
        min_free_ram_gib=round(min_free_ram, 3),
        wall_elapsed_s=round(wall_elapsed_s, 1),
        prewarm_logs=prewarm_logs,
        new_waves_compute_ledger=dict(
            designs_billed=tot_des,
            su2_cases_total_billed=tot_tot,
            su2_cases_ok=tot_ok,
            cfd_diverged_cases=tot_div,
            cfd_unconverged_cases=tot_unc,
            strict_convergence_rate=round(tot_ok / max(tot_tot, 1), 4),
            new_su2_runs=tot_new,
            total_cache_hits=tot_hits,
            ro_hydrated_cases=tot_ro,
            cache_hit_rate=round(tot_hits / max(tot_tot, 1), 4),
            su2_core_hours=round(tot_su2_cs / 3600.0, 3),
            gmsh_core_hours=round(tot_gmsh_cs / 3600.0, 3),
            total_core_hours=round((tot_su2_cs + tot_gmsh_cs) / 3600.0, 3),
        ),
        by_target_5seeds=by_target,
        overall_all25=_aggregate_subset(all_5),
        overall_feasible20=_aggregate_subset(feas_4),
    )
    out_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return doc


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 2A-5Seeds: 19D Concorde 5-Target x 5-Seed Live SU2 Campaign (Issue #40)")
    ap.add_argument("--waves", default="1,2,3,4", help="Comma-separated wave indices in {1,2,3,4} (seed 0 always reused)")
    ap.add_argument("--concurrent-arms", type=int, default=5)
    ap.add_argument("--ranks", type=int, default=4)
    ap.add_argument("--gmsh-threads", type=int, default=1)
    ap.add_argument("--lc-airframe", type=float, default=0.36)
    ap.add_argument("--audit-only", action="store_true")
    args = ap.parse_args()

    t0 = time.perf_counter()
    waves = [int(x.strip()) for x in args.waves.split(",") if x.strip()]
    val_dir = HERE / "validation"
    frozen_dir = HERE / "runs" / "frozen"
    cache_run_dir = HERE / "runs" / "stage2a_concorde19d"
    run5_dir = HERE / "runs" / "stage2a_concorde19d_5seeds"
    ep_dir = run5_dir / "episodes"
    ep_dir.mkdir(parents=True, exist_ok=True)

    ckpt_p = frozen_dir / "msca_unified_concorde19d.pt"
    model_u, cfg_u, ckpt_sha = load_unified_checkpoint(ckpt_p)
    source_bank = json.loads((frozen_dir / "source_bank_concorde19d.json").read_text(encoding="utf-8"))

    c_val = CONCORDE_V2_DIR / "validation"
    all_tasks = load_locked_stage3_5_targets(c_val)
    archived_p3 = json.loads((c_val / "stage3_live_su2_results_v2.json").read_text(encoding="utf-8"))
    s2a_seed0 = json.loads((val_dir / "stage2a_concorde19d_live_su2.json").read_text(encoding="utf-8"))

    runner = LockSafeDualCacheSU2Runner(
        ro_cache_dirs=[CONCORDE_V2_RO_RUNS / "stage3_live" / "su2_cache", CONCORDE_V2_RO_RUNS / "source240" / "su2_cache"],
        cache_dir=cache_run_dir / "su2_cache",
        work_dir=run5_dir / "su2_work",
        ledger_path=run5_dir / "stage2a_5seeds_su2_ledger.jsonl",
        ranks=args.ranks, gmsh_threads=args.gmsh_threads, lc_airframe=args.lc_airframe, use_warm_start=True,
    )

    min_free_ram = get_free_ram_gib()
    prewarm_logs: dict[str, Any] = {}

    if not args.audit_only:
        print(
            f"[STAGE 2A-5SEEDS] Frozen 19D MSCA SHA256={ckpt_sha[:16]}... | "
            f"Running Waves {waves} (Seed 0 REUSED 100%, 5 targets x 5 arms/wave, workers={args.concurrent_arms}, ranks={args.ranks})",
            flush=True,
        )
        for w in waves:
            base_seed = SEED_SCHEDULE[w]
            print(f"\n================ WAVE {w} (seed_idx={w}, base_seed={base_seed}) ================", flush=True)
            prewarm_logs[f"wave_{w}"] = prewarm_wave_shared_prefixes(
                all_tasks, w, base_seed, runner, args.lc_airframe, max_workers=args.concurrent_arms
            )
            fr = get_free_ram_gib()
            if fr > 0:
                min_free_ram = min(min_free_ram, fr)

            # Execute all 25 (target, arm) episodes of Wave w in parallel (with LockSafe cache deduplication!)
            # Order jobs so WarmStart arms run early and hit Seed-0 cache immediately, and all 5 targets spread evenly!
            jobs = []
            for arm in ("WarmStart_MSCA", "WarmStart_CEI", "MSCA_Unified", "LogCEI", "SCBO"):
                for tk in all_tasks:
                    t_sd = base_seed + TARGET_OFFSETS[tk.task_id]
                    jobs.append((tk, w, t_sd, arm))

            with ThreadPoolExecutor(max_workers=args.concurrent_arms) as ex:
                futs = {
                    ex.submit(
                        run_5seed_episode, tk, w, t_sd, arm, runner,
                        copy.deepcopy(model_u), cfg_u, source_bank,
                        ep_dir / f"{tk.task_id}__seed{w}__{arm}.json", args.lc_airframe,
                    ): (tk.task_id, w, arm)
                    for tk, w, t_sd, arm in jobs
                }
                for f in as_completed(futs):
                    tid_d, w_d, arm_d = futs[f]
                    ep = f.result()
                    fr = get_free_ram_gib()
                    if fr > 0:
                        min_free_ram = min(min_free_ram, fr)
                    print(
                        f"=== [W{w_d} DONE] {tid_d:25s} | {arm_d:14s} | feas={str(ep['is_feasible_found']):5s} "
                        f"({ep['n_feasible']:2d}/40, EF15={ep['early_feas_rate_15_pct']:4.1f}%) | "
                        f"best={ep['best_fuel_kg']}kg | minV={ep['min_violation']:.4f} | minRAM={min_free_ram:.1f}GiB ===",
                        flush=True,
                    )

            # Save interim checkpoint audit after every wave (especially Wave 2 = 3/5 seeds milestone!)
            avail_seeds = [0] + [si for si in (1, 2, 3, 4) if all((ep_dir / f"{tk.task_id}__seed{si}__{a}.json").is_file() for tk in all_tasks for a in ARMS_5)]
            interim_p = val_dir / (f"stage2a_concorde19d_{len(avail_seeds)}seeds_interim.json" if len(avail_seeds) < 5 else "stage2a_concorde19d_5seeds_live_su2.json")
            doc_w = synthesize_5seed_audit(
                all_tasks, avail_seeds, ep_dir, archived_p3, s2a_seed0, interim_p,
                min_free_ram, time.perf_counter() - t0, prewarm_logs,
            )
            print(f"\n[WAVE {w} AUDIT SAVED] {interim_p} (seeds={avail_seeds}) | core_h={doc_w['new_waves_compute_ledger']['total_core_hours']} | hit_rate={doc_w['new_waves_compute_ledger']['cache_hit_rate']*100:.1f}%", flush=True)
            for arm, ad in doc_w["overall_feasible20"]["arms"].items():
                print(f"  [Feas4 x {len(avail_seeds)}s] {arm:15s} | hit={ad['feas_hit_rate']*100:5.1f}% | FF={ad['first_feas_mean']:5.2f} | EF15={ad['early_feas_rate_15_mean_pct']:5.1f}% | PenGap={ad['final_pen_gap_mean_pct']:6.2f}%", flush=True)

    # Final full-5-seed synthesis & champion upgrade check if all 5 seeds exist
    avail_all = [0] + [si for si in (1, 2, 3, 4) if all((ep_dir / f"{tk.task_id}__seed{si}__{a}.json").is_file() for tk in all_tasks for a in ARMS_5)]
    if len(avail_all) == 5:
        out_5 = val_dir / "stage2a_concorde19d_5seeds_live_su2.json"
        doc_final = synthesize_5seed_audit(
            all_tasks, avail_all, ep_dir, archived_p3, s2a_seed0, out_5,
            min_free_ram, time.perf_counter() - t0, prewarm_logs,
        )
        # Check if any new seed improved over 105c3278 champions
        champs_prev = s2a_seed0["champions_updated"]
        best_over_5: dict[str, Any] = {}
        need_upgrade = False
        for tk in all_tasks:
            tid = tk.task_id
            prev_c = champs_prev[tid]
            prev_f = prev_c.get("online_5case_fuel_kg") if prev_c.get("is_strictly_feasible_champion", True) else None
            best_ep = None
            best_arm_5 = None
            best_seed_5 = None
            best_val = float(prev_f) if prev_f is not None else math.inf
            for sidx in (1, 2, 3, 4):
                for arm in ("MSCA_Unified", "WarmStart_MSCA", "WarmStart_CEI", "LogCEI", "SCBO"):
                    ep = json.loads((ep_dir / f"{tid}__seed{sidx}__{arm}.json").read_text(encoding="utf-8"))
                    if ep.get("is_feasible_found") and ep.get("best_fuel_kg") is not None and float(ep["best_fuel_kg"]) < best_val - 1.0:
                        best_val = float(ep["best_fuel_kg"])
                        best_ep = ep
                        best_arm_5 = arm
                        best_seed_5 = sidx
            if best_ep is not None:
                need_upgrade = True
                best_over_5[tid] = dict(improved=True, arm=best_arm_5, seed_idx=best_seed_5, new_online_fuel_kg=best_val, prev_online_fuel_kg=prev_f, episode=best_ep)
            else:
                best_over_5[tid] = dict(improved=False, prev_champion_kept=prev_c.get("winning_arm"), prev_online_fuel_kg=prev_f)

        doc_final["champion_upgrade_check"] = {
            tid: {k: v for k, v in rec.items() if k != "episode"} for tid, rec in best_over_5.items()
        }
        if need_upgrade:
            # Build synthetic merged_tasks structure for audit_new_champions_and_rans only for improved targets
            merged_up = {}
            for tk in all_tasks:
                tid = tk.task_id
                if best_over_5[tid]["improved"]:
                    # Put winning episode under "MSCA_Unified" or actual arm name (ensure it's audited!)
                    ep_win = best_over_5[tid]["episode"]
                    arm_win = best_over_5[tid]["arm"]
                    merged_up[tid] = dict(task=tk.to_dict(), arms={arm_win: ep_win})
                else:
                    merged_up[tid] = dict(task=tk.to_dict(), arms={})
            # Temporarily allow all 5 arms as eligible champions in audit_new_champions_and_rans
            import stage2a_concorde19d_live_su2 as _s2a_mod
            old_ua = _s2a_mod.UNIFIED_ARMS_2A
            _s2a_mod.UNIFIED_ARMS_2A = list(ARMS_5)
            try:
                up_res = audit_new_champions_and_rans(
                    all_tasks, merged_up, champs_prev, runner, args.lc_airframe, val_dir, HERE / "champions", rans_ranks=16
                )
            finally:
                _s2a_mod.UNIFIED_ARMS_2A = old_ua
            doc_final["champions_updated_5seeds"] = up_res["champions"]
            doc_final["new_l3_rans_cases_5seeds"] = up_res["new_l3_rans_cases"]
        else:
            doc_final["champions_updated_5seeds"] = champs_prev
            doc_final["new_l3_rans_cases_5seeds"] = []
        out_5.write_text(json.dumps(doc_final, indent=2), encoding="utf-8")
        print(f"\n[STAGE 2A-5SEEDS ALL 5 SEEDS COMPLETE!] Saved {out_5}", flush=True)


if __name__ == "__main__":
    main()
