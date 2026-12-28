# -*- coding: utf-8 -*-
"""Stage 1.2: Level 2 17D Wide-Spectrum [5%, 75%] Subsonic Aircraft HGP Unified Benchmark & 6 Ablations.

Strictly reuses #35 archived baselines (`msca_2/validation/stage2_ablations_v2.json`) and exact `WideSpectrumHierGPEnv`
(96 tasks: 64 train / 16 val / 16 test x 3 seeds [301, 302, 303], shared n_0=6 LHS prefix, B=48).
Zero re-running of old baselines; runs ONLY Unified MSCA dual-track arms + 6 single-factor ablations:
  - MSCA_Unified        (Cold-start full)
  - MSCA_PolicyAnneal   (Cold-start w/o Kernel Prior)
  - WarmStart_MSCA      (Shift-guarded Warm-Start + Unified MSCA, strictly inside B=48)
  - 6 Ablations: w/o Prior (=MSCA_PolicyAnneal), w/o Annealing, w/o ShiftGuard, w/o CAVIA (K=0), w/o FiLM, w/o 4-Group (ScalarFeas)
Freezes winning checkpoints strictly selected on val_16 ->
  - `runs/frozen/msca_unified_subsonic17d.pt`
  - `runs/frozen/msca_unified_subsonic17d_noanneal.pt` (for Stage 2B real RCAIDE ablation)
  - `runs/frozen/msca_unified_subsonic17d_noprior.pt`  (for Stage 2B real RCAIDE ablation)
"""
from __future__ import annotations

import os
for _k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_k] = "1"

