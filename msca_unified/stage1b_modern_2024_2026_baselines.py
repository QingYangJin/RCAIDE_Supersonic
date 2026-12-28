# -*- coding: utf-8 -*-
"""Stage 1b: 2024-2026 Modern BO SOTA Baselines across ALL THREE Levels (Zero New CFD!).

Strictly reuses identical (task, seed, n_0=6) initial prefixes and budgets B across:
  - Level 1 Math (Ellipsoid 10D, Hartmann 6D, Ackley 12D; 30 test tasks each = 90 tasks):
      * LogCEI_DimScaled        (Hvarfner et al., ICML 2024, BoTorch v0.12+ default)
      * IterDecay_Prior_LogCEI  (piBO / DynMeanBO ICLR 2026 fixed-step prior decay, w_prior tuned ONLY on Val_12)
  - Level 2 17D Subsonic HGP (16 unseen test tasks x 3 seeds = 48 eps/arm):
      * LogCEI_DimScaled
      * IterDecay_Prior_LogCEI  (w_prior tuned ONLY on Val_16)
      * MSCA_Unified_DimScaled  (frozen msca_unified_subsonic17d.pt + Hvarfner DimScaledARDGP, also checked on Val_16)
  - Level 3 19D Strict Equal-Area Concorde (52 unseen test tasks x 3 seeds = 156 eps/arm):
      * LogCEI_DimScaled
      * IterDecay_Prior_LogCEI  (w_prior tuned ONLY on Val_24)
      * MSCA_Unified_DimScaled  (frozen msca_unified_concorde19d.pt + Hvarfner DimScaledARDGP, also checked on Val_24)

Outputs:
  - `validation/stage1b_modern_2024_2026_baselines.json`
  - Updates `validation/stage1_unified_offline_audit.json` cleanly with `stage1b_modern_2024_2026`!
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
from scipy.stats import wilcoxon
import torch

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
MSCA2_RO = Path(r"D:\RCAIDE\.worktrees\msca2-workstation\research\fsaf_aircraft_metaopt\msca_2")
STAGE1_NPZ_EXACT = MSCA2_RO.parent / "msca_1" / "validation" / "stage1_unified_dataset.npz"
CONCORDE_V2_DIR = REPO_ROOT / "supersonic_mdo_cfd" / "concorde_mdo_v2"
for _p in (str(HERE), str(MSCA2_RO), str(CONCORDE_V2_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from baselines_2024_2026 import (
    IterDecayPriorLogCEIPolicy,
    LogCEIDimScaledPolicy,
    MSCAUnifiedDimScaledPolicy,
)
from msca_core import gpa, load_unified_checkpoint
from math_benchmarks_v2 import build_math_family
from stage1_math_runner import _closed_loop_eval_delta
from hier_gp_env_v2 import WideSpectrumHierGPEnv
from stage2_gp_ablations_v2 import _closed_loop_eval_hgp
from concorde_v2_policies import L0FilteredCandidateMenu19D, sample_l0_valid_sobol_19d
from stage2_surrogate_and_tasks_v2 import ConcordeV2Surrogate16D, encode_concorde_task_5d
from stage2_msca_v2_concorde_v2 import SurrogateTaskEnvV2

# ---------------------------------------------------------------------------
# Statistical helpers
# ---------------------------------------------------------------------------
def _bootstrap_ci(vals, n_boot=2000, seed=20261228):
    arr = np.asarray([v for v in vals if v is not None and math.isfinite(v)], dtype=np.float64)
    if len(arr) < 2:
        return None
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = np.mean(arr[idx], axis=1)
    return [round(float(np.percentile(means, 2.5)), 4), round(float(np.percentile(means, 97.5)), 4)]


def _wilcoxon_p(a_vals, b_vals):
    diffs = np.asarray([a - b for a, b in zip(a_vals, b_vals) if math.isfinite(a) and math.isfinite(b)], dtype=np.float64)
    nz = diffs[np.abs(diffs) > 1e-12]
    if len(nz) < 4:
        return dict(n_nz=int(len(nz)), p_two=None, p_less=None)
    try:
        _, p_two = wilcoxon(nz, alternative="two-sided", zero_method="wilcox")
        _, p_less = wilcoxon(nz, alternative="less", zero_method="wilcox")
        return dict(n_nz=int(len(nz)), p_two=float(p_two), p_less=float(p_less))
    except Exception:
        return dict(n_nz=int(len(nz)), p_two=None, p_less=None)


# ---------------------------------------------------------------------------
# LEVEL 1 MATH WORKER
# ---------------------------------------------------------------------------
def _worker_l1_src_opt(args_t):
    ti, tk, base_sd = args_t
    _, U1, Y1, _, V1 = _closed_loop_eval_delta(tk, np.zeros(7, dtype=np.float64), base_sd + 503 * ti, budget=36)
    f0 = np.isfinite(Y1)
    bu = U1[int(np.where(f0)[0][np.argmin(Y1[f0])])] if np.any(f0) else U1[int(np.argmin(V1))]
    return ti, dict(task_id=tk.task_id, tau_feat=tk.tau_feat, best_u=bu)


def _worker_l1_ep(args_t):
    task, arm, ep_seed, source_bank, w_prior, sigma_x, fit_hp = args_t
    torch.set_num_threads(1)
    n_init, budget = 6, 48
    init_U = gpa.make_initial_sobol(n_init, task.dim, ep_seed)
    init_Y, init_G, init_V, _ = task.evaluate_batch(init_U)
    menu_gen = gpa.CandidateMenu(dim=task.dim, n_global=128, n_local=128, seed=ep_seed)

    if arm == "LogCEI_DimScaled":
        pol = LogCEIDimScaledPolicy(fit_hypers=True)
    elif arm == "IterDecay_Prior_LogCEI":
        pol = IterDecayPriorLogCEIPolicy(source_bank, w_prior=w_prior, p_decay=1.5, sigma_x=sigma_x, fit_hypers=fit_hp)
    else:
        raise ValueError(arm)

    U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
    for st in range(n_init, budget):
        U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=budget)
        u_next, _ = pol.select(U_a, Y_a, G_a, V_a, menu, task.tau_feat, step=st, budget=budget)
        y, g, v, _ = task.evaluate_one(u_next)
        U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)

    Y_all, V_all = np.array(Y_l), np.array(V_l)
    feas = np.isfinite(Y_all)
    good = np.where(feas)[0]
    ff_pen = int(good[0] + 1) if len(good) > 0 else (budget + 1)
    best_regret_curve = []
    cur_best = math.inf
    for t_i in range(budget):
        if feas[t_i] and Y_all[t_i] < cur_best:
            cur_best = float(Y_all[t_i])
        if math.isfinite(cur_best):
            best_regret_curve.append(max(0.0, cur_best - task.f_opt))
        else:
            best_regret_curve.append(float(task.infeas_penalty_regret))
    norm_curve = [x / task.regret_scale for x in best_regret_curve]
    return dict(
        task_id=task.task_id, split=task.split, arm=arm, seed=ep_seed,
        hit=bool(len(good) > 0), first_feas_pen=ff_pen, feas_rate=round(float(np.mean(feas)), 4),
        norm_final_regret=round(float(norm_curve[-1]), 5),
        norm_auc_regret=round(float(np.mean(norm_curve)), 5),
        norm_curve=[round(float(x), 5) for x in norm_curve],
    )


def run_level1_stage1b(pool: ProcessPoolExecutor, seed: int = 20261222) -> dict[str, Any]:
    print("\n[STAGE 1b · LEVEL 1 MATH] Running LogCEI_DimScaled & IterDecay_Prior_LogCEI (90 unseen tasks)...", flush=True)
    l1_u = json.loads((HERE / "validation" / "stage1_l1_math_unified.json").read_text(encoding="utf-8"))
    out = {}
    for fi, fam in enumerate(("ellipsoid", "hartmann", "ackley")):
        t0 = time.perf_counter()
        bundle = build_math_family(fam, seed=seed)
        sp = bundle["splits"]
        train_t, val_t = sp["train"], sp["val"]
        test_t = sp["test_id"] + sp["test_ood"]

        # Exact Train_48 source optima matching Stage 1.1 bit-for-bit!
        src_res = list(pool.map(_worker_l1_src_opt, [(ti, tk, seed + 1000 * fi) for ti, tk in enumerate(train_t)]))
        src_res.sort(key=lambda z: z[0])
        src_bank = [r for _, r in src_res]

        sigma_x = 0.22
        # Strict Val_12 selection for IterDecay_Prior_LogCEI w_prior in (0.5, 0.75, 1.0, 1.25)
        val_grid = []
        best_wp, best_vsc = 0.75, math.inf
        for wp in (0.5, 0.75, 1.0, 1.25):
            v_jobs = [(tk, "IterDecay_Prior_LogCEI", seed + 1000 * fi + 900 + vi, src_bank, wp, sigma_x, False) for vi, tk in enumerate(val_t)]
            v_eps = list(pool.map(_worker_l1_ep, v_jobs))
            v_sc = float(np.mean([0.65 * e["norm_final_regret"] + 0.35 * e["norm_auc_regret"] for e in v_eps]))
            val_grid.append(dict(w_prior=wp, val_score=round(v_sc, 5)))
            if v_sc < best_vsc:
                best_vsc, best_wp = v_sc, wp

        # Exact seed=seed+50000*fi+101*ti matching Stage 1.1 & #35!
        jobs = [
            (tk, arm, seed + 50000 * fi + 101 * ti, src_bank, best_wp, sigma_x, True)
            for ti, tk in enumerate(test_t)
            for arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI")
        ]
        eps = list(pool.map(_worker_l1_ep, jobs))

        u_eps_map = {e["task_id"]: e for e in l1_u["families"][fam]["new_episodes"] if e["arm"] == "MSCA_Unified"}

        fam_arms, fam_ood6, paired_vs_unified = {}, {}, {}
        for arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI"):
            ae = [e for e in eps if e["arm"] == arm]
            oe = [e for e in ae if e["split"] == "test_ood"]
            regs = [e["norm_final_regret"] for e in ae]
            aucs = [e["norm_auc_regret"] for e in ae]
            curves = np.array([e["norm_curve"] for e in ae], dtype=np.float64)
            fam_arms[arm] = dict(
                n=len(ae),
                final_regret_mean=round(float(np.mean(regs)), 5),
                final_regret_ci95=_bootstrap_ci(regs),
                auc_regret_mean=round(float(np.mean(aucs)), 5),
                first_feas_pen_mean=round(float(np.mean([e["first_feas_pen"] for e in ae])), 3),
                hit_rate=round(float(np.mean([1.0 if e["hit"] else 0.0 for e in ae])), 4),
                norm_curve_mean=[round(float(x), 5) for x in np.mean(curves, axis=0)],
            )
            fam_ood6[arm] = dict(
                n=len(oe),
                final_regret_mean=round(float(np.mean([e["norm_final_regret"] for e in oe])), 5),
                auc_regret_mean=round(float(np.mean([e["norm_auc_regret"] for e in oe])), 5),
            )
            ae_map = {e["task_id"]: e for e in ae}
            common = sorted(set(u_eps_map) & set(ae_map))
            va = [u_eps_map[k]["norm_final_regret"] for k in common]
            vb = [ae_map[k]["norm_final_regret"] for k in common]
            w = sum(1 for x, y in zip(va, vb) if x < y - 1e-6)
            l = sum(1 for x, y in zip(va, vb) if x > y + 1e-6)
            paired_vs_unified[arm] = dict(
                n=len(common), win=w, tie=len(common) - w - l, loss=l,
                mean_diff=round(float(np.mean(np.array(va) - np.array(vb))), 5),
                wilcoxon=_wilcoxon_p(va, vb),
            )

        u_all = l1_u["families"][fam]["summary_all30"]["arms"]["MSCA_Unified"]["final_regret_mean"]
        print(
            f"  [L1 {fam:9s}] MSCA_Unified={u_all:.4f} | LogCEI_DimScaled={fam_arms['LogCEI_DimScaled']['final_regret_mean']:.4f} "
            f"(OOD6={fam_ood6['LogCEI_DimScaled']['final_regret_mean']:.4f}) | "
            f"IterDecay_Prior={fam_arms['IterDecay_Prior_LogCEI']['final_regret_mean']:.4f} "
            f"(wp={best_wp}, OOD6={fam_ood6['IterDecay_Prior_LogCEI']['final_regret_mean']:.4f}) ({time.perf_counter()-t0:.1f}s)",
            flush=True,
        )
        out[fam] = dict(
            val_w_prior_grid=val_grid, best_w_prior=best_wp,
            all30_arms=fam_arms, ood6_arms=fam_ood6,
            paired_msca_unified_vs=paired_vs_unified,
            episodes=[{k: v for k, v in e.items() if k != "norm_curve"} for e in eps],
        )
    return out


# ---------------------------------------------------------------------------
# LEVEL 2 17D HGP WORKER
# ---------------------------------------------------------------------------
_W_HGP: dict[str, Any] = {}


def _init_l2_worker(seed: int) -> None:
    global _W_HGP
    torch.set_num_threads(1)
    env = WideSpectrumHierGPEnv(seed=seed).build(npz_path=STAGE1_NPZ_EXACT)
    _W_HGP = {tk.task_id: tk for sp in env.tasks.values() for tk in sp}


def _worker_l2_ep(args_t):
    task_id, arm, sd, source_bank, w_prior, ckpt_path = args_t
    torch.set_num_threads(1)
    task = _W_HGP[task_id]
    n_init, budget = 6, 48
    init_U = gpa.make_initial_lhs(n_init, 17, sd)
    init_Y, init_G, init_V, _ = task.evaluate_batch(init_U)
    menu_gen = gpa.CandidateMenu(dim=17, n_global=128, n_local=128, seed=sd)

    if arm == "LogCEI_DimScaled":
        pol = LogCEIDimScaledPolicy(fit_hypers=True)
    elif arm == "IterDecay_Prior_LogCEI":
        pol = IterDecayPriorLogCEIPolicy(source_bank, w_prior=w_prior, p_decay=1.5, sigma_x=0.20, fit_hypers=False)
    elif arm == "MSCA_Unified_DimScaled":
        model, cfg, _ = load_unified_checkpoint(Path(ckpt_path))
        pol = MSCAUnifiedDimScaledPolicy(
            model, source_bank=source_bank, k_steps=int(cfg.get("k_steps", 4)),
            use_rollback=True, min_obs_adapt=6, fit_hypers=True, sigma_x=0.20, seed=sd,
        )
    else:
        raise ValueError(arm)

    U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
    for st in range(n_init, budget):
        U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=budget)
        u_next, _ = pol.select(U_a, Y_a, G_a, V_a, menu, task.tau_feat, step=st, budget=budget)
        y, g, v, _ = task.evaluate_one(u_next)
        U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)

    Y_all, V_all = np.array(Y_l), np.array(V_l)
    feas = np.isfinite(Y_all)
    good = np.where(feas)[0]
    hit = len(good) > 0
    ff_pen = int(good[0] + 1) if hit else (budget + 1)
    ref = task.probe_best_fuel if task.probe_best_fuel else 1.0
    nodes = {}
    for B in (12, 24, 32, 48):
        fb = feas[:B]
        if np.any(fb):
            bf = float(np.nanmin(Y_all[:B][fb]))
            rg = (bf - ref) / ref * 100.0
            nodes[f"B{B}"] = dict(hit=True, best_fuel=round(bf, 2), rel_gap_pct=round(rg, 4), pen_gap_pct=round(rg, 4))
        else:
            nodes[f"B{B}"] = dict(hit=False, best_fuel=None, rel_gap_pct=None, pen_gap_pct=60.0)
    return dict(
        task_id=task.task_id, split=task.split, regime=task.regime, seed=sd, arm=arm,
        hit=hit, first_feas_pen=ff_pen, feas_rate=round(float(np.mean(feas)), 4), nodes=nodes,
    )


def _worker_l2_src_opt(args_t):
    ti, task_id, seed = args_t
    tk = _W_HGP[task_id]
    _, U1, Y1, _, V1 = _closed_loop_eval_hgp(tk, np.zeros(7, dtype=np.float64), seed + 503 * ti, budget=36)
    f0 = np.isfinite(Y1)
    bu = U1[int(np.where(f0)[0][np.argmin(Y1[f0])])] if np.any(f0) else U1[int(np.argmin(V1))]
    return ti, dict(task_id=tk.task_id, tau_feat=tk.tau_feat, best_u=bu)


def run_level2_stage1b(workers: int, seed: int = 20261222) -> dict[str, Any]:
    print("\n[STAGE 1b · LEVEL 2 17D HGP] Running LogCEI_DimScaled, IterDecay_Prior_LogCEI, MSCA_Unified_DimScaled...", flush=True)
    t0 = time.perf_counter()
    env = WideSpectrumHierGPEnv(seed=seed).build(npz_path=STAGE1_NPZ_EXACT)
    train_ids = [tk.task_id for tk in env.tasks["train"]]
    val_ids = [tk.task_id for tk in env.tasks["val"]]
    test16 = env.tasks["test_id"] + env.tasks["test_ood"]

    ckpt_17d = str(HERE / "runs" / "frozen" / "msca_unified_subsonic17d.pt")
    l2_u = json.loads((HERE / "validation" / "stage1_l2_subsonic17d_unified.json").read_text(encoding="utf-8"))

    with ProcessPoolExecutor(max_workers=workers, initializer=_init_l2_worker, initargs=(seed,)) as pool:
        # Exact Train_64 source optima matching Stage 1.2 bit-for-bit!
        src_res = list(pool.map(_worker_l2_src_opt, [(ti, tid, seed) for ti, tid in enumerate(train_ids)]))
        src_res.sort(key=lambda z: z[0])
        source_bank = [r for _, r in src_res]
        # Strict Val_16 selection for IterDecay_Prior_LogCEI w_prior
        val_grid = []
        best_wp, best_vsc = 1.0, math.inf
        for wp in (0.5, 0.75, 1.0, 1.25):
            v_jobs = [(vid, "IterDecay_Prior_LogCEI", seed + 900 + vi, source_bank, wp, "") for vi, vid in enumerate(val_ids)]
            v_eps = list(pool.map(_worker_l2_ep, v_jobs))
            v_sc = float(np.mean([0.65 * e["nodes"]["B48"]["pen_gap_pct"] + 0.35 * e["nodes"]["B24"]["pen_gap_pct"] for e in v_eps]))
            val_grid.append(dict(w_prior=wp, val_score=round(v_sc, 4)))
            if v_sc < best_vsc:
                best_vsc, best_wp = v_sc, wp

        # Also evaluate MSCA_Unified_DimScaled on Val_16 to report orthogonal GP delta honestly!
        v_ds_eps = list(pool.map(_worker_l2_ep, [(vid, "MSCA_Unified_DimScaled", seed + 900 + vi, source_bank, best_wp, ckpt_17d) for vi, vid in enumerate(val_ids)]))
        val_ds_score = round(float(np.mean([0.65 * e["nodes"]["B48"]["pen_gap_pct"] + 0.35 * e["nodes"]["B24"]["pen_gap_pct"] for e in v_ds_eps])), 4)

        jobs = [
            (tk.task_id, arm, s + 1000 * ti, source_bank, best_wp, ckpt_17d)
            for ti, tk in enumerate(test16)
            for s in (301, 302, 303)
            for arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "MSCA_Unified_DimScaled")
        ]
        eps = list(pool.map(_worker_l2_ep, jobs))

    u_map = {(e["task_id"], e["seed"]): e for e in l2_u["new_episodes"] if e["arm"] == "MSCA_Unified"}

    def _sum_sub(elist):
        res = {}
        for arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "MSCA_Unified_DimScaled"):
            lst = [e for e in elist if e["arm"] == arm]
            b48 = [e["nodes"]["B48"]["pen_gap_pct"] for e in lst]
            b24 = [e["nodes"]["B24"]["pen_gap_pct"] for e in lst]
            res[arm] = dict(
                n=len(lst),
                hit_rate=round(float(np.mean([1.0 if e["hit"] else 0.0 for e in lst])), 4),
                first_feas_pen_mean=round(float(np.mean([e["first_feas_pen"] for e in lst])), 3),
                b24_pen_gap_mean=round(float(np.mean(b24)), 4),
                b48_pen_gap_mean=round(float(np.mean(b48)), 4),
                b48_pen_gap_ci95=_bootstrap_ci(b48),
            )
        return res

    paired = {}
    for arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "MSCA_Unified_DimScaled"):
        amap = {(e["task_id"], e["seed"]): e for e in eps if e["arm"] == arm}
        common = sorted(set(u_map) & set(amap))
        ga = [u_map[k]["nodes"]["B48"]["pen_gap_pct"] for k in common]
        gb = [amap[k]["nodes"]["B48"]["pen_gap_pct"] for k in common]
        w = sum(1 for x, y in zip(ga, gb) if x < y - 1e-6)
        l = sum(1 for x, y in zip(ga, gb) if x > y + 1e-6)
        paired[arm] = dict(
            n=len(common), win=w, tie=len(common) - w - l, loss=l,
            diff_b48_pct=round(float(np.mean(np.array(ga) - np.array(gb))), 4),
            wilcoxon=_wilcoxon_p(ga, gb),
        )

    all16 = _sum_sub(eps)
    ood4 = _sum_sub([e for e in eps if e["split"] == "test_ood"])
    tight = _sum_sub([e for e in eps if e["regime"] == "tight"])
    loose = _sum_sub([e for e in eps if e["regime"] == "loose"])
    for arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "MSCA_Unified_DimScaled"):
        print(
            f"  [L2 17D] {arm:24s} | All16={all16[arm]['b48_pen_gap_mean']:6.2f}% | "
            f"Tight={tight[arm]['b48_pen_gap_mean']:6.2f}% | Loose={loose[arm]['b48_pen_gap_mean']:6.2f}% | "
            f"OOD4={ood4[arm]['b48_pen_gap_mean']:6.2f}% | FF={all16[arm]['first_feas_pen_mean']:4.2f}",
            flush=True,
        )
    print(f"  [L2 17D Val-16] MSCA_Unified_DimScaled val_score={val_ds_score} (vs default GP -17.8086) ({time.perf_counter()-t0:.1f}s)", flush=True)
    return dict(
        val_w_prior_grid=val_grid, best_w_prior=best_wp,
        val_msca_unified_dimscaled=val_ds_score,
        all16=all16, ood4=ood4, tight=tight, loose=loose,
        paired_msca_unified_vs=paired,
        episodes=eps,
    )


# ---------------------------------------------------------------------------
# LEVEL 3 19D CONCORDE WORKER
# ---------------------------------------------------------------------------
_W_SURR19 = None


def _init_l3_worker(surr_path_str: str) -> None:
    global _W_SURR19
    torch.set_num_threads(1)
    _W_SURR19 = ConcordeV2Surrogate16D.load(Path(surr_path_str))


def _worker_l3_refine_ref(args_t):
    td, rf, probe_U = args_t
    env = SurrogateTaskEnvV2(td, _W_SURR19, ref_fuel_kg=rf)
    Yp, _, _ = env.eval_batch(probe_U)
    fp = np.isfinite(Yp)
    if np.any(fp):
        rf = min(rf, float(np.nanmin(Yp[fp])))
    return td["task_id"], float(rf)


def _worker_l3_ep(args_t):
    td, ref_fuel_kg, arm, sd, source_bank, w_prior, ckpt_path = args_t
    torch.set_num_threads(1)
    env = SurrogateTaskEnvV2(td, _W_SURR19, ref_fuel_kg=ref_fuel_kg)
    n_init, budget = 6, 40
    init_U = sample_l0_valid_sobol_19d(n_init, sd, dim=19)
    init_Y, init_G, init_V = env.eval_batch(init_U)
    menu_gen = L0FilteredCandidateMenu19D(dim=19, n_global=128, n_local=128, seed=sd)

    if arm == "LogCEI_DimScaled":
        pol = LogCEIDimScaledPolicy(fit_hypers=True)
    elif arm == "IterDecay_Prior_LogCEI":
        pol = IterDecayPriorLogCEIPolicy(source_bank, w_prior=w_prior, p_decay=1.5, sigma_x=0.20, fit_hypers=False)
    elif arm == "MSCA_Unified_DimScaled":
        model, cfg, _ = load_unified_checkpoint(Path(ckpt_path))
        pol = MSCAUnifiedDimScaledPolicy(
            model, source_bank=source_bank, k_steps=int(cfg.get("k_steps", 4)),
            use_rollback=True, min_obs_adapt=6, fit_hypers=True, sigma_x=0.20, seed=sd,
        )
    else:
        raise ValueError(arm)

    U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
    t_pol = 0.0
    for st in range(n_init, budget):
        U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        ts0 = time.perf_counter()
        menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=budget)
        u_next, _ = pol.select(U_a, Y_a, G_a, V_a, menu, env.tau_feat, step=st, budget=budget)
        t_pol += time.perf_counter() - ts0
        y, g, v, _ = env.eval_one(u_next)
        U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)

    Y_all, V_all = np.array(Y_l), np.array(V_l)
    feas = np.isfinite(Y_all)
    good = np.where(feas)[0]
    hit = len(good) > 0
    ff_pen = int(good[0] + 1) if hit else (budget + 1)
    ref = max(env.ref_fuel_kg, 1.0)
    best_f = float(np.nanmin(Y_all[feas])) if hit else None
    rg = ((best_f - ref) / ref * 100.0) if hit else None
    pen = rg if rg is not None else 65.0

    best_curve = []
    cb = math.inf
    for i in range(budget):
        if feas[i] and Y_all[i] < cb:
            cb = float(Y_all[i])
        best_curve.append(round((cb - ref) / ref * 100.0, 3) if math.isfinite(cb) else None)
    b20_rg = best_curve[19]
    return dict(
        task_id=env.task_id, split=env.split, stratum=env.stratum, seed=sd, arm=arm,
        hit=hit, first_feas_pen=ff_pen, feas_rate=round(float(np.mean(feas)), 4),
        best_fuel_kg=(round(best_f, 1) if best_f is not None else None),
        rel_gap_pct=(round(rg, 3) if rg is not None else None),
        penalized_gap_pct=round(float(pen), 3),
        b20_pen_gap_pct=(round(float(b20_rg), 3) if b20_rg is not None else 65.0),
        mean_step_ms=round(t_pol / max(budget - n_init, 1) * 1000.0, 2),
        best_gap_curve=best_curve,
    )


def run_level3_stage1b(workers: int, seed: int = 20261226) -> dict[str, Any]:
    print("\n[STAGE 1b · LEVEL 3 19D CONCORDE] Running LogCEI_DimScaled, IterDecay_Prior_LogCEI, MSCA_Unified_DimScaled (52 tasks x 3 seeds)...", flush=True)
    t0 = time.perf_counter()
    c_val = CONCORDE_V2_DIR / "validation"
    surr_path = c_val / "stage2_aero_boom_gp_16d.json"
    suite = json.loads((c_val / "tasks_172_concorde_v2.json").read_text(encoding="utf-8"))
    source_bank = json.loads((HERE / "runs" / "frozen" / "source_bank_concorde19d.json").read_text(encoding="utf-8"))
    ckpt_19d = str(HERE / "runs" / "frozen" / "msca_unified_concorde19d.pt")
    l3_u = json.loads((HERE / "validation" / "stage1_l3_concorde19d_unified.json").read_text(encoding="utf-8"))

    val_tds = suite["splits"]["Val_24"]
    test_tds = suite["splits"]["Test_ID_24"] + suite["splits"]["Test_OOD_16"] + suite["splits"]["Test_FastAdapt_12"]
    probe_ref_U = sample_l0_valid_sobol_19d(256, seed + 1111, dim=19)

    def _init_ref(td):
        sf = td.get("source_stats", {}).get("best_source_fuel_kg")
        return float(sf) if (sf or 0) > 1000.0 else 75000.0

    with ProcessPoolExecutor(max_workers=workers, initializer=_init_l3_worker, initargs=(str(surr_path),)) as pool:
        ref_map = {}
        for tid, rf in pool.map(_worker_l3_refine_ref, [(td, _init_ref(td), probe_ref_U) for td in (val_tds + test_tds)]):
            ref_map[tid] = rf

        # Strict Val_24 selection for IterDecay_Prior_LogCEI w_prior
        val_grid = []
        best_wp, best_vsc = 1.0, math.inf
        for wp in (0.5, 0.75, 1.0, 1.25):
            v_jobs = [(td, ref_map[td["task_id"]], "IterDecay_Prior_LogCEI", seed + 900 + vi, source_bank, wp, "") for vi, td in enumerate(val_tds)]
            v_eps = list(pool.map(_worker_l3_ep, v_jobs))
            v_sc = float(np.mean([e["penalized_gap_pct"] + 0.35 * e["b20_pen_gap_pct"] for e in v_eps]))
            val_grid.append(dict(w_prior=wp, val_score=round(v_sc, 4)))
            if v_sc < best_vsc:
                best_vsc, best_wp = v_sc, wp

        # Evaluate MSCA_Unified_DimScaled on Val_24 to check orthogonal GP gain honestly
        v_ds = list(pool.map(_worker_l3_ep, [(td, ref_map[td["task_id"]], "MSCA_Unified_DimScaled", seed + 900 + vi, source_bank, best_wp, ckpt_19d) for vi, td in enumerate(val_tds)]))
        val_ds_score = round(float(np.mean([e["penalized_gap_pct"] + 0.35 * e["b20_pen_gap_pct"] for e in v_ds])), 4)

        # Full 52 unseen tasks x 3 seeds (401, 402, 403) matching Stage 1.3!
        jobs = [
            (td, ref_map[td["task_id"]], arm, sd, source_bank, best_wp, ckpt_19d)
            for td in test_tds
            for sd in (401, 402, 403)
            for arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "MSCA_Unified_DimScaled")
        ]
        eps = list(pool.map(_worker_l3_ep, jobs))

    # Build summaries by split + paired Wilcoxon against MSCA_Unified & WarmStart_MSCA
    u_eps = [e for e in l3_u["new_episodes_compact"] if e["arm"] == "MSCA_Unified"]

    def _sum_l3(sp_filter=None, str_filter=None):
        sub = [
            e for e in eps
            if (sp_filter is None or e["split"] == sp_filter)
            and (str_filter is None or e["stratum"] == str_filter)
        ]
        u_sub = [
            e for e in u_eps
            if (sp_filter is None or e["split"] == sp_filter)
            and (str_filter is None or e["stratum"] == str_filter)
        ]
        u_tmeans = {}
        for tid in sorted({e["task_id"] for e in u_sub}):
            u_tmeans[tid] = float(np.mean([e["penalized_gap_pct"] for e in u_sub if e["task_id"] == tid]))

        arms_out, paired_out = {}, {}
        for arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "MSCA_Unified_DimScaled"):
            lst = [e for e in sub if e["arm"] == arm]
            tids = sorted({e["task_id"] for e in lst})
            tmeans = {tid: float(np.mean([e["penalized_gap_pct"] for e in lst if e["task_id"] == tid])) for tid in tids}
            pen = [e["penalized_gap_pct"] for e in lst]
            b20 = [e["b20_pen_gap_pct"] for e in lst]
            curves = [e["best_gap_curve"] for e in lst]
            pen_curve = [round(float(np.mean([c[s] if c[s] is not None else 65.0 for c in curves])), 3) for s in range(40)] if curves else None
            arms_out[arm] = dict(
                n_episodes=len(lst), n_tasks=len(tids),
                hit_rate=round(float(np.mean([1.0 if e["hit"] else 0.0 for e in lst])), 4),
                first_feas_pen_mean=round(float(np.mean([e["first_feas_pen"] for e in lst])), 2),
                b20_pen_gap_mean=round(float(np.mean(b20)), 3),
                b40_pen_gap_mean=round(float(np.mean(pen)), 3),
                b40_pen_gap_ci95=_bootstrap_ci(pen),
                mean_step_ms=round(float(np.mean([e["mean_step_ms"] for e in lst])), 2),
                pen_gap_curve=pen_curve,
            )
            common = sorted(set(u_tmeans) & set(tmeans))
            va = [u_tmeans[t] for t in common]
            vb = [tmeans[t] for t in common]
            w = sum(1 for x, y in zip(va, vb) if x < y - 1e-6)
            l = sum(1 for x, y in zip(va, vb) if x > y + 1e-6)
            paired_out[arm] = dict(
                n_tasks=len(common), win=w, tie=len(common) - w - l, loss=l,
                mean_diff_pct=round(float(np.mean(np.array(va) - np.array(vb))), 4),
                wilcoxon=_wilcoxon_p(va, vb),
            )
        return dict(arms=arms_out, paired_msca_unified_vs=paired_out)

    by_split = {
        "All_52": _sum_l3(),
        "Test_ID_24": _sum_l3(sp_filter="Test_ID_24"),
        "Test_OOD_16": _sum_l3(sp_filter="Test_OOD_16"),
        "Test_FastAdapt_12": _sum_l3(sp_filter="Test_FastAdapt_12"),
    }
    ood_by_ring = {r: _sum_l3(str_filter=r)["arms"] for r in ("OOD_A_LowMach", "OOD_B_HighMach", "OOD_C_LowBoom", "OOD_D_Corner")}
    fa_by_shift = {sh: _sum_l3(sp_filter="Test_FastAdapt_12", str_filter=sh)["arms"] for sh in ("hot_high", "tsfc_plus8", "cg_half_trim")}

    for sp_k in ("Test_ID_24", "Test_OOD_16", "Test_FastAdapt_12", "All_52"):
        print(f"  -- L3 19D {sp_k} --", flush=True)
        for arm in ("LogCEI_DimScaled", "IterDecay_Prior_LogCEI", "MSCA_Unified_DimScaled"):
            st = by_split[sp_k]["arms"][arm]
            pr = by_split[sp_k]["paired_msca_unified_vs"][arm]
            print(f"    {arm:24s} | hit={st['hit_rate']*100:5.1f}% | FF={st['first_feas_pen_mean']:4.2f} | B20={st['b20_pen_gap_mean']:6.2f}% | B40={st['b40_pen_gap_mean']:6.2f}% | MSCA_Uni vs: {pr['win']}W/{pr['loss']}L (p={pr['wilcoxon']['p_two']})", flush=True)
    print(f"  [L3 19D Val-24] MSCA_Unified_DimScaled val_score={val_ds_score} (vs default GP -9.4681) ({time.perf_counter()-t0:.1f}s)", flush=True)

    return dict(
        val_w_prior_grid=val_grid, best_w_prior=best_wp,
        val_msca_unified_dimscaled=val_ds_score,
        by_split=by_split, ood_by_ring=ood_by_ring, fast_adapt_by_shift=fa_by_shift,
        episodes_compact=[{k: v for k, v in e.items() if k != "best_gap_curve"} for e in eps],
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 1b: 2024-2026 Modern BO SOTA Baselines across all 3 levels")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    t0 = time.perf_counter()
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        l1_res = run_level1_stage1b(pool)
    l2_res = run_level2_stage1b(args.workers)
    l3_res = run_level3_stage1b(args.workers)

    val_dir = HERE / "validation"
    out_doc = dict(
        schema="msca_unified_stage1b_modern_2024_2026_v1",
        generated_at=gpa.now_iso(),
        total_wall_s=round(time.perf_counter() - t0, 2),
        level1_math_90tasks=l1_res,
        level2_subsonic17d=l2_res,
        level3_concorde19d=l3_res,
    )
    out_p = val_dir / "stage1b_modern_2024_2026_baselines.json"
    out_p.write_text(json.dumps(out_doc, indent=2), encoding="utf-8")

    # Merge compact summary into stage1_unified_offline_audit.json!
    audit_p = val_dir / "stage1_unified_offline_audit.json"
    if audit_p.is_file():
        audit = json.loads(audit_p.read_text(encoding="utf-8"))
        audit["stage1b_modern_2024_2026"] = dict(
            generated_at=out_doc["generated_at"],
            total_wall_s=out_doc["total_wall_s"],
            level1_math_90tasks={
                fam: {k: v for k, v in fd.items() if k != "episodes"}
                for fam, fd in l1_res.items()
            },
            level2_subsonic17d={k: v for k, v in l2_res.items() if k != "episodes"},
            level3_concorde19d={
                k: (
                    {sp: dict(arms={a: {kk: vv for kk, vv in ad.items() if kk != "pen_gap_curve"} for a, ad in sd["arms"].items()}, paired_msca_unified_vs=sd["paired_msca_unified_vs"]) for sp, sd in v.items()}
                    if k == "by_split" else v
                )
                for k, v in l3_res.items() if k != "episodes_compact"
            },
        )
        audit_p.write_text(json.dumps(audit, indent=2), encoding="utf-8")
        print(f"\n[STAGE 1b MERGED] Updated {audit_p}", flush=True)

    print(f"[STAGE 1b COMPLETE] Saved {out_p} ({out_doc['total_wall_s']}s)", flush=True)


if __name__ == "__main__":
    main()
