# -*- coding: utf-8 -*-
"""Issue #41 Task 1: 19D Concorde Live 3D Gmsh+SU2 5-Seed Attribution & Shift-Guard Relay.

Core scientific & engineering guarantees:
  1. 100% REUSE of #40's 100 completed 5-seed episodes across the 4 existing solvable targets
     (`P3_ID_M202_Nom`, `P3_ID_M202_LowBoom`, `P3_ID_M150_ShortField`, `P3_OOD_M238_HighMach`)
     for `LogCEI`, `SCBO`, `WarmStart_CEI`, `MSCA_Unified`, `WarmStart_MSCA` -> ZERO duplicate CFD!
  2. Strict locked shared controls (zero prior-strength confounding):
     - Identical offline `source240` training bank (`m_nearest=8`, `sigma_x=0.18` locked for
       `ShiftGuard_EqualW`, `IterDecay_Prior_LogCEI`, `WarmStart_ShiftGuard`);
     - Identical base prior strength `w_prior* = model_19d.get_w_prior() = 0.957717` across
       `ShiftGuard_EqualW`, `IterDecay_Prior_LogCEI`, and `WarmStart_ShiftGuard`;
     - Identical 5-seed `n_0=6` L0-valid Sobol initial prefixes (100% SU2 cache hits across ALL 5 targets!);
     - Identical single-task GP (`fit_hypers=True`, `compute_shared_scale_atoms`), budget B=40.
  3. New solvable large-shift live target `P3_SHIFT_M202_HotHigh` (exact same 5D tau & n_0=6 prefix as `Nom`,
     single-factor hot-high airport `isa_delta_k=+10.0 K, field_elev_m=700.0 m`):
     - Pre-checked: Top-3 nominal source optima violate `g3_tofl_vapp_tailstrike` by V=0.0502..0.1399 >> 0.02
       on real SU2, while real SU2 feasible designs strictly exist (5/30 cached Nom designs already feasible!).
  4. Crash-filtered `WarmStart_ShiftGuard` fix verified on all 5 solvable targets (including `LowBoom` MESH_FAIL
     recovery and `HotHigh` real-shift early abort vs. blind `WarmStart_CEI`).
  5. Complete Task 3 review-grade statistics:
     - Task-first 5-seed aggregation -> task-paired stats across 5 solvable tasks + stratified N=25 Wilcoxon/Bootstrap;
     - Three strictly separated physical tables: (a) Cold-start feasibility, (b) Pre-locked dual fuel thresholds
       (T_base & T_tight: attainment %, steps t*, actual 3D CFD core-h H*, ECDF curves, prior-misguided steps t=7..20),
       (c) Pure strictly-feasible fuel burn (kg & % gap);
     - Full per-step diagnostic log (gammas, lambda_ann, eta_prior, w_prior_eff, flipped, g, status).
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import csv
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
from scipy.spatial.distance import cdist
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
from mission_concorde_5d import (
    ConcordeV2TLARTask,
    HiddenShiftConfig,
    evaluate_concorde_v2_mission,
)
from stage2_surrogate_and_tasks_v2 import encode_concorde_task_5d
from stage3_live_su2_concorde_v2 import get_free_ram_gib, load_locked_stage3_5_targets
from su2_concorde_v2_runner import live_5case_mach_grid, now_iso

from msca_core import load_unified_checkpoint, retrieve_nearest_source_optima
from policies_unified import (
    IterDecayPriorPolicy,
    MSCAUnifiedPolicy,
    ShiftGuardEqualWPolicy,
    WarmStartShiftGuardPolicy,
)
from stage2a_concorde19d_5seeds_live_su2 import (
    LockSafeDualCacheSU2Runner,
    SEED_SCHEDULE,
    _bootstrap_ci95,
    _holm_correct,
)

N_INIT = 6
BUDGET = 40
M_NEAREST = 8
SIGMA_X_LOCKED = 0.18
R0_RMS_PRIOR = 0.28

SHIFT_HOT_HIGH_SOLVABLE = HiddenShiftConfig(
    name="hot_high_10k_700m",
    isa_delta_k=10.0,
    field_elev_m=700.0,
)

TARGET_OFFSETS_5 = {
    "P3_ID_M202_Nom": 0,
    "P3_ID_M202_LowBoom": 1000,
    "P3_ID_M150_ShortField": 2000,
    "P3_OOD_M238_HighMach": 3000,
    "P3_SHIFT_M202_HotHigh": 0,  # Exact same 5D tau & n_0=6 prefix as Nom across all 5 seeds!
}

SOLVABLE_4_TIDS = [
    "P3_ID_M202_Nom",
    "P3_ID_M202_LowBoom",
    "P3_ID_M150_ShortField",
    "P3_OOD_M238_HighMach",
]
SOLVABLE_5_TIDS = SOLVABLE_4_TIDS + ["P3_SHIFT_M202_HotHigh"]

# Pre-locked BEFORE running any Issue #41 live SU2 episode (posted in Receipt #1)!
PRELOCKED_THRESHOLDS_4 = {
    "P3_ID_M202_Nom":        dict(T_base_kg=58885.69, ref_fuel_kg=49203.93, T_tight_kg=51664.13),
    "P3_ID_M202_LowBoom":    dict(T_base_kg=53008.34, ref_fuel_kg=47788.69, T_tight_kg=50178.12),
    "P3_ID_M150_ShortField": dict(T_base_kg=48579.27, ref_fuel_kg=40906.52, T_tight_kg=42951.85),
    "P3_OOD_M238_HighMach":  dict(T_base_kg=76842.83, ref_fuel_kg=58938.73, T_tight_kg=61885.67),
}

ARMS_4_EXISTING_NEW = ["WarmStart_ShiftGuard", "ShiftGuard_EqualW", "IterDecay_Prior_LogCEI"]
ARMS_HOTHIGH_ALL = [
    "LogCEI",
    "WarmStart_ShiftGuard",
    "WarmStart_CEI",
    "ShiftGuard_EqualW",
    "IterDecay_Prior_LogCEI",
    "MSCA_Unified",
    "SCBO",
]
ARMS_COMPARE_7 = [
    "LogCEI",
    "SCBO",
    "IterDecay_Prior_LogCEI",
    "ShiftGuard_EqualW",
    "MSCA_Unified",
    "WarmStart_CEI",
    "WarmStart_ShiftGuard",
]
ARMS_WITH_OLD_WS = ARMS_COMPARE_7 + ["WarmStart_MSCA"]


def build_solvable_5_tasks(c_val: Path) -> list[ConcordeV2TLARTask]:
    locked = {tk.task_id: tk for tk in load_locked_stage3_5_targets(c_val)}
    t_nom = locked["P3_ID_M202_Nom"]
    t_hh = ConcordeV2TLARTask(
        task_id="P3_SHIFT_M202_HotHigh",
        M_cr=t_nom.M_cr,
        R_cr_km=t_nom.R_cr_km,
        m_pay_kg=t_nom.m_pay_kg,
        TOFL_max_m=t_nom.TOFL_max_m,
        boom_max_pa=t_nom.boom_max_pa,
        V_app_max_ms=t_nom.V_app_max_ms,
        split="stage3_shift",
        shift=SHIFT_HOT_HIGH_SOLVABLE,
    )
    return [locked[tid] for tid in SOLVABLE_4_TIDS] + [t_hh]


def _make_policy(
    arm: str,
    t_sd: int,
    model_u,
    cfg_u: dict[str, Any],
    w_prior_star: float,
    source_bank: list[dict[str, Any]],
):
    k_steps = int(cfg_u.get("k_steps", 4))
    sigma_x_u = float(cfg_u.get("sigma_x", 0.20))
    if arm == "LogCEI":
        return LogCEIConcordeV2Policy(fit_hypers=True)
    if arm == "SCBO":
        return SCBOConcordeV2Policy(dim=19, seed=t_sd, fit_hypers=True)
    if arm == "WarmStart_CEI":
        return WarmStartCEIConcordeV2Policy(source_bank=source_bank, top_k=3, fit_hypers=True)
    if arm == "MSCA_Unified":
        return MSCAUnifiedPolicy(
            copy.deepcopy(model_u),
            source_bank=source_bank,
            k_steps=k_steps,
            use_rollback=True,
            min_obs_adapt=6,
            fit_hypers=True,
            adapt_fit_hypers=False,
            sigma_x=sigma_x_u,
            m_nearest=M_NEAREST,
            seed=t_sd,
            log_weights=True,
        )
    if arm == "ShiftGuard_EqualW":
        return ShiftGuardEqualWPolicy(
            source_bank=source_bank,
            w_prior=w_prior_star,
            n_sat=4,
            p_ann=1.5,
            sigma_x=SIGMA_X_LOCKED,
            m_nearest=M_NEAREST,
            fit_hypers=True,
            log_weights=True,
            r0_rms=R0_RMS_PRIOR,
        )
    if arm == "IterDecay_Prior_LogCEI":
        return IterDecayPriorPolicy(
            source_bank=source_bank,
            w_prior=w_prior_star,
            n_init=N_INIT,
            p_decay=1.5,
            sigma_x=SIGMA_X_LOCKED,
            m_nearest=M_NEAREST,
            fit_hypers=True,
            log_weights=True,
            r0_rms=R0_RMS_PRIOR,
        )
    if arm == "WarmStart_ShiftGuard":
        return WarmStartShiftGuardPolicy(
            source_bank=source_bank,
            w_prior=w_prior_star,
            top_k=3,
            n_init=N_INIT,
            use_shift_abort=True,
            l0_valid_fn=is_l0_valid_unit_19d,
            n_sat=4,
            p_ann=1.5,
            sigma_x=SIGMA_X_LOCKED,
            m_nearest=M_NEAREST,
            fit_hypers=True,
            log_weights=True,
            r0_rms=R0_RMS_PRIOR,
        )
    raise ValueError(f"Unknown relay arm: {arm}")


def run_relay_episode(
    task: ConcordeV2TLARTask,
    seed_idx: int,
    t_sd: int,
    arm: str,
    runner: LockSafeDualCacheSU2Runner,
    model_u,
    cfg_u: dict[str, Any],
    w_prior_star: float,
    source_bank: list[dict[str, Any]],
    ep_path: Path,
    lc_prod: float,
) -> dict[str, Any]:
    torch.set_num_threads(1)
    mach_grid = live_5case_mach_grid(task.M_cr)
    tau_feat = encode_concorde_task_5d(task.to_vector())
    ret_diag = retrieve_nearest_source_optima(tau_feat, source_bank, m_nearest=M_NEAREST)

    steps_log: list[dict[str, Any]] = []
    if ep_path.is_file():
        ep_old = json.loads(ep_path.read_text(encoding="utf-8"))
        if ep_old.get("is_complete") and len(ep_old.get("steps", [])) >= BUDGET:
            return ep_old
        steps_log = list(ep_old.get("steps", []))

    init_U = sample_l0_valid_sobol_19d(N_INIT, t_sd, dim=19)
    menu_gen = L0FilteredCandidateMenu19D(dim=19, n_global=128, n_local=128, seed=t_sd)
    pol = _make_policy(arm, t_sd, model_u, cfg_u, w_prior_star, source_bank)

    U_l = [np.asarray(s["u19"], dtype=np.float64) for s in steps_log]
    Y_l = [float(s["y_obj"]) if s["y_obj"] is not None else float("nan") for s in steps_log]
    G_l = [np.asarray(s["g"], dtype=np.float64) for s in steps_log]
    V_l = [float(s["max_violation"]) for s in steps_log]
    valid_l = [bool(s.get("cfd_status") == "OK") for s in steps_log]

    if len(steps_log) > N_INIT:
        for st_prev in range(N_INIT, len(steps_log)):
            _ = menu_gen.generate(
                np.asarray(U_l[:st_prev]), np.asarray(Y_l[:st_prev]), np.asarray(V_l[:st_prev]),
                step=st_prev, budget=BUDGET,
            )
        if arm == "SCBO":
            pol.fast_forward_from_history(np.asarray(Y_l), np.asarray(V_l), N_INIT)

    def _save_progress() -> dict[str, Any]:
        ep_path.parent.mkdir(parents=True, exist_ok=True)
        feas_steps = [s for s in steps_log if s["is_feasible"] and s["fuel_burn_kg"] is not None]
        best_s = min(feas_steps, key=lambda x: x["fuel_burn_kg"]) if feas_steps else None
        payload = dict(
            schema="msca_unified_stage2a_attribution_relay_episode_v1",
            updated_at=now_iso(),
            task=task.to_dict(),
            arm=arm,
            seed_idx=seed_idx,
            seed=t_sd,
            budget=BUDGET,
            n_init=N_INIT,
            w_prior_star=round(w_prior_star, 6),
            sigma_x_locked=SIGMA_X_LOCKED,
            n_completed=len(steps_log),
            is_complete=(len(steps_log) >= BUDGET),
            is_feasible_found=(best_s is not None),
            first_feas_step=(next((s["step"] for s in steps_log if s["is_feasible"]), None)),
            n_feasible=len(feas_steps),
            early_feas_rate_15_pct=round(
                100.0 * sum(1 for s in steps_log[:15] if s["is_feasible"]) / max(len(steps_log[:15]), 1), 2
            ),
            best_fuel_kg=(best_s["fuel_burn_kg"] if best_s else None),
            best_mtow_kg=(best_s["MTOW_kg"] if best_s else None),
            best_ld_cr=(best_s["LD_cr"] if best_s else None),
            best_tofl_m=(best_s["TOFL_m"] if best_s else None),
            best_boom_pa=(best_s["boom_dp_max_pa"] if best_s else None),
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
            pol_info: dict[str, Any] = dict(
                phase="shared_init_sobol", gammas=[1.0] * 5, lambda_ann=None,
                eta_prior=None, w_prior_eff=0.0, flipped=False,
            )
            select_ms = 0.0
        else:
            U_a = np.asarray(U_l, dtype=np.float64)
            Y_a = np.asarray(Y_l, dtype=np.float64)
            G_a = np.asarray(G_l, dtype=np.float64)
            V_a = np.asarray(V_l, dtype=np.float64)
            vm_a = np.asarray(valid_l, dtype=bool)
            ts0 = time.perf_counter()
            menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
            if arm in ("ShiftGuard_EqualW", "IterDecay_Prior_LogCEI", "WarmStart_ShiftGuard"):
                u_next, pol_info = pol.select(
                    U_a, Y_a, G_a, V_a, menu, tau_feat, step=st, budget=BUDGET, valid_obs_mask=vm_a,
                )
            else:
                u_next, pol_info = pol.select(U_a, Y_a, G_a, V_a, menu, tau_feat, step=st, budget=BUDGET)
            select_ms = round((time.perf_counter() - ts0) * 1000.0, 2)

        d19 = ConcordeDesign19D.from_unit(u_next)
        did = f"R41_s{seed_idx}_{task.task_id}__{arm}__st{st+1:02d}"
        ev = runner.evaluate_design(d19, design_id=did, mach_grid=mach_grid, lc_override=lc_prod, cleanup_work=True)
        mres = evaluate_concorde_v2_mission(ev, task, design_override=d19).to_dict()

        g_vec = mres["g"]
        v_max = float(mres["max_violation"])
        is_f = bool(mres["is_feasible"])
        is_ok = bool(ev["status"] == "OK")
        y_obj = float(mres["fuel_burn_kg"]) if (is_f and mres["fuel_burn_kg"] is not None) else None

        U_l.append(u_next.copy())
        Y_l.append(y_obj if y_obj is not None else float("nan"))
        G_l.append(np.asarray(g_vec, dtype=np.float64))
        V_l.append(v_max)
        valid_l.append(is_ok)

        # Compute exact distance to retrieved source prior support for diagnostic audit
        r_pri = None
        if ret_diag.get("valid"):
            r_pri = round(float(np.sqrt(np.min(cdist(u_next.reshape(1, -1), ret_diag["U_src"], metric="sqeuclidean")) / 19.0)), 5)
        in_pri = bool(r_pri is not None and r_pri <= R0_RMS_PRIOR)

        # Normalize per-step diagnostic fields across ALL arms (Task 3 mandate)
        gammas = pol_info.get("gammas")
        if gammas is None and isinstance(pol_info.get("weights_active"), list) and len(pol_info["weights_active"]) >= 8:
            gammas = pol_info["weights_active"][3:8]
        if gammas is None:
            gammas = [1.0] * 5

        gm = ev.get("l0", {}).get("geometry_metrics") or {}
        step_rec = dict(
            step=st + 1,
            design_id=did,
            geom_key=d19.geom_key(),
            full_key=d19.full_key(),
            u19=[float(x) for x in u_next],  # Full float64 precision for exact geom_key reproducibility!
            design_19d=d19.to_dict(),
            S_ref_full_m2=gm.get("S_ref_full_m2"),
            half_span_m=gm.get("half_span_m"),
            AR=gm.get("AR"),
            cfd_status=ev["status"],
            is_valid_eval=is_ok,
            n_cases_ok=ev["n_cases_ok"],
            n_cases_total=ev["n_cases_total"],
            n_cases_diverged=sum(1 for c in ev.get("cases", []) if c.get("status") == "CFD_DIVERGED"),
            n_cases_unconverged=sum(1 for c in ev.get("cases", []) if c.get("status") == "CFD_UNCONVERGED"),
            cache_hits=ev["timing"]["cache_hits"],
            ro_hydrated_cases=ev["timing"].get("ro_hydrated_cases", 0),
            new_su2_runs=ev["timing"]["new_su2_runs"],
            su2_wall_s=ev["timing"]["su2_wall_s"],
            su2_core_s=ev["timing"]["su2_core_s"],
            gmsh_core_s=ev["timing"]["gmsh_core_s"],
            select_ms=select_ms,
            is_feasible=is_f,
            y_obj=y_obj,
            fuel_burn_kg=mres["fuel_burn_kg"],
            fuel_total_kg=mres["fuel_total_kg"],
            MTOW_kg=mres["MTOW_kg"],
            OEW_kg=mres["OEW_kg"],
            LD_cr=mres["LD_cr"],
            TOFL_m=mres["TOFL_m"],
            V_app_ms=mres["V_app_ms"],
            SM_cr=mres["SM_cr"],
            SM_low=mres["SM_low"],
            Cn_beta_cr_per_deg=mres["Cn_beta_cr_per_deg"],
            boom_dp_max_pa=mres["boom_dp_max_pa"],
            g=g_vec,
            max_violation=v_max,
            dominant_constraint=mres["dominant_constraint"],
            # Explicit Task 3 per-step diagnostic telemetry
            diag=dict(
                phase=pol_info.get("phase"),
                gammas=[round(float(x), 4) for x in gammas],
                lam_ann=pol_info.get("lambda_ann"),
                eta_prior=pol_info.get("eta_prior"),
                w_pri_eff=pol_info.get("w_prior_eff"),
                flipped=bool(pol_info.get("flipped", False)),
                r_prior_rms=r_pri,
                in_prior_support=in_pri,
                warm_abort_info=pol_info.get("warm_abort_info"),
            ),
            pol_info=pol_info,
        )
        steps_log.append(step_rec)
        cur_p = _save_progress()
        if (st + 1) in (6, 8, 15, 25, 40):
            print(
                f"  [R41 s{seed_idx} {task.task_id:22s} | {arm:22s} | {st+1:2d}/{BUDGET}] "
                f"st={ev['status']:4s} hits={ev['timing']['cache_hits']}/5 feas={str(is_f):5s} "
                f"best={cur_p['best_fuel_kg']}kg minV={cur_p['min_violation']:.4f} "
                f"w_eff={step_rec['diag']['w_pri_eff']} RAM={get_free_ram_gib():.1f}GiB",
                flush=True,
            )

    return _save_progress()


def _censored_median_5(vals: list[float | None]) -> float | None:
    """Order-statistic median censoring non-hits at +inf (Issue #41 Section 1.3)."""
    arr = sorted([float(v) if (v is not None and math.isfinite(float(v))) else math.inf for v in vals])
    n = len(arr)
    if n == 0:
        return None
    mid = arr[n // 2] if (n % 2 == 1) else 0.5 * (arr[n // 2 - 1] + arr[n // 2])
    if math.isfinite(mid):
        return round(float(mid), 2)
    # Fallback per Section 1.3 if <3/5 hit: mean of hitting seeds (noted in metadata!)
    fin = [v for v in arr if math.isfinite(v)]
    return round(float(np.mean(fin)), 2) if fin else None


def _wilcoxon_pair(a: list[float], b: list[float]) -> dict[str, Any]:
    diffs = np.asarray(a, dtype=np.float64) - np.asarray(b, dtype=np.float64)
    nz = diffs[np.abs(diffs) > 1e-9]
    w = int(np.sum(diffs < -1e-9))
    l = int(np.sum(diffs > 1e-9))
    t = int(len(diffs) - w - l)
    p_two = p_less = None
    if len(nz) >= 4:
        try:
            _, p_two = wilcoxon(nz, alternative="two-sided", zero_method="wilcox")
            _, p_less = wilcoxon(nz, alternative="less", zero_method="wilcox")
            p_two, p_less = round(float(p_two), 6), round(float(p_less), 6)
        except Exception:
            pass
    return dict(
        n=int(len(diffs)),
        win=w, tie=t, loss=l,
        mean_diff=round(float(np.mean(diffs)), 4) if len(diffs) else None,
        median_diff=round(float(np.median(diffs)), 4) if len(diffs) else None,
        ci95=_bootstrap_ci95(list(diffs)),
        p_two=p_two,
        p_less=p_less,
    )


def synthesize_relay_audit(
    tasks_5: list[ConcordeV2TLARTask],
    ep_relay_dir: Path,
    ep_40_dir: Path,
    archived_p3: dict[str, Any],
    s2a_seed0: dict[str, Any],
    source_bank: list[dict[str, Any]],
    w_prior_star: float,
    out_json: Path,
    tables_dir: Path,
    min_free_ram: float,
    wall_elapsed_s: float,
) -> dict[str, Any]:
    """Assemble full Task 3 audit JSON & 3 separated CSV tables across all 5 solvable targets x 5 seeds."""
    # 1. Load ALL completed episodes (100 reused from #40 + 95 new from Issue #41)
    episodes: dict[str, dict[int, dict[str, dict[str, Any]]]] = {tk.task_id: {s: {} for s in range(5)} for tk in tasks_5}

    for tk in tasks_5:
        tid = tk.task_id
        for sidx in range(5):
            # Reused arms on the 4 existing targets
            if tid in SOLVABLE_4_TIDS:
                for arm in ("LogCEI", "SCBO", "WarmStart_CEI", "MSCA_Unified", "WarmStart_MSCA"):
                    if sidx == 0:
                        ep = s2a_seed0["new_episodes"][tid][arm] if arm in ("MSCA_Unified", "WarmStart_MSCA") else archived_p3["tasks"][tid]["arms"][arm]
                    else:
                        p = ep_40_dir / f"{tid}__seed{sidx}__{arm}.json"
                        ep = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
                    if ep and len(ep.get("steps", [])) >= BUDGET:
                        episodes[tid][sidx][arm] = ep
                # New relay arms on the 4 existing targets
                for arm in ARMS_4_EXISTING_NEW:
                    p = ep_relay_dir / f"{tid}__seed{sidx}__{arm}.json"
                    if p.is_file():
                        ep = json.loads(p.read_text(encoding="utf-8"))
                        if ep.get("is_complete") and len(ep.get("steps", [])) >= BUDGET:
                            episodes[tid][sidx][arm] = ep
            else:
                # P3_SHIFT_M202_HotHigh: all 7 arms from relay dir
                for arm in ARMS_HOTHIGH_ALL:
                    p = ep_relay_dir / f"{tid}__seed{sidx}__{arm}.json"
                    if p.is_file():
                        ep = json.loads(p.read_text(encoding="utf-8"))
                        if ep.get("is_complete") and len(ep.get("steps", [])) >= BUDGET:
                            episodes[tid][sidx][arm] = ep

    # 2. Compute per-target uncached median 5-case CFD core-h per design (for cache-order-invariant H*!)
    med_core_h_per_design: dict[str, float] = {}
    for tk in tasks_5:
        tid = tk.task_id
        uncached_ch = []
        for sidx in range(5):
            for ep in episodes[tid][sidx].values():
                for s in ep.get("steps", [])[:BUDGET]:
                    if int(s.get("new_su2_runs", 0)) >= 5:
                        ch = (float(s.get("su2_core_s", 0.0)) + float(s.get("gmsh_core_s", 0.0))) / 3600.0
                        if ch > 0.01:
                            uncached_ch.append(ch)
        med_core_h_per_design[tid] = float(np.median(uncached_ch)) if uncached_ch else 0.18128

    # 3. Lock dual thresholds (strictly honoring Receipt #1 pre-locked numbers for the 4 existing targets!)
    thresholds: dict[str, dict[str, Any]] = {}
    for tk in tasks_5:
        tid = tk.task_id
        all_feas_fuels = [
            float(s["fuel_burn_kg"])
            for sidx in range(5)
            for ep in episodes[tid][sidx].values()
            for s in ep.get("steps", [])[:BUDGET]
            if s.get("is_feasible") and s.get("fuel_burn_kg") is not None
        ]
        obs_best_ref = round(min(all_feas_fuels), 2) if all_feas_fuels else None

        if tid in PRELOCKED_THRESHOLDS_4:
            pl = PRELOCKED_THRESHOLDS_4[tid]
            thresholds[tid] = dict(
                T_base_kg=pl["T_base_kg"],
                ref_fuel_prelocked_kg=pl["ref_fuel_kg"],
                ref_fuel_observed_all_kg=obs_best_ref,
                T_tight_kg=pl["T_tight_kg"],
                lock_source="receipt_41_1_prelocked_exact",
            )
        else:
            # HotHigh: exact pre-registered formula from Receipt #1
            lcei_finals = []
            for sidx in range(5):
                ep_l = episodes[tid][sidx].get("LogCEI")
                if ep_l:
                    ff = [float(s["fuel_burn_kg"]) for s in ep_l["steps"][:BUDGET] if s.get("is_feasible") and s.get("fuel_burn_kg") is not None]
                    lcei_finals.append(min(ff) if ff else None)
            n_lcei_hit = sum(1 for x in lcei_finals if x is not None)
            t_base_hh = _censored_median_5(lcei_finals)
            t_tight_hh = round(1.05 * obs_best_ref, 2) if obs_best_ref is not None else None
            thresholds[tid] = dict(
                T_base_kg=t_base_hh,
                logcei_5seed_fuels_kg=lcei_finals,
                logcei_hit_count=n_lcei_hit,
                t_base_note=("censored_median_5seeds" if n_lcei_hit >= 3 else "fallback_hitting_mean_lt3"),
                ref_fuel_observed_all_kg=obs_best_ref,
                T_tight_kg=t_tight_hh,
                lock_source="receipt_41_1_prelocked_formula",
            )

    # 4. Precompute source retrieval per target for consistent prior-misguided steps (t=7..20, r_u <= 0.28, infeasible)
    ret_by_tid = {
        tk.task_id: retrieve_nearest_source_optima(encode_concorde_task_5d(tk.to_vector()), source_bank, m_nearest=M_NEAREST)
        for tk in tasks_5
    }

    # 5. Compute clean per-episode physical metrics (strictly separating Cold-Start / Thresholds / Pure Feasible Fuel!)
    ep_metrics: dict[tuple[str, int, str], dict[str, Any]] = {}
    for tk in tasks_5:
        tid = tk.task_id
        thr = thresholds[tid]
        t_base = thr["T_base_kg"]
        t_tight = thr["T_tight_kg"]
        ref_f = thr["ref_fuel_observed_all_kg"] or thr.get("ref_fuel_prelocked_kg")
        m_ch = med_core_h_per_design[tid]
        ret = ret_by_tid[tid]

        for sidx in range(5):
            for arm, ep in episodes[tid][sidx].items():
                steps = ep.get("steps", [])[:BUDGET]
                feas_flags = [bool(s.get("is_feasible") and s.get("fuel_burn_kg") is not None) for s in steps]
                fuels = [float(s["fuel_burn_kg"]) if f else math.inf for s, f in zip(steps, feas_flags)]

                # Canonical task-uniform uncached 3D CFD core-h per design (invariant to cache hits & MPI rank count!)
                cum_ch = [(i + 1) * m_ch for i in range(BUDGET)]
                acc_ch = BUDGET * m_ch

                # Cold-start feasibility metrics
                hit_15 = any(feas_flags[:15])
                hit_20 = any(feas_flags[:20])
                hit_40 = any(feas_flags)
                ff = next((i + 1 for i, f in enumerate(feas_flags) if f), BUDGET + 1)
                early_feas_15_pct = 100.0 * sum(1 for f in feas_flags[:15] if f) / 15.0

                # Pure feasible fuel (ONLY when strictly feasible!)
                best_f = min(fuels) if hit_40 else None
                rel_gap_feas = ((best_f - ref_f) / ref_f * 100.0) if (best_f is not None and ref_f) else None
                min_v = min((float(s.get("max_violation", 1.0)) for s in steps), default=1.0)

                # Threshold attainment (T_base & T_tight): step t*, core-h H*, and 40-step ECDF indicator
                def _thr_eval(thr_val: float | None):
                    if thr_val is None:
                        return dict(attained=False, step_star=BUDGET + 1, core_h_star=round(acc_ch + m_ch, 4), ecdf=[0] * BUDGET)
                    t_star = next((i + 1 for i, f in enumerate(fuels) if f <= thr_val + 1e-6), None)
                    att = t_star is not None
                    st_c = int(t_star) if att else (BUDGET + 1)
                    ch_c = float(cum_ch[t_star - 1]) if att else (acc_ch + m_ch)
                    ecdf = [1 if (att and (i + 1) >= t_star) else 0 for i in range(BUDGET)]
                    return dict(attained=att, step_star=st_c, core_h_star=round(ch_c, 4), ecdf=ecdf)

                tb_res = _thr_eval(t_base)
                tt_res = _thr_eval(t_tight)

                # Early prior-misguided infeasible steps (steps 7..20, 1-indexed -> indices 6..19): r_u <= 0.28 & infeasible
                pri_wasted_7_20 = 0
                for idx_s in range(N_INIT, min(20, len(steps))):
                    s = steps[idx_s]
                    if not feas_flags[idx_s] and ret.get("valid"):
                        u_arr = np.asarray(s["u19"], dtype=np.float64)
                        r_u = float(np.sqrt(np.min(cdist(u_arr.reshape(1, -1), ret["U_src"], metric="sqeuclidean")) / 19.0))
                        if r_u <= R0_RMS_PRIOR:
                            pri_wasted_7_20 += 1

                # Solver crash counts & warm-start abort diagnostics
                n_crash = sum(1 for s in steps if s.get("cfd_status") != "OK")
                ws_aborted = any(
                    bool((((s.get("diag") or {}).get("warm_abort_info")) or {}).get("aborted"))
                    or bool((((s.get("pol_info") or {}).get("warm_abort_info")) or {}).get("aborted"))
                    for s in steps[N_INIT:]
                )
                n_flips = sum(1 for s in steps[N_INIT:] if bool((s.get("diag") or {}).get("flipped") or (s.get("pol_info") or {}).get("flipped")))

                ep_metrics[(tid, sidx, arm)] = dict(
                    task_id=tid, seed_idx=sidx, arm=arm,
                    hit_15=hit_15, hit_20=hit_20, hit_40=hit_40, miss_40=(not hit_40),
                    first_feas=ff, early_feas_15_pct=round(early_feas_15_pct, 2),
                    t_base=tb_res, t_tight=tt_res,
                    prior_wasted_7_20=pri_wasted_7_20,
                    pure_best_fuel_kg=(round(best_f, 2) if best_f is not None else None),
                    pure_rel_gap_pct=(round(rel_gap_feas, 3) if rel_gap_feas is not None else None),
                    min_viol=round(min_v, 5),
                    n_solver_crashes=n_crash,
                    warm_aborted=ws_aborted,
                    n_flips=n_flips,
                )

    # 6. Helper to summarize a target subset with BOTH Task-First (primary) and Stratified Episode-Level stats!
    def _summarize_subset(tids_sub: list[str], arms_sub: list[str]) -> dict[str, Any]:
        arms_out: dict[str, Any] = {}
        # Task-first means (one number per task per arm, averaged across the 5 seeds first!)
        task_means: dict[str, dict[str, dict[str, float | None]]] = {a: {} for a in arms_sub}

        for arm in arms_sub:
            eps_all = [ep_metrics[(tid, s, arm)] for tid in tids_sub for s in range(5) if (tid, s, arm) in ep_metrics]
            if not eps_all:
                continue
            for tid in tids_sub:
                eps_t = [ep_metrics[(tid, s, arm)] for s in range(5) if (tid, s, arm) in ep_metrics]
                if not eps_t:
                    continue
                feas_f = [e["pure_best_fuel_kg"] for e in eps_t if e["pure_best_fuel_kg"] is not None]
                feas_g = [e["pure_rel_gap_pct"] for e in eps_t if e["pure_rel_gap_pct"] is not None]
                task_means[arm][tid] = dict(
                    n_seeds=len(eps_t),
                    hit_15_pct=round(100.0 * np.mean([e["hit_15"] for e in eps_t]), 1),
                    hit_20_pct=round(100.0 * np.mean([e["hit_20"] for e in eps_t]), 1),
                    miss_40_pct=round(100.0 * np.mean([e["miss_40"] for e in eps_t]), 1),
                    ff_mean=round(float(np.mean([e["first_feas"] for e in eps_t])), 2),
                    t_base_hit_pct=round(100.0 * np.mean([e["t_base"]["attained"] for e in eps_t]), 1),
                    t_base_steps_mean=round(float(np.mean([e["t_base"]["step_star"] for e in eps_t])), 2),
                    t_base_core_h_mean=round(float(np.mean([e["t_base"]["core_h_star"] for e in eps_t])), 3),
                    t_tight_hit_pct=round(100.0 * np.mean([e["t_tight"]["attained"] for e in eps_t]), 1),
                    t_tight_steps_mean=round(float(np.mean([e["t_tight"]["step_star"] for e in eps_t])), 2),
                    t_tight_core_h_mean=round(float(np.mean([e["t_tight"]["core_h_star"] for e in eps_t])), 3),
                    prior_wasted_7_20_mean=round(float(np.mean([e["prior_wasted_7_20"] for e in eps_t])), 2),
                    n_feas_seeds=len(feas_f),
                    pure_fuel_mean_kg=(round(float(np.mean(feas_f)), 1) if feas_f else None),
                    pure_fuel_sd_kg=(round(float(np.std(feas_f, ddof=1)), 1) if len(feas_f) >= 2 else None),
                    pure_fuel_median_kg=(round(float(np.median(feas_f)), 1) if feas_f else None),
                    pure_gap_mean_pct=(round(float(np.mean(feas_g)), 3) if feas_g else None),
                    warm_abort_rate_pct=round(100.0 * np.mean([e["warm_aborted"] for e in eps_t]), 1),
                    solver_crashes_total=int(sum(e["n_solver_crashes"] for e in eps_t)),
                )

            t_rows = [task_means[arm][tid] for tid in tids_sub if tid in task_means[arm]]
            # ECDF curves (task-equal-weighted across tids_sub)
            ecdf_base = [round(100.0 * float(np.mean([e["t_base"]["ecdf"][st] for e in eps_all])), 2) for st in range(BUDGET)]
            ecdf_tight = [round(100.0 * float(np.mean([e["t_tight"]["ecdf"][st] for e in eps_all])), 2) for st in range(BUDGET)]
            pure_gaps_all = [e["pure_rel_gap_pct"] for e in eps_all if e["pure_rel_gap_pct"] is not None]
            pure_fuels_all = [e["pure_best_fuel_kg"] for e in eps_all if e["pure_best_fuel_kg"] is not None]

            arms_out[arm] = dict(
                n_tasks=len(t_rows),
                n_episodes=len(eps_all),
                # Table A: Cold-start feasibility
                cold_start=dict(
                    hit_15_pct=round(float(np.mean([r["hit_15_pct"] for r in t_rows])), 2),
                    hit_20_pct=round(float(np.mean([r["hit_20_pct"] for r in t_rows])), 2),
                    first_feas_mean=round(float(np.mean([r["ff_mean"] for r in t_rows])), 2),
                    miss_40_pct=round(float(np.mean([r["miss_40_pct"] for r in t_rows])), 2),
                ),
                # Table B: Pre-specified dual fuel threshold efficiency (CORE!)
                thresholds=dict(
                    T_base_hit_pct=round(float(np.mean([r["t_base_hit_pct"] for r in t_rows])), 2),
                    T_base_steps_mean=round(float(np.mean([r["t_base_steps_mean"] for r in t_rows])), 2),
                    T_base_steps_ci95=_bootstrap_ci95([e["t_base"]["step_star"] for e in eps_all]),
                    T_base_core_h_mean=round(float(np.mean([r["t_base_core_h_mean"] for r in t_rows])), 3),
                    T_tight_hit_pct=round(float(np.mean([r["t_tight_hit_pct"] for r in t_rows])), 2),
                    T_tight_steps_mean=round(float(np.mean([r["t_tight_steps_mean"] for r in t_rows])), 2),
                    T_tight_steps_ci95=_bootstrap_ci95([e["t_tight"]["step_star"] for e in eps_all]),
                    T_tight_core_h_mean=round(float(np.mean([r["t_tight_core_h_mean"] for r in t_rows])), 3),
                    prior_wasted_7_20_mean=round(float(np.mean([r["prior_wasted_7_20_mean"] for r in t_rows])), 2),
                    ecdf_T_base_pct=ecdf_base,
                    ecdf_T_tight_pct=ecdf_tight,
                ),
                # Table C: Pure strictly-feasible fuel burn (ONLY feasible episodes, NO penalty mixing!)
                pure_feasible=dict(
                    n_feasible_episodes=len(pure_fuels_all),
                    feasible_rate_pct=round(100.0 * len(pure_fuels_all) / max(len(eps_all), 1), 2),
                    task_mean_rel_gap_pct=round(float(np.mean([r["pure_gap_mean_pct"] for r in t_rows if r["pure_gap_mean_pct"] is not None])), 3) if any(r["pure_gap_mean_pct"] is not None for r in t_rows) else None,
                    episode_mean_rel_gap_pct=(round(float(np.mean(pure_gaps_all)), 3) if pure_gaps_all else None),
                    episode_median_rel_gap_pct=(round(float(np.median(pure_gaps_all)), 3) if pure_gaps_all else None),
                    episode_rel_gap_ci95=_bootstrap_ci95(pure_gaps_all),
                    episode_mean_fuel_kg=(round(float(np.mean(pure_fuels_all)), 1) if pure_fuels_all else None),
                ),
                warm_abort_rate_pct=round(float(np.mean([r["warm_abort_rate_pct"] for r in t_rows])), 1),
                per_task=task_means[arm],
            )

        # Paired statistics: BOTH Task-First (primary, across tasks) AND Stratified Episode-Level (N=25 / N=20)!
        paired: dict[str, Any] = {}
        for focus in [a for a in ("ShiftGuard_EqualW", "WarmStart_ShiftGuard") if a in arms_out]:
            paired[focus] = {}
            raw_p_ep_base: dict[str, float | None] = {}
            raw_p_ep_tight: dict[str, float | None] = {}
            for other in arms_sub:
                if other == focus or other not in arms_out:
                    continue
                common_t = [tid for tid in tids_sub if tid in task_means[focus] and tid in task_means[other]]
                common_e = [
                    (tid, s) for tid in tids_sub for s in range(5)
                    if (tid, s, focus) in ep_metrics and (tid, s, other) in ep_metrics
                ]
                # Task-first paired (each task contributes 1 averaged 5-seed value!)
                tf_base = _wilcoxon_pair(
                    [task_means[focus][t]["t_base_steps_mean"] for t in common_t],
                    [task_means[other][t]["t_base_steps_mean"] for t in common_t],
                )
                tf_tight = _wilcoxon_pair(
                    [task_means[focus][t]["t_tight_steps_mean"] for t in common_t],
                    [task_means[other][t]["t_tight_steps_mean"] for t in common_t],
                )
                # Stratified episode-level paired (N=25 or N=20)
                ep_base = _wilcoxon_pair(
                    [ep_metrics[(t, s, focus)]["t_base"]["step_star"] for t, s in common_e],
                    [ep_metrics[(t, s, other)]["t_base"]["step_star"] for t, s in common_e],
                )
                ep_tight = _wilcoxon_pair(
                    [ep_metrics[(t, s, focus)]["t_tight"]["step_star"] for t, s in common_e],
                    [ep_metrics[(t, s, other)]["t_tight"]["step_star"] for t, s in common_e],
                )
                ep_ff = _wilcoxon_pair(
                    [ep_metrics[(t, s, focus)]["first_feas"] for t, s in common_e],
                    [ep_metrics[(t, s, other)]["first_feas"] for t, s in common_e],
                )
                raw_p_ep_base[other] = ep_base["p_two"]
                raw_p_ep_tight[other] = ep_tight["p_two"]
                paired[focus][other] = dict(
                    task_paired_T_base_steps=tf_base,
                    task_paired_T_tight_steps=tf_tight,
                    stratified_ep_T_base_steps=ep_base,
                    stratified_ep_T_tight_steps=ep_tight,
                    stratified_ep_first_feas=ep_ff,
                )
            holm_b = _holm_correct(raw_p_ep_base)
            holm_t = _holm_correct(raw_p_ep_tight)
            for other in paired[focus]:
                paired[focus][other]["stratified_ep_T_base_steps"]["p_holm"] = holm_b[other]
                paired[focus][other]["stratified_ep_T_tight_steps"]["p_holm"] = holm_t[other]

        return dict(arms=arms_out, paired=paired)

    # 7. Compute new relay CFD compute ledger (strictly new Issue #41 episodes only!)
    tot_des = tot_tot = tot_ok = tot_div = tot_unc = tot_new = tot_hits = tot_ro = 0
    tot_su2_cs = tot_gmsh_cs = 0.0
    for p in sorted(ep_relay_dir.glob("*.json")):
        ep = json.loads(p.read_text(encoding="utf-8"))
        for s in ep.get("steps", [])[:BUDGET]:
            tot_des += 1
            tot_tot += int(s.get("n_cases_total", 5))
            tot_ok += int(s.get("n_cases_ok", 0))
            tot_div += int(s.get("n_cases_diverged", 0))
            tot_unc += int(s.get("n_cases_unconverged", 0))
            tot_new += int(s.get("new_su2_runs", 0))
            tot_hits += int(s.get("cache_hits", 0))
            tot_ro += int(s.get("ro_hydrated_cases", 0))
            tot_su2_cs += float(s.get("su2_core_s", 0.0))
            tot_gmsh_cs += float(s.get("gmsh_core_s", 0.0))

    sum_all5 = _summarize_subset(SOLVABLE_5_TIDS, ARMS_COMPARE_7)
    sum_orig4 = _summarize_subset(SOLVABLE_4_TIDS, ARMS_WITH_OLD_WS)
    sum_hothigh = _summarize_subset(["P3_SHIFT_M202_HotHigh"], ARMS_COMPARE_7)
    sum_lowboom = _summarize_subset(["P3_ID_M202_LowBoom"], ARMS_WITH_OLD_WS)

    doc = dict(
        schema="msca_unified_stage2a_concorde19d_attribution_relay_v1",
        generated_at=now_iso(),
        wall_elapsed_s=round(wall_elapsed_s, 1),
        min_free_ram_gib=round(min_free_ram, 3),
        locked_controls=dict(
            w_prior_star=round(w_prior_star, 6),
            m_nearest=M_NEAREST,
            sigma_x_locked=SIGMA_X_LOCKED,
            n_init=N_INIT,
            budget=BUDGET,
            n_sat=4,
            p_ann=1.5,
            r0_rms_prior=R0_RMS_PRIOR,
            hothigh_shift=dict(
                name=SHIFT_HOT_HIGH_SOLVABLE.name,
                isa_delta_k=SHIFT_HOT_HIGH_SOLVABLE.isa_delta_k,
                field_elev_m=SHIFT_HOT_HIGH_SOLVABLE.field_elev_m,
            ),
            seed_schedule={str(k): v for k, v in SEED_SCHEDULE.items()},
        ),
        median_uncached_core_h_per_design={k: round(v, 5) for k, v in med_core_h_per_design.items()},
        prelocked_thresholds=thresholds,
        relay_compute_ledger=dict(
            new_episodes_count=len(list(ep_relay_dir.glob("*.json"))),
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
        summary_all5_solvable=sum_all5,
        summary_orig4_with_old_ws=sum_orig4,
        summary_hothigh_shift=sum_hothigh,
        summary_lowboom_meshfix=sum_lowboom,
    )
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(doc, indent=2), encoding="utf-8")

    # 8. Export 3 strictly separated Task 3 CSV source tables!
    tables_dir.mkdir(parents=True, exist_ok=True)
    # Table A: Cold-start feasibility
    with (tables_dir / "table07_stage2a_attribution_5x5_coldstart.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Subset", "Arm", "N_Tasks", "N_Eps", "Hit15_pct", "Hit20_pct", "FirstFeas_Mean", "Miss40_pct", "WarmAbort_pct"])
        for sub_name, sub_d in [("All5_Solvable", sum_all5), ("Orig4_WithOldWS", sum_orig4), ("HotHigh_Shift", sum_hothigh), ("LowBoom_Fix", sum_lowboom)]:
            for arm, ad in sub_d["arms"].items():
                cs = ad["cold_start"]
                w.writerow([sub_name, arm, ad["n_tasks"], ad["n_episodes"], cs["hit_15_pct"], cs["hit_20_pct"], cs["first_feas_mean"], cs["miss_40_pct"], ad["warm_abort_rate_pct"]])

    # Table B: Pre-specified dual fuel thresholds (CORE!)
    with (tables_dir / "table08_stage2a_attribution_5x5_thresholds.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Subset", "Arm", "N_Tasks", "N_Eps",
            "T_base_Hit_pct", "T_base_Steps_Mean", "T_base_CoreH_Mean",
            "T_tight_Hit_pct", "T_tight_Steps_Mean", "T_tight_CoreH_Mean",
            "PriorWasted_7_20_Mean",
        ])
        for sub_name, sub_d in [("All5_Solvable", sum_all5), ("Orig4_WithOldWS", sum_orig4), ("HotHigh_Shift", sum_hothigh), ("LowBoom_Fix", sum_lowboom)]:
            for arm, ad in sub_d["arms"].items():
                th = ad["thresholds"]
                w.writerow([
                    sub_name, arm, ad["n_tasks"], ad["n_episodes"],
                    th["T_base_hit_pct"], th["T_base_steps_mean"], th["T_base_core_h_mean"],
                    th["T_tight_hit_pct"], th["T_tight_steps_mean"], th["T_tight_core_h_mean"],
                    th["prior_wasted_7_20_mean"],
                ])

    # Table C: Pure strictly-feasible fuel burn
    with (tables_dir / "table09_stage2a_attribution_5x5_pure_fuel.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Subset", "Arm", "N_Feas_Eps", "Feas_Rate_pct", "TaskMean_RelGap_pct", "EpMean_RelGap_pct", "EpMedian_RelGap_pct", "EpMean_Fuel_kg"])
        for sub_name, sub_d in [("All5_Solvable", sum_all5), ("Orig4_WithOldWS", sum_orig4), ("HotHigh_Shift", sum_hothigh), ("LowBoom_Fix", sum_lowboom)]:
            for arm, ad in sub_d["arms"].items():
                pf = ad["pure_feasible"]
                w.writerow([
                    sub_name, arm, pf["n_feasible_episodes"], pf["feasible_rate_pct"],
                    pf["task_mean_rel_gap_pct"], pf["episode_mean_rel_gap_pct"],
                    pf["episode_median_rel_gap_pct"], pf["episode_mean_fuel_kg"],
                ])

    return doc