import argparse
from concurrent.futures import ProcessPoolExecutor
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
STAGE1_NPZ_EXACT = MSCA2_RO.parent / "msca_1" / "validation" / "stage1_unified_dataset.npz"
for _p in (str(MSCA2_RO), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from hier_gp_env_v2 import WideSpectrumHierGPEnv
from stage2_gp_ablations_v2 import _closed_loop_eval_hgp, _hgp_candidate_delta_library
from msca_core import (
    MSCAUnifiedModule,
    build_prefix_replay_splits,
    compute_feasibility_anneal_state,
    compute_heldout_utility,
    compute_kernel_design_prior,
    compute_shared_scale_atoms,
    compute_shift_guard_eta,
    gpa,
    load_unified_checkpoint,
    outer_meta_loss_task,
    save_unified_checkpoint,
)
from policies_unified import MSCAUnifiedPolicy, WarmStartMSCAPolicy

N_INIT = 6
BUDGET = 48
SEEDS_L2 = [301, 302, 303]
NEW_ARMS_L2 = [
    "MSCA_Unified",
    "MSCA_PolicyAnneal",
    "WarmStart_MSCA",
    "MSCA_Uni_NoAnneal",
    "MSCA_Uni_NoShiftGuard",
    "MSCA_Uni_Frozen",
    "MSCA_Uni_NoFiLM",
    "MSCA_Uni_ScalarFeas",
]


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


def _holm_adjust(p_map: dict[str, float | None]) -> dict[str, float | None]:
    valid = sorted([(k, v) for k, v in p_map.items() if v is not None and math.isfinite(v)], key=lambda x: x[1])
    out: dict[str, float | None] = {k: None for k in p_map}
    m = len(valid)
    run = 0.0
    for i, (k, p) in enumerate(valid):
        run = max(run, min(1.0, p * (m - i)))
        out[k] = round(run, 6)
    return out


_W_TASKS: dict[str, Any] = {}


def _init_hgp_worker(seed: int) -> None:
    global _W_TASKS
    torch.set_num_threads(1)
    env = WideSpectrumHierGPEnv(seed=seed).build(npz_path=STAGE1_NPZ_EXACT)
    _W_TASKS = {}
    for sp_list in env.tasks.values():
        for tk in sp_list:
            _W_TASKS[tk.task_id] = tk


def _worker_build_hgp_train(args_t):
    ti, task_id, probe_u, seed = args_t
    task = _W_TASKS[task_id]
    _, gp4, _, fp = task.evaluate_batch(probe_u)
    inf = ~fp
    dom = np.ones(4, dtype=np.float64) * 0.25
    if np.any(inf):
        worst = np.argmax(gp4[inf], axis=1)
        dom = np.array([float(np.sum(worst == k)) for k in range(4)], dtype=np.float64)
        dom /= max(float(dom.sum()), 1.0)
    lib = _hgp_candidate_delta_library(dom, task.regime)
    scores, best_traj, best_sc, hist_best_u = [], None, math.inf, None
    for mi, d_cand in enumerate(lib):
        sc1, U1, Y1, G1, V1 = _closed_loop_eval_hgp(task, d_cand, seed + 503 * ti, budget=36)
        sc2, _, _, _, _ = _closed_loop_eval_hgp(task, d_cand, seed + 503 * ti + 7777, budget=36)
        sc_avg = 0.5 * (sc1 + sc2)
        scores.append(sc_avg)
        if mi == 0:
            f0 = np.isfinite(Y1)
            hist_best_u = U1[int(np.where(f0)[0][np.argmin(Y1[f0])])] if np.any(f0) else U1[int(np.argmin(V1))]
        if sc_avg < best_sc:
            best_sc = sc_avg
            best_traj = (U1, Y1, G1, V1)

    scores_np = np.asarray(scores, dtype=np.float64)
    s_min = float(np.min(scores_np))
    s_scale = max(float(np.std(scores_np)), 0.5)
    w_boltz = np.exp(-np.clip((scores_np - s_min) / (0.30 * s_scale), 0.0, 20.0))
    w_boltz /= np.sum(w_boltz)
    target_delta = np.sum(w_boltz[:, None] * np.asarray(lib), axis=0)

    U_a, Y_a, G_a, V_a = best_traj
    raw_stages = []
    for t_cut, q_end in [(6, 14), (10, 20), (16, 26), (24, 34)]:
        sup = build_prefix_replay_splits(
            U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut],
            budget=BUDGET, seed=seed + 37 * ti + t_cut, n_train_splits=3, fit_hypers=False, n_sat=4,
        )
        q_mg = gpa.CandidateMenu(dim=17, n_global=64, n_local=64, seed=seed + 131 * ti + t_cut)
        U_qm = q_mg.generate(U_a[:t_cut], Y_a[:t_cut], V_a[:t_cut], step=t_cut, budget=BUDGET)
        U_q = np.vstack([U_qm, U_a[t_cut:q_end]])
        Y_q, G_q, V_q, _ = task.evaluate_batch(U_q)
        atoms_q = compute_shared_scale_atoms(
            U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut], U_q, budget=BUDGET, fit_hypers=False
        )
        u_q = compute_heldout_utility(Y_a[:t_cut], V_a[:t_cut], Y_q, V_q)
        ann_q = compute_feasibility_anneal_state(Y_a[:t_cut], budget=BUDGET, n_sat=4, step_now=t_cut)
        if sup:
            raw_stages.append(dict(
                t_cut=t_cut, U_ctx=U_a[:t_cut], Y_ctx=Y_a[:t_cut], V_ctx=V_a[:t_cut],
                U_q=U_q, support=sup, atoms_q=atoms_q, u_q=u_q, s_tilde_q=ann_q["s_tilde"],
            ))
    return ti, dict(
        task_id=task.task_id, tau_feat=task.tau_feat, regime=task.regime,
        hist_best_u=hist_best_u, target_delta=target_delta, raw_stages=raw_stages,
    )


def _attach_loo_prior_hgp(raw_bank: list[dict[str, Any]], sigma_x: float = 0.20) -> list[dict[str, Any]]:
    source_all = [dict(task_id=b["task_id"], tau_feat=b["tau_feat"], best_u=b["hist_best_u"]) for b in raw_bank]
    out_bank = []
    for i, b in enumerate(raw_bank):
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


