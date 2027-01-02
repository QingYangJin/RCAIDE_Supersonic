# -*- coding: utf-8 -*-
"""Issue #41 Task 2: 17D Subsonic Transport Real v0.3 RCAIDE Clean Attribution & Single-Factor Ablation Cleanup.

Strictly mounts all 11,653+ read-only real RCAIDE caches (`msca_1` + `msca_2`) plus `msca_unified/runs/stage2b_subsonic17d/cache/`
(zero duplicate evaluations!), and 100% reuses all completed 5-seed trajectories (`LogCEI`, `SCBO`, `WarmStart_CEI`,
`MSCA_Unified`, `WarmStart_MSCA`, plus `MSCA_Uni_NoAnneal` & `MSCA_PolicyAnneal` on `I4_04, O4_01 x 401-403`).

Runs 7 clean controlled arms across ALL 7 blind real-RCAIDE tasks x 5 seeds (35 real-MDA episodes / arm):
  Group 1 — Same-Prior Parameter-Free & Fixed-Decay (locked w_prior* = 1.106456, sigma_x = 0.20, m_nearest = 8):
    1. `ShiftGuard_EqualW`      (0 neural params, gamma_k == 1, saturation anneal + online shift-guard eta_prior)
    2. `WarmStart_ShiftGuard`   (crash-filtered safe warm-start + ShiftGuard_EqualW)
    3. `IterDecay_Prior_LogCEI` (identical w_prior* with fixed step decay (1 - (t - n_0)/(B - 1 - n_0))^1.5)
  Group 2 — Same-Prior Learned-Weight Controlled Attribution & Clean Ablations (ZERO legacy MSCA_v2_* mixing!):
    4. `Supervised_FiLM_Frozen` (pooled supervised ListNet on Train_64 with same prior & locked w_prior*, deployed K=0)
    5. `MSCA_Unified_Frozen`    (EXACT same frozen 59250947... checkpoint, deployed K=0)
    6. `MSCA_Uni_NoFiLM`        (same Unified framework + prior + anneal + locked w_prior*, only use_film=False)
    7. `MSCA_Uni_EqualGroup`    (same Unified framework + full state s_glob[4:] + prior + anneal, tied output gamma_k=gamma_bar)

Outputs:
  - `msca_unified/validation/stage2b_subsonic17d_clean_attribution.json`
  - `msca_unified/tables_latex/table10_stage2b_clean_attribution_coldstart.csv`
  - `msca_unified/tables_latex/table11_stage2b_clean_attribution_thresholds.csv`
  - `msca_unified/tables_latex/table12_stage2b_clean_attribution_pure_fuel.csv`
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"
os.environ["MPLBACKEND"] = "Agg"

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
MSCA2_RO = Path(r"D:\RCAIDE\.worktrees\msca2-workstation\research\fsaf_aircraft_metaopt\msca_2")
MSCA2_RO_EPISODES = MSCA2_RO / "runs" / "stage3" / "episodes"
for _p in (str(MSCA2_RO), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import stage2b_subsonic17d_real_rcaide as s2b
from stage2b_subsonic17d_real_rcaide import (
    ABL_TASKS,
    BUDGET,
    EP_DIR as EP_DIR_2B_OLD,
    N_INIT,
    PersistentRCAIDEPool,
    RUN_DIR,
    SEEDS_5,
    SEEDS_ABL,
    TASKS_7,
    TASK_SEED_OFFSET,
    _parse_doc,
    _read_tasks_table,
    build_real_source_bank,
    evaluate_rcaide_tri_cached,
    meminfo,
)
from msca_core import gpa, load_unified_checkpoint, retrieve_nearest_source_optima
from policies_unified import (
    IterDecayPriorPolicy,
    MSCAUnifiedPolicy,
    ShiftGuardEqualWPolicy,
    WarmStartShiftGuardPolicy,
)
from stage2a_concorde19d_5seeds_live_su2 import _bootstrap_ci95, _holm_correct

SOLVABLE_6 = ["I4_01", "I4_02", "I4_03", "I4_04", "O4_01", "O4_04"]
M_NEAREST = 8
SIGMA_X_17D = 0.20
R0_RMS_PRIOR = 0.28

NEW_ARMS_7 = [
    "ShiftGuard_EqualW",
    "WarmStart_ShiftGuard",
    "IterDecay_Prior_LogCEI",
    "MSCA_Unified_Frozen",
    "Supervised_FiLM_Frozen",
    "MSCA_Uni_NoFiLM",
    "MSCA_Uni_EqualGroup",
]

CLEAN_ALL_ARMS_12 = [
    "LogCEI",
    "SCBO",
    "IterDecay_Prior_LogCEI",
    "ShiftGuard_EqualW",
    "Supervised_FiLM_Frozen",
    "MSCA_Unified_Frozen",
    "MSCA_Uni_NoFiLM",
    "MSCA_Uni_EqualGroup",
    "MSCA_Unified",
    "WarmStart_CEI",
    "WarmStart_MSCA",
    "WarmStart_ShiftGuard",
]

CLEAN_ABLATION_ARMS_2T = [
    "LogCEI",
    "IterDecay_Prior_LogCEI",
    "ShiftGuard_EqualW",
    "Supervised_FiLM_Frozen",
    "MSCA_Unified_Frozen",
    "MSCA_Uni_NoFiLM",
    "MSCA_Uni_EqualGroup",
    "MSCA_Uni_NoAnneal",
    "MSCA_PolicyAnneal",
    "MSCA_Unified",
    "WarmStart_CEI",
    "WarmStart_MSCA",
    "WarmStart_ShiftGuard",
]

EP_CLEAN_DIR = RUN_DIR / "episodes_clean"


def _make_17d_policy(
    arm: str,
    ep_seed: int,
    w_prior_star: float,
    loaded_models: dict[str, Any],
    source_bank: list[dict[str, Any]],
):
    if arm == "ShiftGuard_EqualW":
        return ShiftGuardEqualWPolicy(
            source_bank=source_bank, w_prior=w_prior_star, n_sat=4, p_ann=1.5,
            sigma_x=SIGMA_X_17D, m_nearest=M_NEAREST, fit_hypers=True, log_weights=True, r0_rms=R0_RMS_PRIOR,
        )
    if arm == "WarmStart_ShiftGuard":
        return WarmStartShiftGuardPolicy(
            source_bank=source_bank, w_prior=w_prior_star, top_k=3, n_init=N_INIT, use_shift_abort=True,
            n_sat=4, p_ann=1.5, sigma_x=SIGMA_X_17D, m_nearest=M_NEAREST, fit_hypers=True, log_weights=True, r0_rms=R0_RMS_PRIOR,
        )
    if arm == "IterDecay_Prior_LogCEI":
        return IterDecayPriorPolicy(
            source_bank=source_bank, w_prior=w_prior_star, n_init=N_INIT, p_decay=1.5,
            sigma_x=SIGMA_X_17D, m_nearest=M_NEAREST, fit_hypers=True, log_weights=True, r0_rms=R0_RMS_PRIOR,
        )
    if arm == "MSCA_Unified_Frozen":
        mi = loaded_models["full"]
        return MSCAUnifiedPolicy(
            copy.deepcopy(mi["model"]), source_bank=source_bank, k_steps=0, use_rollback=False,
            min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=SIGMA_X_17D,
            m_nearest=M_NEAREST, seed=ep_seed, log_weights=True,
        )
    if arm == "Supervised_FiLM_Frozen":
        mi = loaded_models["supervised"]
        return MSCAUnifiedPolicy(
            copy.deepcopy(mi["model"]), source_bank=source_bank, k_steps=0, use_rollback=False,
            min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=SIGMA_X_17D,
            m_nearest=M_NEAREST, seed=ep_seed, log_weights=True,
        )
    if arm == "MSCA_Uni_NoFiLM":
        mi = loaded_models["nofilm"]
        return MSCAUnifiedPolicy(
            copy.deepcopy(mi["model"]), source_bank=source_bank, k_steps=4, use_rollback=True,
            min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=SIGMA_X_17D,
            m_nearest=M_NEAREST, seed=ep_seed, log_weights=True,
        )
    if arm == "MSCA_Uni_EqualGroup":
        mi = loaded_models["equalgroup"]
        return MSCAUnifiedPolicy(
            copy.deepcopy(mi["model"]), source_bank=source_bank, k_steps=4, use_rollback=True,
            min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=SIGMA_X_17D,
            m_nearest=M_NEAREST, seed=ep_seed, log_weights=True,
        )
    raise ValueError(f"Unknown 17D clean attribution arm: {arm}")


def run_17d_clean_episode(
    task_id: str,
    seed: int,
    arm: str,
    tasks_table: dict[str, Any],
    w_prior_star: float,
    loaded_models: dict[str, Any],
    source_bank: list[dict[str, Any]],
) -> dict[str, Any]:
    torch.set_num_threads(1)
    EP_CLEAN_DIR.mkdir(parents=True, exist_ok=True)
    ep_path = EP_CLEAN_DIR / f"{task_id}_s{seed}_{arm}.json"
    if ep_path.exists():
        ep = json.loads(ep_path.read_text(encoding="utf-8"))
        if ep.get("completed") and len(ep.get("steps", [])) >= BUDGET:
            return ep
        steps_log = list(ep.get("steps", []))
        weight_trace = list(ep.get("weight_trace", []))
    else:
        steps_log, weight_trace = [], []

    t_idx = TASK_SEED_OFFSET[task_id]
    ep_seed = seed + 1000 * t_idx
    tau_feat = gpa.augment_aircraft_task(tasks_table[task_id]["tau_vec"])
    ret_diag = retrieve_nearest_source_optima(tau_feat, source_bank, m_nearest=M_NEAREST)
    init_U = gpa.make_initial_lhs(N_INIT, 17, ep_seed)
    menu_gen = gpa.CandidateMenu(dim=17, n_global=128, n_local=128, seed=ep_seed)
    pol = _make_17d_policy(arm, ep_seed, w_prior_star, loaded_models, source_bank)

    U_l = [np.asarray(s["u"], dtype=np.float64) for s in steps_log]
    Y_l = [float(s["fuel_kg"]) if (s["feasible"] and s["fuel_kg"] is not None) else math.nan for s in steps_log]
    G_l = [np.array([math.nan if x is None else float(x) for x in s["g4"]], dtype=np.float64) for s in steps_log]
    V_l = [math.nan if s["violation"] is None else float(s["violation"]) for s in steps_log]
    valid_l = [bool((not s.get("numerical_failure")) and s.get("outcome") == "SOLVED") for s in steps_log]

    if len(steps_log) > N_INIT:
        for st_p in range(N_INIT, len(steps_log)):
            _ = menu_gen.generate(np.asarray(U_l[:st_p]), np.asarray(Y_l[:st_p]), np.asarray(V_l[:st_p]), step=st_p, budget=BUDGET)

    def _save(done: bool = False):
        doc = dict(
            schema="msca_unified_stage2b_clean_episode_v1",
            updated_at=gpa.now_iso(),
            task_id=task_id,
            split=tasks_table[task_id]["split"],
            extrapolation=tasks_table[task_id]["extrapolation"],
            seed=seed,
            arm=arm,
            budget=BUDGET,
            n_init=N_INIT,
            w_prior_star=round(w_prior_star, 6),
            completed=done,
            n_steps=len(steps_log),
            steps=steps_log,
            weight_trace=weight_trace + (pol.weight_trace if hasattr(pol, "weight_trace") else []),
        )
        tmp = ep_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        tmp.replace(ep_path)
        return doc

    for st in range(len(steps_log), BUDGET):
        if st < N_INIT:
            u_next = init_U[st].copy()
            info: dict[str, Any] = dict(
                phase="shared_lhs_init", gammas=[1.0] * 4, lambda_ann=None,
                eta_prior=None, w_prior_eff=0.0, flipped=False,
            )
        else:
            U_a = np.asarray(U_l, dtype=np.float64)
            Y_a = np.asarray(Y_l, dtype=np.float64)
            G_a = np.asarray(G_l, dtype=np.float64)
            V_a = np.asarray(V_l, dtype=np.float64)
            vm_a = np.asarray(valid_l, dtype=bool)
            menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
            if arm in ("ShiftGuard_EqualW", "WarmStart_ShiftGuard", "IterDecay_Prior_LogCEI"):
                u_next, info = pol.select(
                    U_a, Y_a, G_a, V_a, menu, tau_feat, step=st, budget=BUDGET, valid_obs_mask=vm_a,
                )
            else:
                u_next, info = pol.select(U_a, Y_a, G_a, V_a, menu, tau_feat, step=st, budget=BUDGET)

        res = evaluate_rcaide_tri_cached(task_id, u_next, caller=f"CLN_{task_id}_s{seed}_{arm}_st{st+1}")
        y, g4, v, feas = _parse_doc(res)
        is_ok = bool((not res.get("numerical_failure")) and res.get("outcome") == "SOLVED")
        U_l.append(u_next.copy()); Y_l.append(y); G_l.append(g4); V_l.append(v); valid_l.append(is_ok)

        r_pri = None
        if ret_diag.get("valid"):
            r_pri = round(float(np.sqrt(np.min(cdist(u_next.reshape(1, -1), ret_diag["U_src"], metric="sqeuclidean")) / 17.0)), 5)
        in_pri = bool(r_pri is not None and r_pri <= R0_RMS_PRIOR)

        gammas = info.get("gammas")
        if gammas is None and isinstance(info.get("weights_active"), list) and len(info["weights_active"]) >= 7:
            gammas = info["weights_active"][3:7]
        if gammas is None:
            gammas = [1.0] * 4

        steps_log.append(dict(
            step=st + 1,
            u=[float(x) for x in u_next],
            cache_key=res["cache_key"],
            cache_hit=bool(res["cache_hit"]),
            cache_source=res["cache_source"],
            outcome=res["outcome"],
            is_valid_eval=is_ok,
            numerical_failure=bool(res.get("numerical_failure", False)),
            feasible=feas,
            fuel_kg=(float(y) if math.isfinite(y) else None),
            g4=[None if not math.isfinite(x) else float(x) for x in g4],
            violation=(float(v) if math.isfinite(v) else None),
            n_mission_calls=int(res.get("n_mission_calls", 0)),
            vlm_calls=int(res.get("vlm_calls", 0)),
            wall_s=float(res.get("wall_s", 0.0)),
            diag=dict(
                phase=info.get("phase"),
                gammas=[round(float(x), 4) for x in gammas],
                lam_ann=info.get("lambda_ann"),
                eta_prior=info.get("eta_prior"),
                w_pri_eff=info.get("w_prior_eff"),
                flipped=bool(info.get("flipped", False)),
                r_prior_rms=r_pri,
                in_prior_support=in_pri,
                warm_abort_info=info.get("warm_abort_info"),
            ),
            pol_info=info,
        ))
        _save(done=(len(steps_log) >= BUDGET))

    ep_done = _save(done=True)
    feas_f = [s["fuel_kg"] for s in steps_log if s["feasible"] and s["fuel_kg"] is not None]
    bf = round(min(feas_f), 1) if feas_f else None
    hits = sum(1 for s in steps_log if s["cache_hit"])
    print(
        f"  [2B-CLN DONE] {task_id} s{seed} {arm:22s} | feas={len(feas_f):2d}/48 | best={bf}kg | "
        f"hits={hits}/48 | RAM={meminfo()['avail_gb']:.1f}GiB",
        flush=True,
    )
    return ep_done


def _censored_median(vals: list[float | None]) -> float | None:
    arr = sorted([float(v) if (v is not None and math.isfinite(float(v))) else math.inf for v in vals])
    n = len(arr)
    if n == 0:
        return None
    mid = arr[n // 2] if (n % 2 == 1) else 0.5 * (arr[n // 2 - 1] + arr[n // 2])
    if math.isfinite(mid):
        return round(float(mid), 2)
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
        n=int(len(diffs)), win=w, tie=t, loss=l,
        mean_diff=round(float(np.mean(diffs)), 4) if len(diffs) else None,
        median_diff=round(float(np.median(diffs)), 4) if len(diffs) else None,
        ci95=_bootstrap_ci95(list(diffs)),
        p_two=p_two, p_less=p_less,
    )


def synthesize_2b_clean(
    tasks_table: dict[str, Any],
    source_bank: list[dict[str, Any]],
    w_prior_star: float,
    ckpt_meta: dict[str, Any],
    out_json: Path,
    tables_dir: Path,
    min_free_ram: float,
    wall_elapsed_s: float,
) -> dict[str, Any]:
    # 1. Load ALL clean episodes (ZERO legacy MSCA_v2_* included in clean ablation tables!)
    #    - Archived #35 clean baselines ONLY: LogCEI, SCBO, WarmStart_CEI
    #    - Stage 2B #39 unified episodes: MSCA_Unified, WarmStart_MSCA, MSCA_Uni_NoAnneal, MSCA_PolicyAnneal
    #    - Issue #41 Task 2 new clean arms: NEW_ARMS_7
    ep_map: dict[tuple[str, int, str], dict[str, Any]] = {}
    for p in sorted(MSCA2_RO_EPISODES.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("completed") and d.get("task_id") in TASKS_7 and d.get("seed") in SEEDS_5:
            if d["arm"] in ("LogCEI", "SCBO", "WarmStart_CEI"):
                ep_map[(d["task_id"], int(d["seed"]), d["arm"])] = d

    for p in sorted(EP_DIR_2B_OLD.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("completed") and d.get("task_id") in TASKS_7 and d.get("seed") in SEEDS_5:
            if d["arm"] in ("MSCA_Unified", "WarmStart_MSCA", "MSCA_Uni_NoAnneal", "MSCA_PolicyAnneal"):
                ep_map[(d["task_id"], int(d["seed"]), d["arm"])] = d

    if EP_CLEAN_DIR.is_dir():
        for p in sorted(EP_CLEAN_DIR.glob("*.json")):
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("completed") and d.get("task_id") in TASKS_7 and d.get("seed") in SEEDS_5:
                ep_map[(d["task_id"], int(d["seed"]), d["arm"])] = d

    # 2. Compute per-task median uncached real-RCAIDE core-h per eval (for cache-order-invariant H*!)
    med_core_h: dict[str, float] = {}
    for tid in TASKS_7:
        ws = [
            float(s.get("wall_s", 0.0)) / 3600.0
            for (t, _, _), ep in ep_map.items() if t == tid
            for s in ep.get("steps", [])[:BUDGET]
            if (not s.get("cache_hit")) and float(s.get("wall_s", 0.0)) > 1.0
        ]
        med_core_h[tid] = float(np.median(ws)) if ws else (387.6 / 3600.0)

    # 3. Pre-locked dual fuel thresholds per task (LogCEI 5-seed censored median & 1.05 * prelocked #39 ref!)
    prev_2b = json.loads((HERE / "validation" / "stage2b_subsonic17d_real_rcaide.json").read_text(encoding="utf-8"))
    ref_prelocked = prev_2b["ref_fuel_by_task"]

    thresholds: dict[str, dict[str, Any]] = {}
    for tid in TASKS_7:
        lcei_fs = []
        for sd in SEEDS_5:
            ep_l = ep_map.get((tid, sd, "LogCEI"))
            if ep_l:
                ff = [float(s["fuel_kg"]) for s in ep_l["steps"][:BUDGET] if s.get("feasible") and s.get("fuel_kg") is not None]
                lcei_fs.append(min(ff) if ff else None)
        obs_all = [
            float(s["fuel_kg"])
            for (t, _, _), ep in ep_map.items() if t == tid
            for s in ep.get("steps", [])[:BUDGET]
            if s.get("feasible") and s.get("fuel_kg") is not None
        ]
        ref_pre = float(ref_prelocked[tid]) if ref_prelocked.get(tid) else (min(obs_all) if obs_all else None)
        t_base = _censored_median(lcei_fs)
        t_tight = round(1.05 * ref_pre, 2) if ref_pre is not None else None
        thresholds[tid] = dict(
            T_base_kg=t_base,
            logcei_5seed_fuels_kg=lcei_fs,
            ref_fuel_prelocked_kg=(round(ref_pre, 2) if ref_pre is not None else None),
            ref_fuel_observed_all_kg=(round(min(obs_all), 2) if obs_all else None),
            T_tight_kg=t_tight,
        )

    # 4. Precompute source retrieval per task for consistent prior-misguided steps (t=7..20, r_u <= 0.28, infeasible)
    ret_by_tid = {
        tid: retrieve_nearest_source_optima(gpa.augment_aircraft_task(tasks_table[tid]["tau_vec"]), source_bank, m_nearest=M_NEAREST)
        for tid in TASKS_7
    }

    # 5. Per-episode separated physical metrics
    ep_metrics: dict[tuple[str, int, str], dict[str, Any]] = {}
    for (tid, sd, arm), ep in ep_map.items():
        steps = ep.get("steps", [])[:BUDGET]
        thr = thresholds[tid]
        t_base, t_tight = thr["T_base_kg"], thr["T_tight_kg"]
        ref_f = thr["ref_fuel_observed_all_kg"] or thr["ref_fuel_prelocked_kg"]
        m_ch = med_core_h[tid]
        ret = ret_by_tid[tid]

        feas_flags = [bool(s.get("feasible") and s.get("fuel_kg") is not None) for s in steps]
        fuels = [float(s["fuel_kg"]) if f else math.inf for s, f in zip(steps, feas_flags)]

        # Canonical task-uniform uncached core-h per eval (invariant to cache hits & cross-day worker count!)
        cum_ch = [(i + 1) * m_ch for i in range(BUDGET)]
        acc_ch = BUDGET * m_ch

        hit_15 = any(feas_flags[:15])
        hit_20 = any(feas_flags[:20])
        hit_48 = any(feas_flags)
        ff = next((i + 1 for i, f in enumerate(feas_flags) if f), BUDGET + 1)
        best_f = min(fuels) if hit_48 else None
        rel_gap_feas = ((best_f - ref_f) / ref_f * 100.0) if (best_f is not None and ref_f) else None
        viols = [float(s["violation"]) for s in steps if s.get("violation") is not None]
        min_v = min(viols) if viols else 1.0

        def _thr_eval(thr_val: float | None):
            if thr_val is None:
                return dict(attained=False, step_star=BUDGET + 1, core_h_star=round(acc_ch + m_ch, 4), ecdf=[0] * BUDGET)
            t_star = next((i + 1 for i, f in enumerate(fuels) if f <= thr_val + 1e-6), None)
            att = t_star is not None
            st_c = int(t_star) if att else (BUDGET + 1)
            ch_c = float(cum_ch[t_star - 1]) if att else (acc_ch + m_ch)
            ecdf = [1 if (att and (i + 1) >= t_star) else 0 for i in range(BUDGET)]
            return dict(attained=att, step_star=st_c, core_h_star=round(ch_c, 4), ecdf=ecdf)

        pri_wasted_7_20 = 0
        for idx_s in range(N_INIT, min(20, len(steps))):
            if not feas_flags[idx_s] and ret.get("valid"):
                u_arr = np.asarray(steps[idx_s]["u"], dtype=np.float64)
                r_u = float(np.sqrt(np.min(cdist(u_arr.reshape(1, -1), ret["U_src"], metric="sqeuclidean")) / 17.0))
                if r_u <= R0_RMS_PRIOR:
                    pri_wasted_7_20 += 1

        n_fail = sum(1 for s in steps if s.get("numerical_failure"))
        n_flips = sum(1 for s in steps[N_INIT:] if bool((s.get("diag") or {}).get("flipped") or (s.get("pol_info") or {}).get("flipped")))
        ws_aborted = any(
            bool((((s.get("diag") or {}).get("warm_abort_info")) or {}).get("aborted"))
            or bool((((s.get("pol_info") or {}).get("warm_abort_info")) or {}).get("aborted"))
            for s in steps[N_INIT:]
        )

        ep_metrics[(tid, sd, arm)] = dict(
            task_id=tid, seed=sd, arm=arm,
            hit_15=hit_15, hit_20=hit_20, hit_48=hit_48, miss_48=(not hit_48),
            first_feas=ff,
            t_base=_thr_eval(t_base), t_tight=_thr_eval(t_tight),
            prior_wasted_7_20=pri_wasted_7_20,
            pure_best_fuel_kg=(round(best_f, 2) if best_f is not None else None),
            pure_rel_gap_pct=(round(rel_gap_feas, 3) if rel_gap_feas is not None else None),
            min_viol=round(min_v, 5),
            n_num_failures=n_fail,
            n_flips=n_flips,
            warm_aborted=ws_aborted,
        )

    def _summarize(tids_sub: list[str], seeds_sub: list[int], arms_sub: list[str]) -> dict[str, Any]:
        arms_out: dict[str, Any] = {}
        task_means: dict[str, dict[str, dict[str, Any]]] = {a: {} for a in arms_sub}

        for arm in arms_sub:
            eps_all = [ep_metrics[(tid, sd, arm)] for tid in tids_sub for sd in seeds_sub if (tid, sd, arm) in ep_metrics]
            if not eps_all:
                continue
            for tid in tids_sub:
                eps_t = [ep_metrics[(tid, sd, arm)] for sd in seeds_sub if (tid, sd, arm) in ep_metrics]
                if not eps_t:
                    continue
                feas_f = [e["pure_best_fuel_kg"] for e in eps_t if e["pure_best_fuel_kg"] is not None]
                feas_g = [e["pure_rel_gap_pct"] for e in eps_t if e["pure_rel_gap_pct"] is not None]
                task_means[arm][tid] = dict(
                    n_seeds=len(eps_t),
                    hit_15_pct=round(100.0 * np.mean([e["hit_15"] for e in eps_t]), 1),
                    hit_20_pct=round(100.0 * np.mean([e["hit_20"] for e in eps_t]), 1),
                    miss_48_pct=round(100.0 * np.mean([e["miss_48"] for e in eps_t]), 1),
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
                    pure_gap_mean_pct=(round(float(np.mean(feas_g)), 3) if feas_g else None),
                    warm_abort_rate_pct=round(100.0 * np.mean([e["warm_aborted"] for e in eps_t]), 1),
                )

            t_rows = [task_means[arm][tid] for tid in tids_sub if tid in task_means[arm]]
            ecdf_base = [round(100.0 * float(np.mean([e["t_base"]["ecdf"][st] for e in eps_all])), 2) for st in range(BUDGET)]
            ecdf_tight = [round(100.0 * float(np.mean([e["t_tight"]["ecdf"][st] for e in eps_all])), 2) for st in range(BUDGET)]
            pure_gaps_all = [e["pure_rel_gap_pct"] for e in eps_all if e["pure_rel_gap_pct"] is not None]
            pure_fuels_all = [e["pure_best_fuel_kg"] for e in eps_all if e["pure_best_fuel_kg"] is not None]

            arms_out[arm] = dict(
                n_tasks=len(t_rows),
                n_episodes=len(eps_all),
                cold_start=dict(
                    hit_15_pct=round(float(np.mean([r["hit_15_pct"] for r in t_rows])), 2),
                    hit_20_pct=round(float(np.mean([r["hit_20_pct"] for r in t_rows])), 2),
                    first_feas_mean=round(float(np.mean([r["ff_mean"] for r in t_rows])), 2),
                    miss_48_pct=round(float(np.mean([r["miss_48_pct"] for r in t_rows])), 2),
                ),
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
                pure_feasible=dict(
                    n_feasible_episodes=len(pure_fuels_all),
                    feasible_rate_pct=round(100.0 * len(pure_fuels_all) / max(len(eps_all), 1), 2),
                    task_mean_rel_gap_pct=(round(float(np.mean([r["pure_gap_mean_pct"] for r in t_rows if r["pure_gap_mean_pct"] is not None])), 3) if any(r["pure_gap_mean_pct"] is not None for r in t_rows) else None),
                    episode_mean_rel_gap_pct=(round(float(np.mean(pure_gaps_all)), 3) if pure_gaps_all else None),
                    episode_median_rel_gap_pct=(round(float(np.median(pure_gaps_all)), 3) if pure_gaps_all else None),
                    episode_rel_gap_ci95=_bootstrap_ci95(pure_gaps_all),
                    episode_mean_fuel_kg=(round(float(np.mean(pure_fuels_all)), 1) if pure_fuels_all else None),
                ),
                flips_total=int(sum(e["n_flips"] for e in eps_all)),
                num_failures_total=int(sum(e["n_num_failures"] for e in eps_all)),
                warm_abort_rate_pct=round(float(np.mean([r["warm_abort_rate_pct"] for r in t_rows])), 1),
                per_task=task_means[arm],
            )

        paired: dict[str, Any] = {}
        for focus in [a for a in ("ShiftGuard_EqualW", "WarmStart_ShiftGuard", "MSCA_Unified") if a in arms_out]:
            paired[focus] = {}
            raw_b: dict[str, float | None] = {}
            raw_t: dict[str, float | None] = {}
            for other in arms_sub:
                if other == focus or other not in arms_out:
                    continue
                common_t = [tid for tid in tids_sub if tid in task_means[focus] and tid in task_means[other]]
                common_e = [(tid, sd) for tid in tids_sub for sd in seeds_sub if (tid, sd, focus) in ep_metrics and (tid, sd, other) in ep_metrics]
                tf_b = _wilcoxon_pair([task_means[focus][t]["t_base_steps_mean"] for t in common_t], [task_means[other][t]["t_base_steps_mean"] for t in common_t])
                tf_t = _wilcoxon_pair([task_means[focus][t]["t_tight_steps_mean"] for t in common_t], [task_means[other][t]["t_tight_steps_mean"] for t in common_t])
                ep_b = _wilcoxon_pair([ep_metrics[(t, s, focus)]["t_base"]["step_star"] for t, s in common_e], [ep_metrics[(t, s, other)]["t_base"]["step_star"] for t, s in common_e])
                ep_t = _wilcoxon_pair([ep_metrics[(t, s, focus)]["t_tight"]["step_star"] for t, s in common_e], [ep_metrics[(t, s, other)]["t_tight"]["step_star"] for t, s in common_e])
                raw_b[other] = ep_b["p_two"]
                raw_t[other] = ep_t["p_two"]
                paired[focus][other] = dict(
                    task_paired_T_base_steps=tf_b,
                    task_paired_T_tight_steps=tf_t,
                    stratified_ep_T_base_steps=ep_b,
                    stratified_ep_T_tight_steps=ep_t,
                )
            hb = _holm_correct(raw_b)
            ht = _holm_correct(raw_t)
            for other in paired[focus]:
                paired[focus][other]["stratified_ep_T_base_steps"]["p_holm"] = hb[other]
                paired[focus][other]["stratified_ep_T_tight_steps"]["p_holm"] = ht[other]

        return dict(arms=arms_out, paired=paired)

    # Compute incremental clean-attribution cache ledger from episode JSONs in EP_CLEAN_DIR
    c_m1 = c_m2 = c_loc = c_new = c_fail = 0
    c_wall = 0.0
    if EP_CLEAN_DIR.is_dir():
        for p in sorted(EP_CLEAN_DIR.glob("*.json")):
            ep = json.loads(p.read_text(encoding="utf-8"))
            for s in ep.get("steps", [])[:BUDGET]:
                src = s.get("cache_source")
                if src == "msca1_ro": c_m1 += 1
                elif src == "msca2_ro": c_m2 += 1
                elif src == "unified_rw": c_loc += 1
                else:
                    c_new += 1
                    c_wall += float(s.get("wall_s", 0.0))
                if s.get("numerical_failure"): c_fail += 1

    sum_6 = _summarize(SOLVABLE_6, SEEDS_5, CLEAN_ALL_ARMS_12)
    sum_7 = _summarize(TASKS_7, SEEDS_5, CLEAN_ALL_ARMS_12)
    sum_i4 = _summarize(["I4_01", "I4_02", "I4_03", "I4_04"], SEEDS_5, CLEAN_ALL_ARMS_12)
    sum_o4 = _summarize(["O4_01", "O4_04"], SEEDS_5, CLEAN_ALL_ARMS_12)
    sum_o405 = _summarize(["O4_05"], SEEDS_5, CLEAN_ALL_ARMS_12)
    sum_abl_2t = _summarize(ABL_TASKS, SEEDS_ABL, CLEAN_ABLATION_ARMS_2T)

    doc = dict(
        schema="msca_unified_stage2b_subsonic17d_clean_attribution_v1",
        generated_at=gpa.now_iso(),
        wall_elapsed_s=round(wall_elapsed_s, 1),
        min_free_ram_gib=round(min_free_ram, 3),
        legacy_msca_v2_excised=True,
        locked_controls=dict(
            w_prior_star=round(w_prior_star, 6),
            sigma_x=SIGMA_X_17D,
            m_nearest=M_NEAREST,
            n_init=N_INIT,
            budget=BUDGET,
            n_sat=4,
            p_ann=1.5,
            r0_rms_prior=R0_RMS_PRIOR,
        ),
        checkpoints=ckpt_meta,
        median_uncached_core_h_per_eval={k: round(v, 5) for k, v in med_core_h.items()},
        prelocked_thresholds=thresholds,
        clean_attribution_cache_ledger=dict(
            new_episodes_count=(len(list(EP_CLEAN_DIR.glob("*.json"))) if EP_CLEAN_DIR.is_dir() else 0),
            total_eval_calls=c_m1 + c_m2 + c_loc + c_new,
            msca1_ro_hits=c_m1,
            msca2_ro_hits=c_m2,
            unified_rw_hits=c_loc,
            new_real_rcaide_evals=c_new,
            cache_hit_rate=round((c_m1 + c_m2 + c_loc) / max(c_m1 + c_m2 + c_loc + c_new, 1), 4),
            numerical_failures=c_fail,
            new_eval_core_hours=round(c_wall / 3600.0, 3),
        ),
        summary_6solvable_5seed=sum_6,
        summary_all7_5seed=sum_7,
        summary_I4_5seed=sum_i4,
        summary_O4_solvable_5seed=sum_o4,
        summary_O4_05_extreme_5seed=sum_o405,
        summary_clean_ablations_2tasks_401_403=sum_abl_2t,
    )
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(doc, indent=2), encoding="utf-8")

    # Export 3 strictly separated Task 3 CSV source tables (ZERO legacy MSCA_v2_* rows!)
    tables_dir.mkdir(parents=True, exist_ok=True)
    with (tables_dir / "table10_stage2b_clean_attribution_coldstart.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Subset", "Arm", "N_Tasks", "N_Eps", "Hit15_pct", "Hit20_pct", "FirstFeas_Mean", "Miss48_pct", "WarmAbort_pct"])
        for sn, sd_d in [("Solvable6_5Seed", sum_6), ("All7_5Seed", sum_7), ("CleanAbl_2Tasks_3Seed", sum_abl_2t)]:
            for arm, ad in sd_d["arms"].items():
                cs = ad["cold_start"]
                w.writerow([sn, arm, ad["n_tasks"], ad["n_episodes"], cs["hit_15_pct"], cs["hit_20_pct"], cs["first_feas_mean"], cs["miss_48_pct"], ad["warm_abort_rate_pct"]])

    with (tables_dir / "table11_stage2b_clean_attribution_thresholds.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Subset", "Arm", "N_Tasks", "N_Eps",
            "T_base_Hit_pct", "T_base_Steps_Mean", "T_base_CoreH_Mean",
            "T_tight_Hit_pct", "T_tight_Steps_Mean", "T_tight_CoreH_Mean",
            "PriorWasted_7_20_Mean",
        ])
        for sn, sd_d in [("Solvable6_5Seed", sum_6), ("All7_5Seed", sum_7), ("CleanAbl_2Tasks_3Seed", sum_abl_2t)]:
            for arm, ad in sd_d["arms"].items():
                th = ad["thresholds"]
                w.writerow([
                    sn, arm, ad["n_tasks"], ad["n_episodes"],
                    th["T_base_hit_pct"], th["T_base_steps_mean"], th["T_base_core_h_mean"],
                    th["T_tight_hit_pct"], th["T_tight_steps_mean"], th["T_tight_core_h_mean"],
                    th["prior_wasted_7_20_mean"],
                ])

    with (tables_dir / "table12_stage2b_clean_attribution_pure_fuel.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Subset", "Arm", "N_Feas_Eps", "Feas_Rate_pct", "TaskMean_RelGap_pct", "EpMean_RelGap_pct", "EpMedian_RelGap_pct", "EpMean_Fuel_kg"])
        for sn, sd_d in [("Solvable6_5Seed", sum_6), ("All7_5Seed", sum_7), ("CleanAbl_2Tasks_3Seed", sum_abl_2t)]:
            for arm, ad in sd_d["arms"].items():
                pf = ad["pure_feasible"]
                w.writerow([
                    sn, arm, pf["n_feasible_episodes"], pf["feasible_rate_pct"],
                    pf["task_mean_rel_gap_pct"], pf["episode_mean_rel_gap_pct"],
                    pf["episode_median_rel_gap_pct"], pf["episode_mean_fuel_kg"],
                ])

    return doc


def main() -> None:
    ap = argparse.ArgumentParser(description="Issue #41 Task 2: 17D Subsonic Real RCAIDE Clean Attribution")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--only-arms", default="", help="Optional comma-separated arm subset")
    ap.add_argument("--audit-only", action="store_true")
    args = ap.parse_args()

    t0 = time.perf_counter()
    frozen_dir = HERE / "runs" / "frozen"
    val_dir = HERE / "validation"
    tables_dir = HERE / "tables_latex"

    loaded_models: dict[str, Any] = {}
    ckpt_meta: dict[str, Any] = {}
    for key, fname in (
        ("full",       "msca_unified_subsonic17d.pt"),
        ("supervised", "msca_unified_subsonic17d_supervised.pt"),
        ("nofilm",     "msca_unified_subsonic17d_nofilm.pt"),
        ("equalgroup", "msca_unified_subsonic17d_equalgroup.pt"),
    ):
        p = frozen_dir / fname
        if p.is_file():
            m, cfg, sha = load_unified_checkpoint(p)
            loaded_models[key] = dict(model=m, cfg=cfg, sha256=sha)
            ckpt_meta[key] = dict(file=fname, sha256=sha, w_prior=round(float(m.get_w_prior().item()), 6), use_film=m.use_film, constraint_mode=m.constraint_mode)
        elif not args.audit_only:
            raise FileNotFoundError(f"Missing required clean checkpoint: {p}. Run train_17d_clean_ablations.py first!")

    w_prior_star = float(loaded_models["full"]["model"].get_w_prior().item())
    tasks_table = _read_tasks_table()
    source_bank = build_real_source_bank()

    arms_to_run = [a.strip() for a in args.only_arms.split(",") if a.strip()] if args.only_arms else list(NEW_ARMS_7)
    min_free_ram = meminfo()["avail_gb"]

    if not args.audit_only:
        # Order: WarmStart_ShiftGuard -> ShiftGuard_EqualW -> IterDecay -> MSCA_Unified_Frozen -> Supervised -> NoFiLM -> EqualGroup
        jobs = [(tid, sd, arm) for arm in arms_to_run for tid in TASKS_7 for sd in SEEDS_5]
        avail_gb = meminfo()["avail_gb"]
        eff_workers = max(4, min(int(args.workers), int(max(avail_gb - 6.5, 2.0) / 0.45)))
        print(
            f"[ISSUE #41 TASK 2] Locked w_prior*={w_prior_star:.6f} | Launching {len(jobs)} real v0.3 RCAIDE episodes "
            f"(workers={eff_workers}, freeRAM={avail_gb:.2f} GiB, RO+RW cache=14,700+ files)...",
            flush=True,
        )
        s2b._POOL = PersistentRCAIDEPool(size=eff_workers)
        try:
            with ThreadPoolExecutor(max_workers=eff_workers) as ex:
                futs = [
                    ex.submit(run_17d_clean_episode, tid, sd, arm, tasks_table, w_prior_star, loaded_models, source_bank)
                    for tid, sd, arm in jobs
                ]
                for f in as_completed(futs):
                    f.result()
                    min_free_ram = min(min_free_ram, meminfo()["avail_gb"])
        finally:
            s2b._POOL.close_all()
            s2b._POOL = None

    out_json = val_dir / "stage2b_subsonic17d_clean_attribution.json"
    doc = synthesize_2b_clean(
        tasks_table=tasks_table,
        source_bank=source_bank,
        w_prior_star=w_prior_star,
        ckpt_meta=ckpt_meta,
        out_json=out_json,
        tables_dir=tables_dir,
        min_free_ram=min_free_ram,
        wall_elapsed_s=(time.perf_counter() - t0),
    )

    print("\n=== ISSUE #41 TASK 2 REAL v0.3 RCAIDE SCOREBOARD (6 Solvable Tasks x 5 Seeds = 30 eps/arm) ===", flush=True)
    for arm, ad in doc["summary_6solvable_5seed"]["arms"].items():
        cs, th, pf = ad["cold_start"], ad["thresholds"], ad["pure_feasible"]
        print(
            f"  {arm:24s} | Hit15={cs['hit_15_pct']:5.1f}% FF={cs['first_feas_mean']:5.2f} | "
            f"T_base={th['T_base_hit_pct']:5.1f}% ({th['T_base_steps_mean']:5.2f}st, {th['T_base_core_h_mean']:5.2f}h) | "
            f"T_tight={th['T_tight_hit_pct']:5.1f}% ({th['T_tight_steps_mean']:5.2f}st) | "
            f"Wasted7-20={th['prior_wasted_7_20_mean']:4.2f} | PureGap={pf['episode_mean_rel_gap_pct']}%",
            flush=True,
        )
    print(f"\n[ISSUE #41 TASK 2 COMPLETE] Saved {out_json} + tables10..12.csv ({doc['wall_elapsed_s']}s)", flush=True)


if __name__ == "__main__":
    main()