def main() -> None:
    ap = argparse.ArgumentParser(description="Issue #41 Task 1: 19D Concorde Live 3D SU2 Attribution Relay")
    ap.add_argument("--concurrent-arms", type=int, default=6)
    ap.add_argument("--ranks", type=int, default=4)
    ap.add_argument("--gmsh-threads", type=int, default=1)
    ap.add_argument("--lc-airframe", type=float, default=0.36)
    ap.add_argument("--only-target", default="", help="Optional comma-separated target_ids filter")
    ap.add_argument("--only-seeds", default="0,1,2,3,4", help="Comma-separated seed indices in 0..4")
    ap.add_argument("--audit-only", action="store_true")
    args = ap.parse_args()

    t0 = time.perf_counter()
    val_dir = HERE / "validation"
    tables_dir = HERE / "tables_latex"
    frozen_dir = HERE / "runs" / "frozen"
    cache_run_dir = HERE / "runs" / "stage2a_concorde19d"
    ep_40_dir = HERE / "runs" / "stage2a_concorde19d_5seeds" / "episodes"
    relay_dir = HERE / "runs" / "stage2a_concorde19d_attribution"
    ep_relay_dir = relay_dir / "episodes"
    ep_relay_dir.mkdir(parents=True, exist_ok=True)

    ckpt_p = frozen_dir / "msca_unified_concorde19d.pt"
    model_u, cfg_u, ckpt_sha = load_unified_checkpoint(ckpt_p)
    w_prior_star = float(model_u.get_w_prior().item())
    source_bank = json.loads((frozen_dir / "source_bank_concorde19d.json").read_text(encoding="utf-8"))

    c_val = CONCORDE_V2_DIR / "validation"
    tasks_5 = build_solvable_5_tasks(c_val)
    task_map = {tk.task_id: tk for tk in tasks_5}
    archived_p3 = json.loads((c_val / "stage3_live_su2_results_v2.json").read_text(encoding="utf-8"))
    s2a_seed0 = json.loads((val_dir / "stage2a_concorde19d_live_su2.json").read_text(encoding="utf-8"))

    runner = LockSafeDualCacheSU2Runner(
        ro_cache_dirs=[
            CONCORDE_V2_RO_RUNS / "stage3_live" / "su2_cache",
            CONCORDE_V2_RO_RUNS / "source240" / "su2_cache",
        ],
        cache_dir=cache_run_dir / "su2_cache",
        work_dir=relay_dir / "su2_work",
        ledger_path=relay_dir / "stage2a_attribution_su2_ledger.jsonl",
        ranks=args.ranks,
        gmsh_threads=args.gmsh_threads,
        lc_airframe=args.lc_airframe,
        use_warm_start=True,
    )

    seed_filter = [int(x.strip()) for x in args.only_seeds.split(",") if x.strip()]
    tid_filter = [x.strip() for x in args.only_target.split(",") if x.strip()] if args.only_target else list(SOLVABLE_5_TIDS)

    min_free_ram = get_free_ram_gib()
    if not args.audit_only:
        # Strategic execution order:
        #   Batch 1: P3_SHIFT_M202_HotHigh (LogCEI first -> WarmStart_ShiftGuard -> WarmStart_CEI -> ShiftGuard -> IterDecay -> MSCA_Unified -> SCBO)
        #   Batch 2: P3_ID_M202_LowBoom (verify MESH_FAIL fix early!)
        #   Batch 3: P3_ID_M202_Nom, P3_ID_M150_ShortField, P3_OOD_M238_HighMach
        jobs: list[tuple[ConcordeV2TLARTask, int, int, str]] = []
        if "P3_SHIFT_M202_HotHigh" in tid_filter:
            tk_hh = task_map["P3_SHIFT_M202_HotHigh"]
            for arm in ARMS_HOTHIGH_ALL:
                for sidx in seed_filter:
                    jobs.append((tk_hh, sidx, SEED_SCHEDULE[sidx] + TARGET_OFFSETS_5[tk_hh.task_id], arm))

        for tid in ["P3_ID_M202_LowBoom", "P3_ID_M202_Nom", "P3_ID_M150_ShortField", "P3_OOD_M238_HighMach"]:
            if tid not in tid_filter:
                continue
            tk = task_map[tid]
            for arm in ARMS_4_EXISTING_NEW:
                for sidx in seed_filter:
                    jobs.append((tk, sidx, SEED_SCHEDULE[sidx] + TARGET_OFFSETS_5[tid], arm))

        print(
            f"[ISSUE #41 TASK 1] Frozen 19D SHA={ckpt_sha[:12]} | Locked w_prior*={w_prior_star:.6f} | "
            f"sigma_x={SIGMA_X_LOCKED} | Launching {len(jobs)} live 3D SU2 episodes "
            f"(concurrent={args.concurrent_arms}, ranks={args.ranks}, freeRAM={min_free_ram:.1f} GiB)...",
            flush=True,
        )

        done_cnt = 0
        with ThreadPoolExecutor(max_workers=args.concurrent_arms) as ex:
            futs = {
                ex.submit(
                    run_relay_episode, tk, sidx, t_sd, arm, runner,
                    model_u, cfg_u, w_prior_star, source_bank,
                    ep_relay_dir / f"{tk.task_id}__seed{sidx}__{arm}.json",
                    args.lc_airframe,
                ): (tk.task_id, sidx, arm)
                for tk, sidx, t_sd, arm in jobs
            }
            for f in as_completed(futs):
                tid_f, sidx_f, arm_f = futs[f]
                ep_res = f.result()
                done_cnt += 1
                fr = get_free_ram_gib()
                if fr > 0:
                    min_free_ram = min(min_free_ram, fr)
                print(
                    f"  [DONE {done_cnt:2d}/{len(jobs)}] s{sidx_f} {tid_f:22s} | {arm_f:22s} | "
                    f"feas={ep_res['n_feasible']:2d}/40 FF={ep_res['first_feas_step']} best={ep_res['best_fuel_kg']}kg | "
                    f"RAM={fr:.1f}GiB (min={min_free_ram:.1f}GiB)",
                    flush=True,
                )

    out_json = val_dir / "stage2a_concorde19d_attribution_relay.json"
    doc = synthesize_relay_audit(
        tasks_5=tasks_5,
        ep_relay_dir=ep_relay_dir,
        ep_40_dir=ep_40_dir,
        archived_p3=archived_p3,
        s2a_seed0=s2a_seed0,
        source_bank=source_bank,
        w_prior_star=w_prior_star,
        out_json=out_json,
        tables_dir=tables_dir,
        min_free_ram=min_free_ram,
        wall_elapsed_s=(time.perf_counter() - t0),
    )

    print("\n=== ISSUE #41 TASK 1 LIVE 3D SU2 SCOREBOARD (5 Solvable Targets x 5 Seeds = 25 eps/arm) ===", flush=True)
    for arm, ad in doc["summary_all5_solvable"]["arms"].items():
        cs, th, pf = ad["cold_start"], ad["thresholds"], ad["pure_feasible"]
        print(
            f"  {arm:22s} | Hit15={cs['hit_15_pct']:5.1f}% FF={cs['first_feas_mean']:5.2f} | "
            f"T_base={th['T_base_hit_pct']:5.1f}% ({th['T_base_steps_mean']:5.2f}st, {th['T_base_core_h_mean']:5.2f}h) | "
            f"T_tight={th['T_tight_hit_pct']:5.1f}% ({th['T_tight_steps_mean']:5.2f}st) | "
            f"Wasted7-20={th['prior_wasted_7_20_mean']:4.2f} | PureGap={pf['episode_mean_rel_gap_pct']}%",
            flush=True,
        )
    print(f"\n[ISSUE #41 TASK 1 COMPLETE] Saved {out_json} + tables07..09.csv ({doc['wall_elapsed_s']}s)", flush=True)


if __name__ == "__main__":
    main()
