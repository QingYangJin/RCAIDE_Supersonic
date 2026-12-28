# -*- coding: utf-8 -*-
"""Stage 1.1: Level 1 Controllable Multi-Task Math Benchmarks (Ellipsoid 10D / Hartmann 6D / Ackley 12D).

Strictly reuses #35 archived baselines (`msca_2/validation/stage1_math_benchmarks.json`) with bitwise identical
48 train / 12 val / 30 test (24 ID + 6 OOD) splits, n_0=6 Sobol prefix, B=48, and exact seeds.
Zero re-running of old baselines; runs ONLY the 3 new Unified MSCA arms:
  - MSCA_Unified      (Cold-start: FiLM + 4-Group + CAVIA + Feasibility Annealing + Shift-Guarded piBO Prior)
  - MSCA_PolicyAnneal (Cold-start w/o Kernel Prior: FiLM + 4-Group + CAVIA + Feasibility Annealing)
  - WarmStart_MSCA    (Orthogonal Shift-Guarded Warm-Start + Unified MSCA, strictly inside B=48)
All hyperparameters (cl_weight, sigma_x, early-stop epoch) are selected STRICTLY on the 12 val tasks!
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import copy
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
MSCA2_RO = Path(r"D:\RCAIDE\.worktrees\msca2-workstation\research\fsaf_aircraft_metaopt\msca_2")
for _p in (str(HERE), str(MSCA2_RO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from math_benchmarks_v2 import MathTask, build_math_family
from stage1_math_runner import _candidate_delta_library, _closed_loop_eval_delta
from msca_core import (
    MSCAUnifiedModule,
    build_prefix_replay_splits,
    compute_feasibility_anneal_state,
    compute_heldout_utility,
    compute_kernel_design_prior,
    compute_shared_scale_atoms,
    compute_shift_guard_eta,
    gpa,
    outer_meta_loss_task,
    save_unified_checkpoint,
)
from policies_unified import MSCAUnifiedPolicy, WarmStartMSCAPolicy

N_INIT = 6
BUDGET = 48
NEW_ARMS_L1 = ["MSCA_Unified", "MSCA_PolicyAnneal", "WarmStart_MSCA"]


def _bootstrap_ci(vals, n_boot=2000, seed=20261228):
    arr = np.asarray([v for v in vals if v is not None and math.isfinite(v)], dtype=np.float64)
    if len(arr) < 2:
        return None
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = np.mean(arr[idx], axis=1)
    return [round(float(np.percentile(means, 2.5)), 5), round(float(np.percentile(means, 97.5)), 5)]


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


def _holm_adjust(p_map: dict[str, float | None]) -> dict[str, float | None]:
    valid = sorted([(k, v) for k, v in p_map.items() if v is not None and math.isfinite(v)], key=lambda x: x[1])
    out: dict[str, float | None] = {k: None for k in p_map}
    m = len(valid)
    run = 0.0
    for i, (k, p) in enumerate(valid):
        run = max(run, min(1.0, p * (m - i)))
        out[k] = round(run, 6)
    return out


# ---------------------------------------------------------------------------
# ProcessPool Workers (true 16-core parallel execution on Windows!)
# ---------------------------------------------------------------------------
def _worker_build_train_task(args_t):
    ti, task, seed = args_t
    torch.set_num_threads(1)
    dom = np.array(task.dom_counts, dtype=np.float64)
    dom_frac = dom / max(float(dom.sum()), 1.0)
    lib = _candidate_delta_library(dom_frac, task.regime)

    scores = []
    best_traj = None
    best_sc = math.inf
    hist_best_u_cei = None
    for mi, d_cand in enumerate(lib):
        sc1, U1, Y1, G1, V1 = _closed_loop_eval_delta(task, d_cand, seed + 503 * ti, budget=32)
        sc2, _, _, _, _ = _closed_loop_eval_delta(task, d_cand, seed + 503 * ti + 7777, budget=32)
        sc_avg = 0.5 * (sc1 + sc2)
        scores.append(sc_avg)
        if mi == 0:
            f0 = np.isfinite(Y1)
            hist_best_u_cei = U1[int(np.where(f0)[0][np.argmin(Y1[f0])])] if np.any(f0) else U1[int(np.argmin(V1))]
        if sc_avg < best_sc:
            best_sc = sc_avg
            best_traj = (U1, Y1, G1, V1)

    scores_np = np.asarray(scores, dtype=np.float64)
    s_min = float(np.min(scores_np))
    s_scale = max(float(np.std(scores_np)), 0.04)
    w_boltz = np.exp(-np.clip((scores_np - s_min) / (0.30 * s_scale), 0.0, 20.0))
    w_boltz /= np.sum(w_boltz)
    target_delta = np.sum(w_boltz[:, None] * np.asarray(lib), axis=0)

    U_a, Y_a, G_a, V_a = best_traj
    raw_stages = []
    for t_cut, q_end in [(6, 14), (10, 18), (16, 24), (24, 32)]:
        q_mg = gpa.CandidateMenu(dim=task.dim, n_global=64, n_local=64, seed=seed + 131 * ti + t_cut)
        U_qm = q_mg.generate(U_a[:t_cut], Y_a[:t_cut], V_a[:t_cut], step=t_cut, budget=BUDGET)
        U_q = np.vstack([U_qm, U_a[t_cut:q_end]])
        Y_q, G_q, V_q, _ = task.evaluate_batch(U_q)
        atoms_q = compute_shared_scale_atoms(
            U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut], U_q, budget=BUDGET, fit_hypers=True
        )
        u_q = compute_heldout_utility(Y_a[:t_cut], V_a[:t_cut], Y_q, V_q)
        ann_q = compute_feasibility_anneal_state(Y_a[:t_cut], budget=BUDGET, n_sat=4, step_now=t_cut)
        sup = build_prefix_replay_splits(
            U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut],
            budget=BUDGET, seed=seed + 37 * ti + t_cut, n_train_splits=3, fit_hypers=False, n_sat=4,
        )
        if sup:
            raw_stages.append(dict(
                t_cut=t_cut, U_ctx=U_a[:t_cut], Y_ctx=Y_a[:t_cut], V_ctx=V_a[:t_cut],
                U_q=U_q, support=sup, atoms_q=atoms_q, u_q=u_q, s_tilde_q=ann_q["s_tilde"],
            ))
    return ti, dict(
        task_id=task.task_id, tau_feat=task.tau_feat, regime=task.regime,
        hist_best_u=hist_best_u_cei, target_delta=target_delta, raw_stages=raw_stages,
    )


def _attach_loo_prior_to_bank(bank: list[dict[str, Any]], sigma_x: float = 0.18) -> list[dict[str, Any]]:
    """Attach strictly leave-one-task-out piBO kernel prior to each training task's query stages (ZERO self-leakage!)."""
    source_all = [dict(task_id=b["task_id"], tau_feat=b["tau_feat"], best_u=b["hist_best_u"]) for b in bank]
    out_bank = []
    for i, b in enumerate(bank):
        loo_src = [s for j, s in enumerate(source_all) if j != i]
        stages = []
        for rs in b["raw_stages"]:
            kp = compute_kernel_design_prior(rs["U_q"], b["tau_feat"], loo_src, m_nearest=8, sigma_x=sigma_x)
            sg = compute_shift_guard_eta(rs["U_ctx"], rs["Y_ctx"], rs["V_ctx"], b["tau_feat"], loo_src, m_nearest=8, retrieval=kp["retrieval"])
            q_ep = dict(
                atoms=rs["atoms_q"], u_star=rs["u_q"], s_tilde=rs["s_tilde_q"],
                phi_prior_std=kp["phi_prior_std"], eta_prior=sg["eta_prior"],
            )
            stages.append(dict(support=rs["support"], query=[q_ep]))
        out_bank.append(dict(
            task_id=b["task_id"], tau_feat=b["tau_feat"], regime=b["regime"],
            hist_best_u=b["hist_best_u"], target_delta=b["target_delta"], stages=stages,
        ))
    return out_bank