def _worker_run_hgp_ep(args_t):
    task_id, arm, sd, cfg, state_dict, source_bank, sigma_x, k_override = args_t
    task = _W_TASKS[task_id]
    model = MSCAUnifiedModule(**{k: v for k, v in cfg.items() if k in (
        "tau_dim", "n_constraints", "phi_dim", "z_dim", "hidden_dim", "max_k",
        "prox_lambda", "use_film", "task_mode", "constraint_mode",
        "use_anneal", "n_sat", "init_p_ann", "fixed_p_ann", "use_kernel_prior", "w_prior_max", "use_shift_guard",
    )})
    model.load_state_dict(state_dict)
    model.eval()
    k_eff = int(cfg.get("k_steps", 4)) if k_override is None else int(k_override)

    init_U = gpa.make_initial_lhs(N_INIT, 17, sd)
    init_Y, init_G, init_V, _ = task.evaluate_batch(init_U)
    menu_gen = gpa.CandidateMenu(dim=17, n_global=128, n_local=128, seed=sd)

    if arm == "WarmStart_MSCA":
        pol = WarmStartMSCAPolicy(
            model, source_bank=source_bank, top_k=3, n_init=N_INIT, use_shift_abort=True,
            k_steps=k_eff, use_rollback=True, min_obs_adapt=6, fit_hypers=False, sigma_x=sigma_x, seed=sd,
        )
    else:
        pol = MSCAUnifiedPolicy(
            model, source_bank=(source_bank if model.use_kernel_prior else None),
            k_steps=k_eff, use_rollback=(k_eff > 0), min_obs_adapt=6, fit_hypers=False, sigma_x=sigma_x, seed=sd,
        )

    U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
    flips = pos_flips = adapt_acc = 0
    for st in range(N_INIT, BUDGET):
        U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
        u_next, info = pol.select(U_a, Y_a, G_a, V_a, menu, task.tau_feat, step=st, budget=BUDGET)
        y, g, v, f_ok = task.evaluate_one(u_next)
        if info.get("flipped") and "frozen_idx" in info:
            flips += 1
            yf, _, vf, ff = task.evaluate_one(menu[int(info["frozen_idx"])])
            if (f_ok and not ff) or (f_ok and ff and y < yf) or ((not f_ok) and (not ff) and v < vf):
                pos_flips += 1
        ai = info.get("adapt_info")
        if isinstance(ai, dict) and ai.get("adapted"):
            adapt_acc += 1
        U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)

    U_all, Y_all, G_all, V_all = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
    feas = np.isfinite(Y_all)
    good = np.where(feas)[0]
    hit = len(good) > 0
    ff_pen = int(good[0] + 1) if hit else (BUDGET + 1)
    ref = task.probe_best_fuel if task.probe_best_fuel else 1.0
    nodes = {}
    for B in (12, 24, 32, 48):
        fb = feas[:B]
        if np.any(fb):
            bf = float(np.nanmin(Y_all[:B][fb]))
            rg = (bf - ref) / ref * 100.0
            nodes[f"B{B}"] = dict(hit=True, best_fuel=round(bf, 2), rel_gap_pct=round(rg, 4), pen_gap_pct=round(rg, 4), min_viol=0.0)
        else:
            mv = float(np.nanmin(V_all[:B])) if np.any(np.isfinite(V_all[:B])) else 1.0
            nodes[f"B{B}"] = dict(hit=False, best_fuel=None, rel_gap_pct=None, pen_gap_pct=60.0, min_viol=round(mv, 5))

    return dict(
        task_id=task.task_id, split=task.split, regime=task.regime, seed=sd, arm=arm,
        hit=hit, first_feas_pen=ff_pen, feas_rate=round(float(np.mean(feas)), 4),
        min_viol=round(float(np.nanmin(V_all)), 5) if np.any(np.isfinite(V_all)) else 1.0,
        flips=flips, pos_flips=pos_flips, adapt_acc=adapt_acc, nodes=nodes,
    )


