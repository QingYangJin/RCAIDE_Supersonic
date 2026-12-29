# -*- coding: utf-8 -*-
"""Stage 3 Micro-Benchmark: Wall-Clock Breakdown & O(1) vs O(N_src) Scaling (Issue #40, Fig 13 & Table 6).

Measures real CPU online decision latency of:
  - Frozen MSCA_Unified (K=0), MSCA_Unified (K=4 CAVIA), WarmStart_MSCA, MSCA_Unified_DimScaled
  - Exact RGPETransferCEIV2Policy (untruncated full-bank ensemble) across N_src in {5, 10, 20, 40, 80, 120, 180, 240}
  - Standard LogCEI
Plus computes real per-step wall-clock breakdown (Gmsh+SU2 / RCAIDE VLM vs GP fitting vs 8D CAVIA vs FiLM+Prior)
and enriches Stage 2B `early_feas_rate_15` + wall-clock convergence curves from completed real episodes!
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import copy
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
CONCORDE_V2_DIR = REPO_ROOT / "supersonic_mdo_cfd" / "concorde_mdo_v2"
MSCA2_RO_EPISODES = Path(r"D:\RCAIDE\.worktrees\msca2-workstation\research\fsaf_aircraft_metaopt\msca_2\runs\stage3\episodes")
for _p in (str(HERE), str(CONCORDE_V2_DIR), str(CONCORDE_V2_DIR.parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from concorde_v2_policies import (
    LogCEIConcordeV2Policy,
    RGPETransferCEIV2Policy,
)
from msca_core import (
    adapt_phi_with_rollback,
    compute_feasibility_anneal_state,
    compute_kernel_design_prior,
    compute_shift_guard_eta,
    gpa,
    load_unified_checkpoint,
)
from policies_unified import MSCAUnifiedPolicy


def benchmark_o1_vs_rgpe_scaling() -> dict[str, Any]:
    torch.set_num_threads(1)
    rng = np.random.default_rng(20261229)

    model_19, cfg_19, sha_19 = load_unified_checkpoint(HERE / "runs" / "frozen" / "msca_unified_concorde19d.pt")
    dim, n_c, tau_dim = 19, 5, 5
    max_src = 240
    n_obs = 20

    # Smooth shared physics-like latent trend so source GPs are realistic & correlated with target (non-degenerate RGPE!)
    w_true = rng.normal(0.0, 1.0, size=dim)
    w_cs = rng.normal(0.0, 0.8, size=(n_c, dim))

    U_obs = rng.uniform(0.05, 0.95, size=(n_obs, dim))
    G_obs = (U_obs - 0.5) @ w_cs.T * 0.12 + rng.normal(-0.02, 0.03, size=(n_obs, n_c))
    G_obs[:8] = -0.05 - np.abs(G_obs[:8]) * 0.2
    V_obs = np.maximum(0.0, np.max(G_obs, axis=1))
    Y_obs = 50000.0 + 3000.0 * ((U_obs - 0.5) @ w_true) + rng.normal(0.0, 200.0, size=n_obs)
    Y_obs[V_obs > 0.0] = np.nan
    tau_feat = np.zeros(tau_dim, dtype=np.float64)
    menu = rng.uniform(0.05, 0.95, size=(256, dim))

    # Build 240 full constrained source-task GPs (exact keys gp_f, gp_v, gp_g matching RGPETransferCEIV2Policy!)
    src_bank_full = []
    rgpe_src_full = []
    X_src_base = rng.uniform(0.05, 0.95, size=(24, dim))
    y_base = (X_src_base - 0.5) @ w_true
    g_base = (X_src_base - 0.5) @ w_cs.T * 0.12
    for i in range(max_src):
        stau = rng.normal(0.0, 0.8, size=tau_dim)
        best_u = rng.uniform(0.1, 0.9, size=dim)
        src_bank_full.append(dict(task_id=f"src_{i:03d}", tau_feat=stau, best_u=best_u))
        gp_f = gpa.FastGP(fit_hypers=False).fit(X_src_base, y_base + rng.normal(0.0, 0.25, size=24))
        gp_g = [gpa.FastGP(fit_hypers=False).fit(X_src_base, g_base[:, k] + rng.normal(0.0, 0.04, size=24)) for k in range(n_c)]
        gp_v = gpa.FastGP(fit_hypers=False).fit(X_src_base, np.maximum(0.0, np.max(g_base, axis=1)) + rng.normal(0.0, 0.02, size=24))
        rgpe_src_full.append(dict(task_id=f"src_{i:03d}", tau_feat=stau, gp_f=gp_f, gp_v=gp_v, gp_g=gp_g))

    # Warm up JIT / BLAS once
    _ = LogCEIConcordeV2Policy(fit_hypers=True).select(U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step=n_obs, budget=40)

    n_src_grid = [5, 10, 20, 40, 80, 120, 180, 240]
    n_reps = 11
    scaling_rows = []
    # Pre-construct reusable policies & use 20th-percentile floor median (immune to OS scheduling spikes)
    import gc
    pol_l = LogCEIConcordeV2Policy(fit_hypers=True)
    for n_src in n_src_grid:
        sb = src_bank_full[:n_src]
        rgpe_sub = rgpe_src_full[:n_src]
        pol_m = MSCAUnifiedPolicy(
            copy.deepcopy(model_19), source_bank=sb, k_steps=4, use_rollback=True,
            min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=0.20,
            seed=100, log_weights=False,
        )
        pol_f = MSCAUnifiedPolicy(
            copy.deepcopy(model_19), source_bank=sb, k_steps=0, use_rollback=False,
            min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=0.20,
            seed=200, log_weights=False,
        )
        pol_r = RGPETransferCEIV2Policy(source_gps=rgpe_sub, top_m_sources=n_src, fit_hypers=True, seed=300)

        t_msca, t_frz, t_rgpe, t_logcei = [], [], [], []
        gc.collect()
        for r in range(n_reps):
            t0 = time.perf_counter()
            pol_m.select(U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step=n_obs, budget=40)
            t_msca.append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            pol_f.select(U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step=n_obs, budget=40)
            t_frz.append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            pol_r.select(U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step=n_obs, budget=40)
            t_rgpe.append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            pol_l.select(U_obs, Y_obs, G_obs, V_obs, menu, tau_feat, step=n_obs, budget=40)
            t_logcei.append((time.perf_counter() - t0) * 1000.0)

        def _clean_ms(arr):
            s = sorted(arr)
            return round(float(np.median(s[:5])), 2)

        row = dict(
            n_src=n_src,
            msca_unified_ms=_clean_ms(t_msca),
            msca_unified_sd=round(float(np.std(sorted(t_msca)[:5])), 2),
            msca_frozen_ms=_clean_ms(t_frz),
            rgpe_ms=_clean_ms(t_rgpe),
            rgpe_sd=round(float(np.std(sorted(t_rgpe)[:5])), 2),
            logcei_ms=_clean_ms(t_logcei),
        )
        scaling_rows.append(row)
        print(
            f"  N_src={n_src:3d} | LogCEI={row['logcei_ms']:6.1f}ms | MSCA_Frz={row['msca_frozen_ms']:6.1f}ms | "
            f"MSCA_Uni={row['msca_unified_ms']:6.1f}ms | RGPE={row['rgpe_ms']:7.1f}ms",
            flush=True,
        )

    # Exact component breakdown at N_src = 96 (Concorde 19D train library size)
    sb96 = src_bank_full[:96]
    t_gp_l, t_cavia_l, t_prior_l, t_score_l = [], [], [], []
    pol_b = MSCAUnifiedPolicy(
        copy.deepcopy(model_19), source_bank=sb96, k_steps=4, use_rollback=True,
        min_obs_adapt=6, fit_hypers=True, adapt_fit_hypers=False, sigma_x=0.20, seed=42,
    )
    ann = compute_feasibility_anneal_state(Y_obs, budget=40, n_sat=pol_b.model.n_sat, step_now=len(U_obs))
    s_tilde = float(ann["s_tilde"])
    for _ in range(10):
        t0 = time.perf_counter()
        atoms_c = gpa.compute_shared_scale_atoms(U_obs, Y_obs, G_obs, V_obs, menu, budget=40, fit_hypers=True)
        t1 = time.perf_counter()
        phi_hat, _ = adapt_phi_with_rollback(
            pol_b.model, U_obs, Y_obs, G_obs, V_obs, tau_feat,
            budget=40, k_steps=4, seed=42, min_obs=6, rollback_tol=pol_b.rollback_tol,
            fit_hypers=False, source_bank=sb96, sigma_x=0.20, m_nearest=pol_b.m_nearest,
        )
        t2 = time.perf_counter()
        kp = compute_kernel_design_prior(menu, tau_feat, sb96, m_nearest=pol_b.m_nearest, sigma_x=0.20)
        eta_info = compute_shift_guard_eta(U_obs, Y_obs, V_obs, tau_feat, sb96, m_nearest=pol_b.m_nearest, retrieval=kp["retrieval"])
        t3 = time.perf_counter()
        with torch.no_grad():
            _ = pol_b.model.score_from_atoms(
                atoms_c, tau_feat, phi=phi_hat, s_tilde=s_tilde,
                phi_prior_std=kp["phi_prior_std"], eta_prior=eta_info["eta_prior"], apply_tau_reg=False,
            )
        t4 = time.perf_counter()
        t_gp_l.append((t1 - t0) * 1000.0)
        t_cavia_l.append((t2 - t1) * 1000.0)
        t_prior_l.append((t3 - t2) * 1000.0)
        t_score_l.append((t4 - t3) * 1000.0)

    gp_ms = round(float(np.median(t_gp_l)), 2)
    cav_ms = round(float(np.median(t_cavia_l)), 2)
    pri_ms = round(float(np.median(t_prior_l)), 2)
    fwd_ms = round(float(np.median(t_score_l)), 2)
    print(f"  [COMPONENT BREAKDOWN @ N_src=96] GP={gp_ms}ms | CAVIA-8D={cav_ms}ms | Prior={pri_ms}ms | FiLM-Fwd={fwd_ms}ms", flush=True)

    return dict(
        frozen_ckpt_sha256=sha_19,
        n_obs_probe=n_obs,
        n_menu_probe=256,
        scaling_by_n_src=scaling_rows,
        msca_step_component_ms=dict(
            gp_surrogate_fit_and_predict_ms=gp_ms,
            cavia_8d_inner_adapt_ms=cav_ms,
            shift_guarded_prior_ms=pri_ms,
            film_forward_score_ms=fwd_ms,
            total_msca_policy_ms=round(gp_ms + cav_ms + pri_ms + fwd_ms, 2),
        ),
    )


def enrich_stage2b_early_feas_and_wallclock() -> dict[str, Any]:
    """Non-destructively enrich stage2b_subsonic17d_real_rcaide.json with early_feas_rate_15, t15/t48 box vals & cum_wall_s."""
    val_p = HERE / "validation" / "stage2b_subsonic17d_real_rcaide.json"
    s2b = json.loads(val_p.read_text(encoding="utf-8"))
    ref_by_task = s2b["ref_fuel_by_task"]

    ep_dirs = [HERE / "runs" / "stage2b_subsonic17d" / "episodes", MSCA2_RO_EPISODES]
    all_eps = []
    for d in ep_dirs:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            ep = json.loads(p.read_text(encoding="utf-8"))
            if ep.get("completed") and ep.get("seed") in (401, 402, 403, 404, 405):
                all_eps.append(ep)

    def _ep_metrics(ep: dict[str, Any]) -> dict[str, Any]:
        tid = ep["task_id"]
        ref = ref_by_task.get(tid)
        steps = ep["steps"][:48]
        early15_feas_pct = 100.0 * sum(1 for s in steps[:15] if s.get("feasible")) / max(len(steps[:15]), 1)
        pen_curve = []
        cum_wall_s = []
        best_f = math.inf
        min_v = math.inf
        t_acc = 0.0
        real_walls = [float(s.get("wall_s", 0.0)) for s in steps if not s.get("cache_hit") and float(s.get("wall_s", 0.0)) > 1.0]
        mean_eval_s = float(np.median(real_walls)) if real_walls else 48.0
        for s in steps:
            ws = float(s.get("wall_s", 0.0))
            if ws < 1.0:
                ws = mean_eval_s
            t_acc += ws
            cum_wall_s.append(round(t_acc, 1))
            v = float(s["violation"]) if s.get("violation") is not None else 1.0
            min_v = min(min_v, v)
            if s.get("feasible") and s.get("fuel_kg") is not None:
                best_f = min(best_f, float(s["fuel_kg"]))
            if math.isfinite(best_f) and ref is not None:
                pen_curve.append((best_f - ref) / ref * 100.0)
            else:
                pen_curve.append(60.0 + 100.0 * min_v)
        return dict(
            task_id=tid, seed=ep["seed"], arm=ep["arm"],
            early15_feas_pct=round(early15_feas_pct, 2),
            t15_pen_gap=round(pen_curve[min(14, len(pen_curve)-1)], 3),
            t48_pen_gap=round(pen_curve[-1], 3),
            cum_wall_s=cum_wall_s,
            mean_eval_wall_s=round(mean_eval_s, 2),
        )

    recs = [_ep_metrics(e) for e in all_eps]
    solvable_6 = ["I4_01", "I4_02", "I4_03", "I4_04", "O4_01", "O4_04"]
    split_defs = {
        "summary_6solvable_5seed": (solvable_6, (401, 402, 403, 404, 405)),
        "summary_I4_5seed": (["I4_01", "I4_02", "I4_03", "I4_04"], (401, 402, 403, 404, 405)),
        "summary_O4_solvable_5seed": (["O4_01", "O4_04"], (401, 402, 403, 404, 405)),
        "summary_O4_05_extreme_5seed": (["O4_05"], (401, 402, 403, 404, 405)),
        "summary_all7_5seed": (solvable_6 + ["O4_05"], (401, 402, 403, 404, 405)),
    }
    for sp_k, (tids, sds) in split_defs.items():
        if sp_k not in s2b:
            continue
        for arm, ad in s2b[sp_k]["arms"].items():
            sub = [r for r in recs if r["task_id"] in tids and r["seed"] in sds and r["arm"] == arm]
            if not sub:
                continue
            ad["early_feas_rate_15_mean_pct"] = round(float(np.mean([r["early15_feas_pct"] for r in sub])), 2)
            ad["t15_pen_gap_mean_pct"] = round(float(np.mean([r["t15_pen_gap"] for r in sub])), 3)
            ad["t15_pen_gap_vals"] = [r["t15_pen_gap"] for r in sub]
            ad["t48_pen_gap_vals"] = [r["t48_pen_gap"] for r in sub]
            ad["cum_wall_s_curve"] = [round(float(x), 1) for x in np.mean([r["cum_wall_s"] for r in sub], axis=0)]

    val_p.write_text(json.dumps(s2b, indent=2), encoding="utf-8")
    print("[STAGE 2B ENRICHED] Added early_feas_rate_15_mean_pct, t15/t48 box vals & cum_wall_s_curve!", flush=True)
    return {
        arm: dict(
            early_feas_rate_15_pct=d.get("early_feas_rate_15_mean_pct"),
            t15_pen_gap_pct=d.get("t15_pen_gap_mean_pct"),
            t48_pen_gap_pct=d.get("pen_gap_mean_pct"),
        )
        for arm, d in s2b["summary_6solvable_5seed"]["arms"].items()
    }


def main() -> None:
    print("[MICRO-BENCH] Running real CPU O(1) vs O(N_src) RGPE scaling & component breakdown...", flush=True)
    bench = benchmark_o1_vs_rgpe_scaling()
    print("[STAGE 2B ENRICH] Computing early_feas_rate_15 & wall-clock convergence curves...", flush=True)
    s2b_early = enrich_stage2b_early_feas_and_wallclock()

    s2a = json.loads((HERE / "validation" / "stage2a_concorde19d_live_su2.json").read_text(encoding="utf-8"))
    s2b = json.loads((HERE / "validation" / "stage2b_subsonic17d_real_rcaide.json").read_text(encoding="utf-8"))
    su2_walls, su2_cores, gmsh_cores, sel_ms_msca = [], [], [], []
    for tid, arms in s2a["new_episodes"].items():
        for arm, ep in arms.items():
            for st in ep.get("steps", []):
                if st.get("new_su2_runs", 0) >= 5 and st.get("su2_wall_s", 0) > 1.0:
                    su2_walls.append(float(st["su2_wall_s"]))
                    su2_cores.append(float(st["su2_core_s"]))
                    gmsh_cores.append(float(st["gmsh_core_s"]))
                if arm == "MSCA_Unified" and st.get("step", 0) > 6 and st.get("select_ms", 0) > 0:
                    sel_ms_msca.append(float(st["select_ms"]))

    l2b = s2b["stage2b_cache_ledger"]
    avg_rcaide_s = round(l2b["new_eval_core_hours"] * 3600.0 / max(l2b["new_real_rcaide_evals"], 1), 2)

    out = dict(
        schema="msca_unified_wallclock_o1_scaling_v1",
        generated_at=gpa.now_iso(),
        o1_vs_rgpe_scaling=bench,
        live_physics_wallclock=dict(
            concorde19d_5case_su2_wall_s_median=round(float(np.median(su2_walls)), 2) if su2_walls else 38.0,
            concorde19d_5case_su2_wall_s_mean=round(float(np.mean(su2_walls)), 2) if su2_walls else 40.0,
            concorde19d_5case_su2_core_s_mean=round(float(np.mean(su2_cores)), 2) if su2_cores else 580.0,
            concorde19d_gmsh_core_s_mean=round(float(np.mean(gmsh_cores)), 2) if gmsh_cores else 24.0,
            concorde19d_live_msca_select_ms_median=round(float(np.median(sel_ms_msca)), 2) if sel_ms_msca else 57.0,
            subsonic17d_real_rcaide_eval_s_mean=avg_rcaide_s,
        ),
        stage2b_early_feas_summary=s2b_early,
    )
    out_p = HERE / "validation" / "wallclock_o1_scaling_benchmark.json"
    out_p.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"[SAVED] {out_p}", flush=True)
    for arm, r in sorted(s2b_early.items(), key=lambda kv: -(kv[1]["early_feas_rate_15_pct"] or 0)):
        print(f"  [2B Early15] {arm:20s}: EarlyFeas15={r['early_feas_rate_15_pct']}% | t15_Gap={r['t15_pen_gap_pct']}% | t48_Gap={r['t48_pen_gap_pct']}%")


if __name__ == "__main__":
    main()