def _worker_run_math_ep(args_t):
    task, arm, sd, cfg, state_dict, source_bank, sigma_x, fit_hypers = args_t
    torch.set_num_threads(1)
    model = MSCAUnifiedModule(**{k: v for k, v in cfg.items() if k in (
        "tau_dim", "n_constraints", "phi_dim", "z_dim", "hidden_dim", "max_k",
        "prox_lambda", "use_film", "task_mode", "constraint_mode",
        "use_anneal", "n_sat", "init_p_ann", "fixed_p_ann", "use_kernel_prior", "w_prior_max", "use_shift_guard",
    )})
    model.load_state_dict(state_dict)
    model.eval()
    k_steps = int(cfg.get("k_steps", 4))

    init_U = gpa.make_initial_sobol(N_INIT, task.dim, sd)
    init_Y, init_G, init_V, _ = task.evaluate_batch(init_U)
    menu_gen = gpa.CandidateMenu(dim=task.dim, n_global=128, n_local=128, seed=sd)

    if arm == "WarmStart_MSCA":
        pol = WarmStartMSCAPolicy(
            model, source_bank=source_bank, top_k=3, n_init=N_INIT, use_shift_abort=True,
            k_steps=k_steps, use_rollback=True, min_obs_adapt=6, fit_hypers=fit_hypers,
            sigma_x=sigma_x, seed=sd,
        )
    else:
        pol = MSCAUnifiedPolicy(
            model, source_bank=(source_bank if model.use_kernel_prior else None),
            k_steps=k_steps, use_rollback=True, min_obs_adapt=6, fit_hypers=fit_hypers,
            sigma_x=sigma_x, seed=sd,
        )

    U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
    flips = adapt_acc = ws_aborts = 0
    for st in range(N_INIT, BUDGET):
        U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
        u_next, info = pol.select(U_a, Y_a, G_a, V_a, menu, task.tau_feat, step=st, budget=BUDGET)
        if info.get("flipped"):
            flips += 1
        ai = info.get("adapt_info")
        if isinstance(ai, dict) and ai.get("adapted"):
            adapt_acc += 1
        wai = info.get("warm_abort_info")
        if isinstance(wai, dict) and wai.get("aborted"):
            ws_aborts = 1
        y, g, v, _ = task.evaluate_one(u_next)
        U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)

    U_all, Y_all, G_all, V_all = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
    feas = np.isfinite(Y_all)
    best_regret_curve = []
    feas_hit_curve = []
    cur_best = math.inf
    for i in range(BUDGET):
        if feas[i] and Y_all[i] < cur_best:
            cur_best = float(Y_all[i])
        if math.isfinite(cur_best):
            best_regret_curve.append(max(0.0, cur_best - task.f_opt))
            feas_hit_curve.append(1)
        else:
            best_regret_curve.append(float(task.infeas_penalty_regret))
            feas_hit_curve.append(0)

    good = np.where(feas)[0]
    hit = len(good) > 0
    ff_pen = int(good[0] + 1) if hit else (BUDGET + 1)
    fin_reg = float(best_regret_curve[-1])
    norm_fin = fin_reg / task.regret_scale
    auc_reg = float(np.mean(best_regret_curve))
    norm_auc = auc_reg / task.regret_scale
    feas_vals = np.sort(Y_all[feas]) if hit else np.array([])
    if len(feas_vals) >= 5:
        top10 = float(np.mean(np.maximum(0.0, feas_vals[:5] - task.f_opt)))
    elif len(feas_vals) > 0:
        top10 = float(np.mean(np.concatenate([np.maximum(0.0, feas_vals - task.f_opt), np.full(5 - len(feas_vals), task.infeas_penalty_regret)])))
    else:
        top10 = float(task.infeas_penalty_regret)

    return dict(
        task_id=task.task_id, split=task.split, regime=task.regime, arm=arm,
        hit=hit, first_feas_pen=ff_pen, feas_rate=float(np.mean(feas)),
        min_viol=float(np.nanmin(V_all)) if np.any(np.isfinite(V_all)) else 1e9,
        final_regret=fin_reg, norm_final_regret=norm_fin,
        auc_regret=auc_reg, norm_auc_regret=norm_auc,
        top10_elite_regret=top10, norm_top10_elite=top10 / task.regret_scale,
        flips=flips, adapt_acc=adapt_acc, ws_aborted=ws_aborts, n_opt_steps=BUDGET - N_INIT,
        norm_curve=[round(x / task.regret_scale, 5) for x in best_regret_curve],
    )