def train_hgp_unified_variant(
    bank: list[dict[str, Any]],
    val_ids: list[str],
    source_bank: list[dict[str, Any]],
    name: str,
    pool: ProcessPoolExecutor,
    use_film: bool = True,
    constraint_mode: str = "four_class",
    use_anneal: bool = True,
    use_kernel_prior: bool = True,
    use_shift_guard: bool = True,
    cl_weight: float = 0.5,
    sigma_x: float = 0.20,
    k_steps: int = 4,
    epochs: int = 55,
    seed: int = 20261222,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    cfg = dict(
        name=name, tau_dim=6, n_constraints=4, phi_dim=8, z_dim=16, hidden_dim=48, max_k=5,
        prox_lambda=0.05, use_film=use_film, task_mode="normal", constraint_mode=constraint_mode,
        use_anneal=use_anneal, n_sat=4, init_p_ann=1.5, fixed_p_ann=None,
        use_kernel_prior=use_kernel_prior, init_w_prior=(0.35 if use_kernel_prior else 0.0),
        w_prior_max=1.5, use_shift_guard=use_shift_guard, k_steps=k_steps,
        cl_weight=cl_weight, sigma_x=sigma_x,
    )
    model = MSCAUnifiedModule(**{k: v for k, v in cfg.items() if k not in ("name", "k_steps", "cl_weight", "sigma_x")})
    film_p, scalar_p, bias_p, other_p = [], [], [], []
    for pname, p in model.named_parameters():
        if pname == "w_head.bias": bias_p.append(p)
        elif pname in ("raw_p_ann", "raw_w_prior"): scalar_p.append(p)
        elif pname.startswith(("task_enc", "film")): film_p.append(p)
        else: other_p.append(p)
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
    for ep in range(1, epochs + 1):
        model.train()
        order = rng.permutation(len(bank))
        for b0 in range(0, len(order), 8):
            opt.zero_grad()
            losses = []
            for idx in order[b0 : b0 + 8]:
                tb = bank[int(idx)]
                st = tb["stages"][int(rng.integers(0, len(tb["stages"])))]
                td = tb["target_delta"].copy()
                if constraint_mode == "scalar_feas":
                    td[3:] = float(np.mean(td[3:]))
                l_t = outer_meta_loss_task(
                    model, st["support"], st["query"], tb["tau_feat"],
                    k_steps=k_steps, use_msl=True, second_order=True,
                    target_delta=td, cl_weight=cl_weight,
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
            v_jobs = [(vid, name, seed + 900 + vi, cfg, sd_cpu, source_bank, sigma_x, None) for vi, vid in enumerate(val_ids)]
            v_eps = list(pool.map(_worker_run_hgp_ep, v_jobs))
            v_sc = float(np.mean([0.65 * e["nodes"]["B48"]["pen_gap_pct"] + 0.35 * e["nodes"]["B24"]["pen_gap_pct"] for e in v_eps]))
            if v_sc < best_val:
                best_val = v_sc
                best_sd = copy.deepcopy(sd_cpu)
                best_ep = ep

    model.load_state_dict(best_sd)
    model.eval()
    return dict(
        model=model, state_dict=best_sd, cfg=cfg, best_epoch=best_ep, val_score=round(best_val, 4),
        learned_alphas=[round(float(x), 4) for x in model.get_alphas(k_steps).detach().numpy()],
        learned_p_ann=round(float(model.get_p_ann().item()), 4),
        learned_w_prior=round(float(model.get_w_prior().item()), 4),
        elapsed_s=round(time.perf_counter() - t0, 2),
    )


def _node_pen_gap(nd: dict[str, Any]) -> float:
    if "pen_gap_pct" in nd and nd["pen_gap_pct"] is not None:
        return float(nd["pen_gap_pct"])
    rg = nd.get("rel_gap_pct")
    return float(rg) if rg is not None else 60.0


def summarize_l2(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    arms = sorted({e["arm"] for e in episodes})
    by_arm = {a: [e for e in episodes if e["arm"] == a] for a in arms}
    out = {}
    for a, lst in by_arm.items():
        nodes_s = {}
        for B in (12, 24, 32, 48):
            bk = f"B{B}"
            pen = [_node_pen_gap(e["nodes"][bk]) for e in lst]
            rg = [e["nodes"][bk]["rel_gap_pct"] for e in lst if e["nodes"][bk]["rel_gap_pct"] is not None]
            nodes_s[bk] = dict(
                hit_rate=round(float(np.mean([1.0 if e["nodes"][bk]["hit"] else 0.0 for e in lst])), 4),
                pen_gap_pct_mean=round(float(np.mean(pen)), 4),
                pen_gap_pct_ci95=_bootstrap_ci(pen),
                rel_gap_pct_mean=(round(float(np.mean(rg)), 4) if rg else None),
            )
        fl = sum(e.get("flips", 0) for e in lst)
        pf = sum(e.get("pos_flips", 0) for e in lst)
        out[a] = dict(
            n=len(lst),
            hit_rate=round(float(np.mean([1.0 if e["hit"] else 0.0 for e in lst])), 4),
            first_feas_pen_mean=round(float(np.mean([e["first_feas_pen"] for e in lst])), 3),
            feas_rate_mean=round(float(np.mean([e["feas_rate"] for e in lst])), 4),
            flips_total=int(fl), pos_flips_total=int(pf),
            pos_flip_rate=(round(pf / fl, 4) if fl > 0 else None),
            nodes=nodes_s,
        )

    paired = {}
    for focus in [a for a in ("MSCA_Unified", "MSCA_PolicyAnneal", "WarmStart_MSCA") if a in by_arm]:
        ea = {(e["task_id"], e["seed"]): e for e in by_arm[focus]}
        paired[focus] = {}
        raw_p = {}
        for other in arms:
            if other == focus:
                continue
            eb = {(e["task_id"], e["seed"]): e for e in by_arm[other]}
            common = sorted(set(ea) & set(eb))
            ga = [_node_pen_gap(ea[k]["nodes"]["B48"]) for k in common]
            gb = [_node_pen_gap(eb[k]["nodes"]["B48"]) for k in common]
            w = sum(1 for x, y in zip(ga, gb) if x < y - 1e-6)
            l = sum(1 for x, y in zip(ga, gb) if x > y + 1e-6)
            t = len(common) - w - l
            wc = _wilcoxon_p(ga, gb)
            raw_p[other] = wc["p_two"]
            paired[focus][other] = dict(
                n=len(common), win=w, tie=t, loss=l, win_rate=round((w + 0.5 * t) / max(len(common), 1), 4),
                diff_b48_pct=round(float(np.mean(np.array(ga) - np.array(gb))), 4),
                diff_ci95=_bootstrap_ci(list(np.array(ga) - np.array(gb))),
                wilcoxon=wc,
            )
        holm = _holm_adjust(raw_p)
        for other in paired[focus]:
            paired[focus][other]["p_holm"] = holm[other]
    return dict(arms=out, paired=paired)


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 1.2: Level 2 17D Subsonic HGP Unified MSCA + 6 Ablations")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--seed", type=int, default=20261222)
    ap.add_argument("--reuse-frozen", action="store_true", help="Reload already-frozen full/noanneal/noprior checkpoints if present.")
    args = ap.parse_args()

    t0 = time.perf_counter()
    val_dir = HERE / "validation"
    frozen_dir = HERE / "runs" / "frozen"
    val_dir.mkdir(parents=True, exist_ok=True)
    frozen_dir.mkdir(parents=True, exist_ok=True)

    print("[STAGE 1.2 L2-17D] Building exact #35 WideSpectrumHierGPEnv (96 tasks)...", flush=True)
    env = WideSpectrumHierGPEnv(seed=args.seed).build(npz_path=STAGE1_NPZ_EXACT)
    train_ids = [tk.task_id for tk in env.tasks["train"]]
    val_ids = [tk.task_id for tk in env.tasks["val"]]
    test16 = env.tasks["test_id"] + env.tasks["test_ood"]

    archived_l2 = json.loads((MSCA2_RO / "validation" / "stage2_ablations_v2.json").read_text(encoding="utf-8"))

    probe_u = gpa.make_initial_lhs(256, 17, args.seed + 4242)
    with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_hgp_worker, initargs=(args.seed,)) as pool:
        print("[STAGE 1.2 L2-17D] Building Train_64 replay bank (16 cores)...", flush=True)
        raw_res = list(pool.map(_worker_build_hgp_train, [(ti, tid, probe_u, args.seed) for ti, tid in enumerate(train_ids)]))
        raw_res.sort(key=lambda z: z[0])
        raw_bank = [r for _, r in raw_res]
        source_bank = [dict(task_id=b["task_id"], tau_feat=b["tau_feat"], best_u=b["hist_best_u"]) for b in raw_bank]
        bank = _attach_loo_prior_hgp(raw_bank, sigma_x=0.20)

        p_full = frozen_dir / "msca_unified_subsonic17d.pt"
        p_noann = frozen_dir / "msca_unified_subsonic17d_noanneal.pt"
        p_nopri = frozen_dir / "msca_unified_subsonic17d_noprior.pt"

        def _reload_frozen(ckpt_path: Path, arm_label: str) -> tuple[dict[str, Any], str]:
            m, cfg_l, sha = load_unified_checkpoint(ckpt_path)
            ck_raw = torch.load(ckpt_path, map_location="cpu", weights_only=False)
            sd_cpu = {k: v.detach().cpu() for k, v in m.state_dict().items()}
            v_jobs = [(vid, arm_label, args.seed + 900 + vi, cfg_l, sd_cpu, source_bank, 0.20, None) for vi, vid in enumerate(val_ids)]
            v_eps = list(pool.map(_worker_run_hgp_ep, v_jobs))
            v_sc = float(np.mean([0.65 * e["nodes"]["B48"]["pen_gap_pct"] + 0.35 * e["nodes"]["B24"]["pen_gap_pct"] for e in v_eps]))
            return dict(
                model=m, state_dict=sd_cpu, cfg=cfg_l, best_epoch=int(ck_raw.get("step", 40)),
                val_score=round(v_sc, 4),
                learned_alphas=[round(float(x), 4) for x in m.get_alphas(int(cfg_l.get("k_steps", 4))).detach().numpy()],
                learned_p_ann=round(float(m.get_p_ann().item()), 4),
                learned_w_prior=round(float(m.get_w_prior().item()), 4),
                extra=ck_raw.get("extra", {}),
            ), sha

        if args.reuse_frozen and p_full.exists() and p_noann.exists() and p_nopri.exists():
            print("  [REUSE FROZEN 17D] Loading verified frozen full/noanneal/noprior checkpoints...", flush=True)
            best_full, sha_full = _reload_frozen(p_full, "MSCA_Unified")
            r_noann, sha_noann = _reload_frozen(p_noann, "MSCA_Uni_NoAnneal")
            r_noprior, sha_nopri = _reload_frozen(p_nopri, "MSCA_PolicyAnneal")
            val_grid = best_full["extra"].get("val_grid", [])
            cw_best = best_full["cfg"]["cl_weight"]
            print(f"  [VAL-16 REUSED 17D] grid={val_grid} -> winner cl_weight={cw_best} (val={best_full['val_score']}, p_ann={best_full['learned_p_ann']}, w_prior={best_full['learned_w_prior']})", flush=True)
        else:
            # Strict Val_16 selection over cl_weight in (0.0, 0.5, 1.0)
            val_grid = []
            best_full = None
            for cw in (0.0, 0.5, 1.0):
                rc = train_hgp_unified_variant(
                    bank, val_ids, source_bank, f"MSCA_Unified_cw{cw}", pool,
                    cl_weight=cw, sigma_x=0.20, seed=args.seed + 11,
                )
                val_grid.append(dict(cl_weight=cw, val_score=rc["val_score"], p_ann=rc["learned_p_ann"], w_prior=rc["learned_w_prior"]))
                if best_full is None or rc["val_score"] < best_full["val_score"]:
                    best_full = rc
            cw_best = best_full["cfg"]["cl_weight"]
            print(f"  [VAL-16 SELECT 17D] grid={val_grid} -> winner cl_weight={cw_best} (val={best_full['val_score']}, p_ann={best_full['learned_p_ann']}, w_prior={best_full['learned_w_prior']})", flush=True)
            r_noprior = train_hgp_unified_variant(bank, val_ids, source_bank, "MSCA_PolicyAnneal", pool, use_kernel_prior=False, cl_weight=cw_best, seed=args.seed + 12)
            r_noann = train_hgp_unified_variant(bank, val_ids, source_bank, "MSCA_Uni_NoAnneal", pool, use_anneal=False, cl_weight=cw_best, seed=args.seed + 13)
            sha_full = save_unified_checkpoint(p_full, best_full["best_epoch"], best_full["model"], best_full["cfg"], extra=dict(val_grid=val_grid))
            sha_noann = save_unified_checkpoint(p_noann, r_noann["best_epoch"], r_noann["model"], r_noann["cfg"])
            sha_nopri = save_unified_checkpoint(p_nopri, r_noprior["best_epoch"], r_noprior["model"], r_noprior["cfg"])
            print(f"  [FROZEN 17D] msca_unified_subsonic17d.pt SHA256={sha_full}", flush=True)

        # Train remaining component ablations (exact same val-selected cl_weight!)
        r_nosg = train_hgp_unified_variant(bank, val_ids, source_bank, "MSCA_Uni_NoShiftGuard", pool, use_shift_guard=False, cl_weight=cw_best, seed=args.seed + 14)
        r_nofilm = train_hgp_unified_variant(bank, val_ids, source_bank, "MSCA_Uni_NoFiLM", pool, use_film=False, cl_weight=cw_best, seed=args.seed + 15)
        r_scalar = train_hgp_unified_variant(bank, val_ids, source_bank, "MSCA_Uni_ScalarFeas", pool, constraint_mode="scalar_feas", cl_weight=cw_best, seed=args.seed + 16)

        arm_specs = [
            ("MSCA_Unified",          best_full, None),
            ("MSCA_PolicyAnneal",     r_noprior, None),
            ("WarmStart_MSCA",        best_full, None),
            ("MSCA_Uni_NoAnneal",     r_noann,   None),
            ("MSCA_Uni_NoShiftGuard", r_nosg,    None),
            ("MSCA_Uni_Frozen",       best_full, 0),
            ("MSCA_Uni_NoFiLM",       r_nofilm,  None),
            ("MSCA_Uni_ScalarFeas",   r_scalar,  None),
        ]
        jobs = [
            (tk.task_id, aname, s + 1000 * ti, r["cfg"], r["state_dict"], source_bank, 0.20, k_ov)
            for ti, tk in enumerate(test16)
            for s in SEEDS_L2
            for (aname, r, k_ov) in arm_specs
        ]
        print(f"[STAGE 1.2 L2-17D] Evaluating {len(jobs)} new episodes across 16 cores...", flush=True)
        new_eps = list(pool.map(_worker_run_hgp_ep, jobs))

    # Merge read-only with archived #35 episodes
    arch_eps = archived_l2["episodes"]
    all_eps = arch_eps + new_eps
    summaries = dict(
        all16=summarize_l2(all_eps),
        id12=summarize_l2([e for e in all_eps if e["split"] == "test_id"]),
        ood4=summarize_l2([e for e in all_eps if e["split"] == "test_ood"]),
        tight=summarize_l2([e for e in all_eps if e["regime"] == "tight"]),
        medium=summarize_l2([e for e in all_eps if e["regime"] == "medium"]),
        loose=summarize_l2([e for e in all_eps if e["regime"] == "loose"]),
    )

    print("\n--- LEVEL 2 17D SUBSONIC HGP SCOREBOARD (48 eps/arm, B=48 Pen Gap %) ---", flush=True)
    for arm in ["Random_Sobol", "PSO", "SCBO", "LogCEI", "MSCA_v1", "MSCA_v2_Full", "MSCA_PolicyAnneal", "MSCA_Unified", "WarmStart_CEI", "WarmStart_MSCA",
                "MSCA_Uni_NoAnneal", "MSCA_Uni_NoShiftGuard", "MSCA_Uni_Frozen", "MSCA_Uni_NoFiLM", "MSCA_Uni_ScalarFeas"]:
        a = summaries["all16"]["arms"].get(arm)
        if a:
            t_g = summaries["tight"]["arms"][arm]["nodes"]["B48"]["pen_gap_pct_mean"]
            l_g = summaries["loose"]["arms"][arm]["nodes"]["B48"]["pen_gap_pct_mean"]
            o_g = summaries["ood4"]["arms"][arm]["nodes"]["B48"]["pen_gap_pct_mean"]
            print(f"  {arm:22s} | All={a['nodes']['B48']['pen_gap_pct_mean']:6.2f}% | Tight={t_g:6.2f}% | Loose={l_g:6.2f}% | OOD={o_g:6.2f}% | FF={a['first_feas_pen_mean']:5.2f}", flush=True)

    out_doc = dict(
        schema="msca_unified_stage1_l2_subsonic17d_v1",
        generated_at=gpa.now_iso(),
        seed=args.seed,
        total_wall_s=round(time.perf_counter() - t0, 2),
        reused_baseline_file=str(MSCA2_RO / "validation" / "stage2_ablations_v2.json"),
        val_selection_grid=val_grid,
        frozen_ckpts=dict(
            msca_unified_subsonic17d=dict(path="runs/frozen/msca_unified_subsonic17d.pt", sha256=sha_full, val_score=best_full["val_score"], p_ann=best_full["learned_p_ann"], w_prior=best_full["learned_w_prior"]),
            msca_unified_subsonic17d_noanneal=dict(path="runs/frozen/msca_unified_subsonic17d_noanneal.pt", sha256=sha_noann, val_score=r_noann["val_score"]),
            msca_unified_subsonic17d_noprior=dict(path="runs/frozen/msca_unified_subsonic17d_noprior.pt", sha256=sha_nopri, val_score=r_noprior["val_score"]),
        ),
        summaries=summaries,
        new_episodes=new_eps,
    )
    out_p = val_dir / "stage1_l2_subsonic17d_unified.json"
    out_p.write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    print(f"\n[STAGE 1.2 COMPLETE] Saved {out_p} ({out_doc['total_wall_s']}s)", flush=True)


if __name__ == "__main__":
    main()