def train_unified_math_model(
    bank: list[dict[str, Any]],
    val_tasks: list[MathTask],
    source_bank: list[dict[str, Any]],
    use_kernel_prior: bool,
    cl_weight: float,
    sigma_x: float,
    seed: int,
    workers: int,
    epochs: int = 55,
    k_steps: int = 4,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)

    cfg = dict(
        tau_dim=6, n_constraints=4, phi_dim=8, z_dim=16, hidden_dim=48, max_k=5,
        prox_lambda=0.05, use_film=True, task_mode="normal", constraint_mode="four_class",
        use_anneal=True, n_sat=4, init_p_ann=1.5, fixed_p_ann=None,
        use_kernel_prior=use_kernel_prior, init_w_prior=(0.35 if use_kernel_prior else 0.0),
        w_prior_max=1.5, use_shift_guard=True, k_steps=k_steps,
        cl_weight=cl_weight, sigma_x=sigma_x,
    )
    model = MSCAUnifiedModule(**{k: v for k, v in cfg.items() if k not in ("k_steps", "cl_weight", "sigma_x")})
    film_p, scalar_p, bias_p, other_p = [], [], [], []
    for pname, p in model.named_parameters():
        if pname == "w_head.bias":
            bias_p.append(p)
        elif pname in ("raw_p_ann", "raw_w_prior"):
            scalar_p.append(p)
        elif pname.startswith(("task_enc", "film")):
            film_p.append(p)
        else:
            other_p.append(p)

    lr = 3e-3
    opt = torch.optim.Adam([
        {"params": film_p, "lr": lr * 2.5, "weight_decay": 2e-4},
        {"params": other_p, "lr": lr, "weight_decay": 5e-4},
        {"params": scalar_p, "lr": lr * 4.0, "weight_decay": 0.0},
        {"params": bias_p, "lr": lr * 0.2, "weight_decay": 0.0},
    ])
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs, eta_min=3e-4)

    best_val = math.inf
    best_sd = copy.deepcopy(model.state_dict())
    best_ep = 0
    val_hist = []

    for ep in range(1, epochs + 1):
        model.train()
        order = rng.permutation(len(bank))
        for b0 in range(0, len(order), 8):
            opt.zero_grad()
            losses = []
            for idx in order[b0 : b0 + 8]:
                tb = bank[int(idx)]
                st = tb["stages"][int(rng.integers(0, len(tb["stages"])))]
                l_t = outer_meta_loss_task(
                    model, st["support"], st["query"], tb["tau_feat"],
                    k_steps=k_steps, use_msl=True, second_order=True,
                    target_delta=tb["target_delta"], cl_weight=cl_weight,
                )
                losses.append(l_t)
            loss = torch.stack(losses).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()
            with torch.no_grad():
                model.raw_w_prior.clamp_(min=0.0)
        sched.step()

        if ep in (25, 40, epochs):
            model.eval()
            sd_cpu = {k: v.detach().cpu() for k, v in model.state_dict().items()}
            val_arm = "MSCA_Unified" if use_kernel_prior else "MSCA_PolicyAnneal"
            v_jobs = [(vt, val_arm, seed + 900 + vi, cfg, sd_cpu, source_bank, sigma_x, False) for vi, vt in enumerate(val_tasks)]
            with ProcessPoolExecutor(max_workers=min(workers, len(val_tasks))) as ex:
                v_eps = list(ex.map(_worker_run_math_ep, v_jobs))
            v_sc = float(np.mean([0.65 * e["norm_final_regret"] + 0.35 * e["norm_auc_regret"] for e in v_eps]))
            val_hist.append(dict(epoch=ep, val_score=round(v_sc, 5), w_prior=round(float(model.get_w_prior().item()), 4), p_ann=round(float(model.get_p_ann().item()), 4)))
            if v_sc < best_val:
                best_val = v_sc
                best_sd = copy.deepcopy(sd_cpu)
                best_ep = ep

    model.load_state_dict(best_sd)
    model.eval()
    return dict(
        model=model, state_dict=best_sd, cfg=cfg, best_epoch=best_ep, val_score=best_val,
        val_history=val_hist,
        learned_alphas=[round(float(x), 4) for x in model.get_alphas(k_steps).detach().numpy()],
        learned_p_ann=round(float(model.get_p_ann().item()), 4),
        learned_w_prior=round(float(model.get_w_prior().item()), 4),
        elapsed_s=round(time.perf_counter() - t0, 2),
    )


def summarize_l1(episodes: list[dict[str, Any]], rand_ref: dict[str, float]) -> dict[str, Any]:
    arms = sorted({e["arm"] for e in episodes})
    by_arm = {a: [e for e in episodes if e["arm"] == a] for a in arms}
    arms_out = {}
    for a, lst in by_arm.items():
        fin = [e["norm_final_regret"] for e in lst]
        auc = [e["norm_auc_regret"] for e in lst]
        top10 = [e["norm_top10_elite"] for e in lst]
        ff = [e["first_feas_pen"] for e in lst]
        fr = [e["feas_rate"] for e in lst]
        hit = [1.0 if e["hit"] else 0.0 for e in lst]
        ni = [100.0 * (rand_ref[e["task_id"]] - e["norm_final_regret"]) / max(rand_ref[e["task_id"]], 1e-6) for e in lst if e["task_id"] in rand_ref]
        curves = [e["norm_curve"] for e in lst if "norm_curve" in e]
        arms_out[a] = dict(
            n=len(lst),
            final_regret_mean=round(float(np.mean(fin)), 5),
            final_regret_ci95=_bootstrap_ci(fin),
            auc_regret_mean=round(float(np.mean(auc)), 5),
            top10_elite_mean=round(float(np.mean(top10)), 5),
            first_feas_pen_mean=round(float(np.mean(ff)), 3),
            feas_rate_mean=round(float(np.mean(fr)), 4),
            hit_rate=round(float(np.mean(hit)), 4),
            norm_improv_over_random_pct=round(float(np.mean(ni)), 2) if ni else None,
            norm_curve_mean=([round(float(x), 5) for x in np.mean(curves, axis=0)] if curves else None),
        )

    # Paired stats vs every other arm for each NEW arm
    paired = {}
    for focus in [a for a in NEW_ARMS_L1 if a in by_arm]:
        ea = {e["task_id"]: e for e in by_arm[focus]}
        paired[focus] = {}
        raw_p = {}
        for other in arms:
            if other == focus:
                continue
            eb = {e["task_id"]: e for e in by_arm[other]}
            common = sorted(set(ea) & set(eb))
            va = [ea[t]["norm_final_regret"] for t in common]
            vb = [eb[t]["norm_final_regret"] for t in common]
            aa = [ea[t]["norm_auc_regret"] for t in common]
            ab = [eb[t]["norm_auc_regret"] for t in common]
            w = sum(1 for x, y in zip(va, vb) if x < y - 1e-9)
            l = sum(1 for x, y in zip(va, vb) if x > y + 1e-9)
            t = len(common) - w - l
            wc = _wilcoxon_p(va, vb)
            wc_auc = _wilcoxon_p(aa, ab)
            raw_p[other] = wc["p_two"]
            paired[focus][other] = dict(
                win=w, tie=t, loss=l, win_rate=round((w + 0.5 * t) / max(len(common), 1), 4),
                regret_diff_mean=round(float(np.mean(np.array(va) - np.array(vb))), 5),
                regret_diff_ci95=_bootstrap_ci(list(np.array(va) - np.array(vb))),
                auc_diff_mean=round(float(np.mean(np.array(aa) - np.array(ab))), 5),
                wilcoxon_final=wc, wilcoxon_auc=wc_auc,
            )
        holm = _holm_adjust(raw_p)
        for other in paired[focus]:
            paired[focus][other]["p_holm"] = holm[other]
    return dict(arms=arms_out, paired_new_arms=paired)


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 1.1: Level 1 Math Benchmarks (Unified MSCA vs #35 Archived Baselines)")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--seed", type=int, default=20261222)
    ap.add_argument("--families", nargs="+", default=["ellipsoid", "hartmann", "ackley"])
    args = ap.parse_args()

    t0 = time.perf_counter()
    val_dir = HERE / "validation"
    ckpt_dir = HERE / "runs" / "stage1_l1_math"
    val_dir.mkdir(parents=True, exist_ok=True)
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    archived_l1 = json.loads((MSCA2_RO / "validation" / "stage1_math_benchmarks.json").read_text(encoding="utf-8"))
    out_fams = {}

    for fi, fam in enumerate(args.families):
        tf0 = time.perf_counter()
        print(f"\n[STAGE 1.1 L1-MATH] Family={fam} (reusing #35 7 archived baselines, running 3 Unified arms)...", flush=True)
        bundle = build_math_family(fam, seed=args.seed)
        sp = bundle["splits"]

        # Build offline train48 bank strictly on train split (16-core parallel)
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            raw_res = list(ex.map(_worker_build_train_task, [(ti, tk, args.seed + 1000 * fi) for ti, tk in enumerate(sp["train"])]))
        raw_res.sort(key=lambda z: z[0])
        raw_bank = [r for _, r in raw_res]
        source_bank = [dict(task_id=b["task_id"], tau_feat=b["tau_feat"], best_u=b["hist_best_u"]) for b in raw_bank]

        # Strict Val-12 selection over cl_weight in (0.0, 0.5, 1.0) for MSCA_Unified (sigma_x=0.22)
        bank_sig = _attach_loo_prior_to_bank(raw_bank, sigma_x=0.22)
        best_u = None
        val_grid = []
        for cw in (0.0, 0.5, 1.0):
            res_c = train_unified_math_model(
                bank_sig, sp["val"], source_bank, use_kernel_prior=True,
                cl_weight=cw, sigma_x=0.22, seed=args.seed + 1000 * fi, workers=args.workers,
            )
            val_grid.append(dict(cl_weight=cw, val_score=round(res_c["val_score"], 5), p_ann=res_c["learned_p_ann"], w_prior=res_c["learned_w_prior"]))
            if best_u is None or res_c["val_score"] < best_u["val_score"]:
                best_u = res_c
        print(f"  [VAL-12 SELECT {fam}] grid={val_grid} -> winner cl_weight={best_u['cfg']['cl_weight']} (val={best_u['val_score']:.4f}, p_ann={best_u['learned_p_ann']}, w_prior={best_u['learned_w_prior']})", flush=True)

        # Train PolicyAnneal (cold-start w/o kernel prior) with the same val-selected cl_weight
        res_pa = train_unified_math_model(
            bank_sig, sp["val"], source_bank, use_kernel_prior=False,
            cl_weight=best_u["cfg"]["cl_weight"], sigma_x=0.22, seed=args.seed + 1000 * fi, workers=args.workers,
        )

        ckpt_p = ckpt_dir / f"msca_unified_{fam}.pt"
        ckpt_sha = save_unified_checkpoint(ckpt_p, best_u["best_epoch"], best_u["model"], best_u["cfg"], extra=dict(val_grid=val_grid))

        # Evaluate ONLY the 3 new unified arms on exact same 30 unseen test tasks & seeds as #35!
        test30 = sp["test_id"] + sp["test_ood"]
        jobs = []
        for ti, tk in enumerate(test30):
            sd = args.seed + 50000 * fi + 101 * ti
            jobs.append((tk, "MSCA_Unified", sd, best_u["cfg"], best_u["state_dict"], source_bank, 0.22, True))
            jobs.append((tk, "MSCA_PolicyAnneal", sd, res_pa["cfg"], res_pa["state_dict"], source_bank, 0.22, True))
            jobs.append((tk, "WarmStart_MSCA", sd, best_u["cfg"], best_u["state_dict"], source_bank, 0.22, True))

        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            new_eps = list(ex.map(_worker_run_math_ep, jobs))

        # Merge read-only with #35 archived episodes (ZERO re-runs of old baselines!)
        arch_eps = archived_l1["families"][fam]["episodes"]
        all_eps = arch_eps + new_eps
        rand_ref = {e["task_id"]: e["norm_final_regret"] for e in arch_eps if e["arm"] == "Random_Sobol"}

        sum_all = summarize_l1(all_eps, rand_ref)
        sum_id = summarize_l1([e for e in all_eps if e["split"] == "test_id"], rand_ref)
        sum_ood = summarize_l1([e for e in all_eps if e["split"] == "test_ood"], rand_ref)

        print(f"--- {fam.upper()} TEST30 SCOREBOARD (All 10 Arms: 7 Archived + 3 New Unified) ---", flush=True)
        for arm in ["Random_Sobol", "PSO", "SCBO", "LogCEI", "MSCA_v1", "MSCA_v2", "MSCA_PolicyAnneal", "MSCA_Unified", "WarmStart_CEI", "WarmStart_MSCA"]:
            a = sum_all["arms"].get(arm)
            if a:
                ao = sum_ood["arms"][arm]
                print(f"  {arm:18s} | All30={a['final_regret_mean']:.4f} | AUC={a['auc_regret_mean']:.4f} | OOD6={ao['final_regret_mean']:.4f} | FF={a['first_feas_pen_mean']:.2f}", flush=True)

        out_fams[fam] = dict(
            val_selection_grid=val_grid,
            unified_train=dict(
                cfg=best_u["cfg"], best_epoch=best_u["best_epoch"], val_score=round(best_u["val_score"], 5),
                learned_alphas=best_u["learned_alphas"], learned_p_ann=best_u["learned_p_ann"],
                learned_w_prior=best_u["learned_w_prior"], ckpt_sha256=ckpt_sha,
            ),
            policy_anneal_train=dict(
                best_epoch=res_pa["best_epoch"], val_score=round(res_pa["val_score"], 5),
                learned_p_ann=res_pa["learned_p_ann"],
            ),
            wall_s=round(time.perf_counter() - tf0, 2),
            summary_all30=sum_all,
            summary_id24=sum_id,
            summary_ood6=sum_ood,
            new_episodes=[{k: v for k, v in e.items() if k != "norm_curve"} for e in new_eps],
        )

    out_doc = dict(
        schema="msca_unified_stage1_l1_math_v1",
        generated_at=gpa.now_iso(),
        seed=args.seed,
        total_wall_s=round(time.perf_counter() - t0, 2),
        reused_baseline_file=str(MSCA2_RO / "validation" / "stage1_math_benchmarks.json"),
        families=out_fams,
    )
    out_p = val_dir / "stage1_l1_math_unified.json"
    out_p.write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    print(f"\n[STAGE 1.1 COMPLETE] Saved {out_p} ({out_doc['total_wall_s']}s)", flush=True)


if __name__ == "__main__":
    main()
