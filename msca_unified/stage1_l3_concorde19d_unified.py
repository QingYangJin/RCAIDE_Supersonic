# -*- coding: utf-8 -*-
"""Stage 1.3: Level 3 19D Strict Equal-Area Concorde-MDO-v2 Unified Benchmark (172 Tasks) & 6 Ablations.

Strictly reuses #38 archived baselines (`concorde_mdo_v2/validation/stage2_msca_v2_benchmark_v2.json`),
exact 16D Ridge+Phys+TE ARD GP surrogate (`stage2_aero_boom_gp_16d.json`), and exact 172-task 5D suite
(`tasks_172_concorde_v2.json`, 52 unseen test tasks x 3 seeds [401, 402, 403], shared n_0=6 equal-area Sobol prefix, B=40).
Zero re-running of old baselines; runs ONLY:
  - Main 52-task x 3-seed arms: MSCA_Unified, MSCA_PolicyAnneal, WarmStart_MSCA, MSCA_Unified_Frozen (K=0)
  - Full 6-group component ablations on Rep_32 x 2 seeds:
      w/o Prior (=MSCA_PolicyAnneal), w/o Annealing, w/o ShiftGuard, w/o CAVIA (K=0), w/o FiLM, w/o 5-Group (ScalarFeas)
  - Full online telemetry traces (lambda_ann(t), eta_prior(t), gamma_1..5(t), ||phi(t)||_2) across ID, OOD, FastAdapt!
Freezes winning checkpoint strictly selected on Val_24 -> `runs/frozen/msca_unified_concorde19d.pt` (+ SHA-256).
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
REPO_ROOT = HERE.parent
CONCORDE_V2_DIR = REPO_ROOT / "supersonic_mdo_cfd" / "concorde_mdo_v2"
for _p in (str(HERE), str(CONCORDE_V2_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from concorde_v2_policies import (
    L0FilteredCandidateMenu19D,
    is_l0_valid_unit_19d,
    sample_l0_valid_sobol_19d,
)
from stage2_surrogate_and_tasks_v2 import ConcordeV2Surrogate16D, encode_concorde_task_5d, task_dict_to_obj_v2
from stage2_msca_v2_concorde_v2 import SurrogateTaskEnvV2, _closed_loop_eval_v2, _concorde_v2_delta_library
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
BUDGET = 40
TAU_DIM = 5
N_CONSTRAINTS = 5
SEEDS_MAIN = [401, 402, 403]
SEEDS_ABL = [401, 402]
NEW_MAIN_ARMS = ["MSCA_Unified", "MSCA_PolicyAnneal", "WarmStart_MSCA", "MSCA_Unified_Frozen"]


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


_W_SURR: ConcordeV2Surrogate16D | None = None


def _init_surr_worker(surr_path_str: str) -> None:
    global _W_SURR
    torch.set_num_threads(1)
    _W_SURR = ConcordeV2Surrogate16D.load(Path(surr_path_str))


def _worker_refine_ref(args_t):
    td, ref0, probe_U = args_t
    env = SurrogateTaskEnvV2(td, _W_SURR, ref_fuel_kg=ref0)
    pY, _, _ = env.eval_batch(probe_U)
    f = pY[np.isfinite(pY)]
    return td["task_id"], (min(ref0, float(np.min(f))) if len(f) > 0 else ref0)


def _worker_train96_one(args_t):
    ti, td, ref_f, probe_U, seed = args_t
    env = SurrogateTaskEnvV2(td, _W_SURR, ref_fuel_kg=ref_f)
    pY, pG, pV = env.eval_batch(probe_U)
    inf = ~np.isfinite(pY)
    dom = np.ones(N_CONSTRAINTS, dtype=np.float64) / float(N_CONSTRAINTS)
    if np.any(inf):
        worst = np.argmax(pG[inf], axis=1)
        dom = np.array([float(np.sum(worst == k)) for k in range(N_CONSTRAINTS)], dtype=np.float64)
        dom /= max(float(dom.sum()), 1.0)
    lib = _concorde_v2_delta_library(dom, env.regime)
    scores, best_traj, best_sc, hist_best_u = [], None, math.inf, None
    for mi, d_cand in enumerate(lib):
        sc1, U1, Y1, G1, V1 = _closed_loop_eval_v2(env, d_cand, seed + 503 * ti, budget=30)
        sc2, _, _, _, _ = _closed_loop_eval_v2(env, d_cand, seed + 503 * ti + 7777, budget=30)
        sc_avg = 0.5 * (sc1 + sc2)
        scores.append(sc_avg)
        if mi == 0:
            f0 = np.isfinite(Y1)
            hist_best_u = U1[int(np.where(f0)[0][np.argmin(Y1[f0])])] if np.any(f0) else U1[int(np.argmin(V1))]
        if sc_avg < best_sc:
            best_sc = sc_avg
            best_traj = (U1, Y1, G1, V1)

    U_a, Y_a, G_a, V_a = best_traj
    all_U = np.vstack([U_a, probe_U[:32]])
    all_Y = np.concatenate([Y_a, pY[:32]])
    f_all = np.isfinite(all_Y)
    best_u_ws = all_U[int(np.where(f_all)[0][np.argmin(all_Y[f_all])])] if np.any(f_all) else hist_best_u

    scores_np = np.asarray(scores, dtype=np.float64)
    s_min = float(np.min(scores_np))
    s_scale = max(float(np.std(scores_np)), 0.5)
    w_boltz = np.exp(-np.clip((scores_np - s_min) / (0.30 * s_scale), 0.0, 20.0))
    w_boltz /= np.sum(w_boltz)
    target_delta = np.sum(w_boltz[:, None] * np.asarray(lib), axis=0)
    # Zero-mean center constraint reallocation target so 4 non-dominant constraints aren't all suppressed!
    target_delta[3:] = target_delta[3:] - float(np.mean(target_delta[3:]))

    raw_stages = []
    for t_cut, q_end in [(6, 14), (10, 18), (16, 24), (22, 30)]:
        sup = build_prefix_replay_splits(
            U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut],
            budget=BUDGET, seed=seed + 37 * ti + t_cut, n_train_splits=3, fit_hypers=False, n_sat=4,
        )
        q_mg = L0FilteredCandidateMenu19D(dim=19, n_global=48, n_local=48, seed=seed + 131 * ti + t_cut)
        U_qm = q_mg.generate(U_a[:t_cut], Y_a[:t_cut], V_a[:t_cut], step=t_cut, budget=BUDGET)
        U_q = np.vstack([U_qm, U_a[t_cut:q_end]])
        Y_q, G_q, V_q = env.eval_batch(U_q)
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
        task_id=env.task_id, tau_feat=env.tau_feat, regime=env.regime,
        best_u_ws=best_u_ws, target_delta=target_delta, raw_stages=raw_stages,
    )


def _attach_loo_prior_19d(raw_bank: list[dict[str, Any]], sigma_x: float = 0.20) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    source_bank = [dict(task_id=b["task_id"], tau_feat=b["tau_feat"].tolist(), best_u=b["best_u_ws"].tolist()) for b in raw_bank]
    out_bank = []
    for i, b in enumerate(raw_bank):
        loo_src = [s for j, s in enumerate(source_bank) if j != i]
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
            target_delta=b["target_delta"], stages=stages,
        ))
    return out_bank, source_bank


def _worker_run_19d_ep(args_t):
    td, ref_f, arm, sd, cfg, state_dict, source_bank, sigma_x, k_ov, log_w = args_t
    env = SurrogateTaskEnvV2(td, _W_SURR, ref_fuel_kg=ref_f)
    model = MSCAUnifiedModule(**{k: v for k, v in cfg.items() if k in (
        "tau_dim", "n_constraints", "phi_dim", "z_dim", "hidden_dim", "max_k",
        "prox_lambda", "use_film", "task_mode", "constraint_mode",
        "use_anneal", "n_sat", "init_p_ann", "fixed_p_ann", "use_kernel_prior", "w_prior_max", "use_shift_guard",
    )})
    model.load_state_dict(state_dict)
    model.eval()
    k_eff = int(cfg.get("k_steps", 4)) if k_ov is None else int(k_ov)

    init_U = sample_l0_valid_sobol_19d(N_INIT, sd, dim=19)
    init_Y, init_G, init_V = env.eval_batch(init_U)
    menu_gen = L0FilteredCandidateMenu19D(dim=19, n_global=128, n_local=128, seed=sd)

    if arm == "WarmStart_MSCA":
        pol = WarmStartMSCAPolicy(
            model, source_bank=source_bank, top_k=3, n_init=N_INIT, use_shift_abort=True,
            l0_valid_fn=is_l0_valid_unit_19d, k_steps=k_eff, use_rollback=True,
            min_obs_adapt=6, fit_hypers=False, sigma_x=sigma_x, seed=sd, log_weights=log_w,
        )
    else:
        pol = MSCAUnifiedPolicy(
            model, source_bank=(source_bank if model.use_kernel_prior else None),
            k_steps=k_eff, use_rollback=(k_eff > 0), min_obs_adapt=6, fit_hypers=False,
            sigma_x=sigma_x, seed=sd, log_weights=log_w,
        )

    U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
    step_ms = []
    flips = pos_flips = adapt_acc = ws_aborted = 0
    for st in range(N_INIT, BUDGET):
        U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        ts0 = time.perf_counter()
        menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
        u_next, info = pol.select(U_a, Y_a, G_a, V_a, menu, env.tau_feat, step=st, budget=BUDGET)
        step_ms.append((time.perf_counter() - ts0) * 1000.0)
        y, g, v, _ = env.eval_one(u_next)
        if info.get("flipped") and "frozen_idx" in info:
            flips += 1
            yf, _, vf, _ = env.eval_one(menu[int(info["frozen_idx"])])
            f_ok, ff = math.isfinite(y), math.isfinite(yf)
            if (f_ok and not ff) or (f_ok and ff and y < yf) or ((not f_ok) and (not ff) and v < vf):
                pos_flips += 1
        ai = info.get("adapt_info")
        if isinstance(ai, dict) and ai.get("adapted"):
            adapt_acc += 1
        wai = info.get("warm_abort_info")
        if isinstance(wai, dict) and wai.get("aborted"):
            ws_aborted = 1
        U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)

    U_all, Y_all, G_all, V_all = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
    feas = np.isfinite(Y_all)
    good = np.where(feas)[0]
    hit = len(good) > 0
    ff_pen = int(good[0] + 1) if hit else (BUDGET + 1)
    ref = env.ref_fuel_kg

    best_gap_curve, min_viol_curve = [], []
    cur_bf, cur_mv = math.inf, math.inf
    for i in range(BUDGET):
        if feas[i] and Y_all[i] < cur_bf:
            cur_bf = float(Y_all[i])
        if math.isfinite(V_all[i]) and V_all[i] < cur_mv:
            cur_mv = float(V_all[i])
        best_gap_curve.append(round((cur_bf - ref) / ref * 100.0, 3) if math.isfinite(cur_bf) else None)
        min_viol_curve.append(round(cur_mv, 5) if math.isfinite(cur_mv) else 1.0)

    nodes = {
        f"B{B}": dict(hit=(best_gap_curve[B - 1] is not None), rel_gap_pct=best_gap_curve[B - 1], min_viol=min_viol_curve[B - 1])
        for B in (12, 20, 30, 40)
    }
    out = dict(
        task_id=env.task_id, split=env.split, stratum=env.stratum, shift_name=env.shift_name,
        d_w_to_train=env.d_w_to_train, seed=sd, arm=arm,
        hit=hit, first_feas_pen=ff_pen, feas_rate=round(float(np.mean(feas)), 4),
        min_viol=min_viol_curve[-1],
        rel_gap_pct=best_gap_curve[-1],
        penalized_gap_pct=(best_gap_curve[-1] if best_gap_curve[-1] is not None else 65.0),
        flips=flips, pos_flips=pos_flips, adapt_acc=adapt_acc, ws_aborted=ws_aborted,
        mean_step_ms=round(float(np.mean(step_ms)), 2) if step_ms else 0.0,
        nodes=nodes, best_gap_curve=best_gap_curve,
    )
    if log_w:
        out["weight_trace"] = pol.weight_trace
    return out


def train_19d_unified_variant(
    bank: list[dict[str, Any]],
    val_envs: list[SurrogateTaskEnvV2],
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
    epochs: int = 50,
    seed: int = 20261226,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    cfg = dict(
        name=name, tau_dim=TAU_DIM, n_constraints=N_CONSTRAINTS, phi_dim=8, z_dim=16, hidden_dim=48, max_k=5,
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
            v_jobs = [(ve.td, ve.ref_fuel_kg, name, seed + 900 + vi, cfg, sd_cpu, source_bank, sigma_x, None, False) for vi, ve in enumerate(val_envs)]
            v_eps = list(pool.map(_worker_run_19d_ep, v_jobs))
            v_sc = float(np.mean([e["penalized_gap_pct"] + 0.35 * (e["nodes"]["B20"]["rel_gap_pct"] if e["nodes"]["B20"]["rel_gap_pct"] is not None else 65.0) for e in v_eps]))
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


def summarize_l3(episodes: list[dict[str, Any]], split_filter: str | None = None, stratum_filter: str | None = None) -> dict[str, Any]:
    sub = [
        e for e in episodes
        if (split_filter is None or e["split"] == split_filter)
        and (stratum_filter is None or e.get("stratum") == stratum_filter)
    ]
    arms = sorted({e["arm"] for e in sub})
    by_arm = {a: [e for e in sub if e["arm"] == a] for a in arms}
    arm_stats = {}
    task_means = {a: {} for a in arms}
    for a, lst in by_arm.items():
        tids = sorted({e["task_id"] for e in lst})
        for tid in tids:
            te = [e for e in lst if e["task_id"] == tid]
            task_means[a][tid] = float(np.mean([e["penalized_gap_pct"] for e in te]))
        pen = [e["penalized_gap_pct"] for e in lst]
        b20 = [e["nodes"]["B20"]["rel_gap_pct"] if e["nodes"]["B20"]["rel_gap_pct"] is not None else 65.0 for e in lst]
        curves = [e["best_gap_curve"] for e in lst if "best_gap_curve" in e]
        pen_curve = (
            [round(float(np.mean([c[s] if c[s] is not None else 65.0 for c in curves])), 3) for s in range(BUDGET)]
            if curves else None
        )
        arm_stats[a] = dict(
            n_episodes=len(lst), n_tasks=len(tids),
            hit_rate=round(float(np.mean([1.0 if e["hit"] else 0.0 for e in lst])), 4),
            first_feas_pen_mean=round(float(np.mean([e["first_feas_pen"] for e in lst])), 2),
            b20_pen_gap_mean=round(float(np.mean(b20)), 3),
            b40_pen_gap_mean=round(float(np.mean(pen)), 3),
            b40_pen_gap_ci95=_bootstrap_ci(pen),
            mean_step_ms=round(float(np.mean([e.get("mean_step_ms", 0.0) for e in lst])), 2),
            flips_total=int(sum(e.get("flips", 0) for e in lst)),
            pos_flips_total=int(sum(e.get("pos_flips", 0) for e in lst)),
            ws_aborted_total=int(sum(e.get("ws_aborted", 0) for e in lst)),
            pen_gap_curve=pen_curve,
        )

    paired = {}
    for focus in [a for a in ("MSCA_Unified", "MSCA_PolicyAnneal", "WarmStart_MSCA") if a in by_arm]:
        paired[focus] = {}
        raw_p = {}
        tids_f = sorted(task_means[focus].keys())
        for other in arms:
            if other == focus:
                continue
            common = [t for t in tids_f if t in task_means[other]]
            va = [task_means[focus][t] for t in common]
            vb = [task_means[other][t] for t in common]
            w = sum(1 for x, y in zip(va, vb) if x < y - 1e-6)
            l = sum(1 for x, y in zip(va, vb) if x > y + 1e-6)
            t = len(common) - w - l
            wc = _wilcoxon_p(va, vb)
            raw_p[other] = wc["p_two"]
            paired[focus][other] = dict(
                n_tasks=len(common), win=w, tie=t, loss=l,
                mean_diff_pct=round(float(np.mean(np.array(va) - np.array(vb))), 4),
                diff_ci95=_bootstrap_ci(list(np.array(va) - np.array(vb))),
                wilcoxon=wc,
            )
        holm = _holm_adjust(raw_p)
        for other in paired[focus]:
            paired[focus][other]["p_holm"] = holm[other]
    return dict(arms=arm_stats, paired=paired)


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 1.3: Level 3 19D Concorde-MDO-v2 Unified Benchmark & 6 Ablations")
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--seed", type=int, default=20261226)
    args = ap.parse_args()

    t0 = time.perf_counter()
    val_dir = HERE / "validation"
    frozen_dir = HERE / "runs" / "frozen"
    val_dir.mkdir(parents=True, exist_ok=True)
    frozen_dir.mkdir(parents=True, exist_ok=True)

    c_val = CONCORDE_V2_DIR / "validation"
    surr_path = c_val / "stage2_aero_boom_gp_16d.json"
    surr = ConcordeV2Surrogate16D.load(surr_path)
    suite = json.loads((c_val / "tasks_172_concorde_v2.json").read_text(encoding="utf-8"))
    archived_l3 = json.loads((c_val / "stage2_msca_v2_benchmark_v2.json").read_text(encoding="utf-8"))

    def _make_envs(td_list):
        return [
            SurrogateTaskEnvV2(
                td, surr,
                ref_fuel_kg=(float(td["source_stats"]["best_source_fuel_kg"])
                             if (td.get("source_stats", {}).get("best_source_fuel_kg") or 0) > 1000.0 else 75000.0),
            )
            for td in td_list
        ]

    train_envs = _make_envs(suite["splits"]["Train_96"])
    val_envs = _make_envs(suite["splits"]["Val_24"])
    id_envs = _make_envs(suite["splits"]["Test_ID_24"])
    ood_envs = _make_envs(suite["splits"]["Test_OOD_16"])
    fa_envs = _make_envs(suite["splits"]["Test_FastAdapt_12"])
    test_52 = id_envs + ood_envs + fa_envs

    probe_ref_U = sample_l0_valid_sobol_19d(256, args.seed + 1111, dim=19)
    probe_bank_U = sample_l0_valid_sobol_19d(160, args.seed + 4242, dim=19)

    with ProcessPoolExecutor(max_workers=args.workers, initializer=_init_surr_worker, initargs=(str(surr_path),)) as pool:
        env_by_id = {e.task_id: e for e in (val_envs + test_52)}
        for tid, rf in pool.map(_worker_refine_ref, [(e.td, e.ref_fuel_kg, probe_ref_U) for e in (val_envs + test_52)]):
            env_by_id[tid].ref_fuel_kg = rf

        print("[STAGE 1.3 L3-19D] Building Train_96 replay & source banks (16 cores)...", flush=True)
        raw_res = list(pool.map(_worker_train96_one, [(ti, e.td, e.ref_fuel_kg, probe_bank_U, args.seed) for ti, e in enumerate(train_envs)]))
        raw_res.sort(key=lambda z: z[0])
        raw_bank = [r for _, r in raw_res]
        bank, source_bank = _attach_loo_prior_19d(raw_bank, sigma_x=0.20)
        (frozen_dir / "source_bank_concorde19d.json").write_text(json.dumps(source_bank, indent=1), encoding="utf-8")

        # Strict Val_24 selection over cl_weight in (0.0, 0.5, 1.0)
        val_grid = []
        best_full = None
        for cw in (0.0, 0.5, 1.0):
            rc = train_19d_unified_variant(
                bank, val_envs, source_bank, f"MSCA_Unified_cw{cw}", pool,
                cl_weight=cw, sigma_x=0.20, seed=args.seed + 21,
            )
            val_grid.append(dict(cl_weight=cw, val_score=rc["val_score"], p_ann=rc["learned_p_ann"], w_prior=rc["learned_w_prior"]))
            if best_full is None or rc["val_score"] < best_full["val_score"]:
                best_full = rc
        cw_best = best_full["cfg"]["cl_weight"]
        print(f"  [VAL-24 SELECT 19D] grid={val_grid} -> winner cl_weight={cw_best} (val={best_full['val_score']}, p_ann={best_full['learned_p_ann']}, w_prior={best_full['learned_w_prior']})", flush=True)

        # Freeze winning 19D checkpoint for Stage 2A Live SU2!
        sha_19d = save_unified_checkpoint(frozen_dir / "msca_unified_concorde19d.pt", best_full["best_epoch"], best_full["model"], best_full["cfg"], extra=dict(val_grid=val_grid))
        print(f"  [FROZEN 19D] msca_unified_concorde19d.pt SHA256={sha_19d}", flush=True)

        # Train component ablations with same val-selected cl_weight
        r_noprior = train_19d_unified_variant(bank, val_envs, source_bank, "MSCA_PolicyAnneal", pool, use_kernel_prior=False, cl_weight=cw_best, seed=args.seed + 22)
        r_noann = train_19d_unified_variant(bank, val_envs, source_bank, "MSCA_Uni_NoAnneal", pool, use_anneal=False, cl_weight=cw_best, seed=args.seed + 23)
        r_nosg = train_19d_unified_variant(bank, val_envs, source_bank, "MSCA_Uni_NoShiftGuard", pool, use_shift_guard=False, cl_weight=cw_best, seed=args.seed + 24)
        r_nofilm = train_19d_unified_variant(bank, val_envs, source_bank, "MSCA_Uni_NoFiLM", pool, use_film=False, cl_weight=cw_best, seed=args.seed + 25)
        r_scalar = train_19d_unified_variant(bank, val_envs, source_bank, "MSCA_Uni_ScalarFeas", pool, constraint_mode="scalar_feas", cl_weight=cw_best, seed=args.seed + 26)

        # Main 52 tasks x 3 seeds for 4 new unified arms (logging rich traces on seed=401 for fig08!)
        main_specs = [
            ("MSCA_Unified",        best_full, None),
            ("MSCA_PolicyAnneal",   r_noprior, None),
            ("WarmStart_MSCA",      best_full, None),
            ("MSCA_Unified_Frozen", best_full, 0),
        ]
        trace_ids = {id_envs[0].task_id, ood_envs[0].task_id, ood_envs[8].task_id} | {e.task_id for e in fa_envs}
        main_jobs = [
            (e.td, e.ref_fuel_kg, aname, sd, r["cfg"], r["state_dict"], source_bank, 0.20, k_ov,
             bool(sd == SEEDS_MAIN[0] and e.task_id in trace_ids and aname in ("MSCA_Unified", "WarmStart_MSCA")))
            for e in test_52 for sd in SEEDS_MAIN for (aname, r, k_ov) in main_specs
        ]
        print(f"[STAGE 1.3 L3-19D] Running {len(main_jobs)} main unified episodes across 52 tasks x 3 seeds...", flush=True)
        new_main_eps = list(pool.map(_worker_run_19d_ep, main_jobs))

        # 6-Group Ablations on Rep_32 x 2 seeds
        rep_id = id_envs[0::2][:12]
        rep_ood = [e for ring in ("OOD_A_LowMach", "OOD_B_HighMach", "OOD_C_LowBoom", "OOD_D_Corner")
                   for e in [x for x in ood_envs if x.stratum == ring][:2]]
        rep_32 = rep_id + rep_ood + fa_envs
        rep_ids = {e.task_id for e in rep_32}

        abl_specs = [
            ("MSCA_Uni_NoAnneal",     r_noann,  None),
            ("MSCA_Uni_NoShiftGuard", r_nosg,   None),
            ("MSCA_Uni_NoFiLM",       r_nofilm, None),
            ("MSCA_Uni_ScalarFeas",   r_scalar, None),
        ]
        abl_jobs = [
            (e.td, e.ref_fuel_kg, aname, sd, r["cfg"], r["state_dict"], source_bank, 0.20, k_ov, False)
            for e in rep_32 for sd in SEEDS_ABL for (aname, r, k_ov) in abl_specs
        ]
        print(f"[STAGE 1.3 L3-19D] Running {len(abl_jobs)} component ablation episodes on Rep_32 x 2 seeds...", flush=True)
        new_abl_eps = list(pool.map(_worker_run_19d_ep, abl_jobs))

    traces = [
        dict(task_id=e["task_id"], split=e["split"], stratum=e["stratum"], arm=e["arm"], weight_trace=e.pop("weight_trace"))
        for e in new_main_eps if "weight_trace" in e
    ]

    # Merge read-only with #38 archived baselines!
    arch_eps = archived_l3["per_episode_compact"]
    all_main_eps = arch_eps + new_main_eps
    by_split = {
        "All_52": summarize_l3(all_main_eps),
        "Test_ID_24": summarize_l3(all_main_eps, split_filter="Test_ID_24"),
        "Test_OOD_16": summarize_l3(all_main_eps, split_filter="Test_OOD_16"),
        "Test_FastAdapt_12": summarize_l3(all_main_eps, split_filter="Test_FastAdapt_12"),
    }
    # Preserve exact archived curves for old baselines
    for sp_k in by_split:
        arch_sp = archived_l3["by_split"][sp_k]["arms"]
        for a_name, a_dat in arch_sp.items():
            if a_name in by_split[sp_k]["arms"] and by_split[sp_k]["arms"][a_name]["pen_gap_curve"] is None:
                by_split[sp_k]["arms"][a_name]["pen_gap_curve"] = a_dat.get("pen_gap_curve")

    ood_by_ring = {
        ring: summarize_l3(all_main_eps, stratum_filter=ring)
        for ring in ("OOD_A_LowMach", "OOD_B_HighMach", "OOD_C_LowBoom", "OOD_D_Corner")
    }
    fa_by_shift = {
        sh: summarize_l3(all_main_eps, split_filter="Test_FastAdapt_12", stratum_filter=sh)
        for sh in ("hot_high", "tsfc_plus8", "cg_half_trim")
    }

    rep_eps = (
        [e for e in all_main_eps if e["task_id"] in rep_ids and e["seed"] in SEEDS_ABL and e["arm"] in ("LogCEI", "WarmStart_CEI", "MSCA_v2_Adapted", "MSCA_Unified", "MSCA_PolicyAnneal", "MSCA_Unified_Frozen", "WarmStart_MSCA")]
        + new_abl_eps
    )
    abl_by_split = {
        "Rep_32": summarize_l3(rep_eps),
        "Rep_ID_12": summarize_l3(rep_eps, split_filter="Test_ID_24"),
        "Rep_OOD_8": summarize_l3(rep_eps, split_filter="Test_OOD_16"),
        "Rep_FastAdapt_12": summarize_l3(rep_eps, split_filter="Test_FastAdapt_12"),
    }

    print("\n--- LEVEL 3 19D CONCORDE SCOREBOARD (52 Tasks x 3 Seeds, B=40 Pen Gap % & Hit) ---", flush=True)
    for sp_k in ("Test_ID_24", "Test_OOD_16", "Test_FastAdapt_12", "All_52"):
        print(f"  -- {sp_k} --", flush=True)
        for arm in ("SCBO", "LogCEI", "RGPE_Transfer_cEI", "MSCA_v2_Adapted", "MSCA_PolicyAnneal", "MSCA_Unified_Frozen", "MSCA_Unified", "WarmStart_CEI", "WarmStart_MSCA"):
            st = by_split[sp_k]["arms"].get(arm)
            if st:
                print(f"    {arm:20s}: hit={st['hit_rate']*100:5.1f}% | ff={st['first_feas_pen_mean']:5.2f} | B20={st['b20_pen_gap_mean']:6.2f}% | B40={st['b40_pen_gap_mean']:6.2f}% | aborts={st['ws_aborted_total']}", flush=True)

    out_doc = dict(
        schema="msca_unified_stage1_l3_concorde19d_v1",
        generated_at=gpa.now_iso(),
        seed=args.seed,
        total_wall_s=round(time.perf_counter() - t0, 2),
        reused_baseline_file=str(c_val / "stage2_msca_v2_benchmark_v2.json"),
        val_selection_grid=val_grid,
        frozen_ckpt=dict(
            path="runs/frozen/msca_unified_concorde19d.pt", sha256=sha_19d,
            val_score=best_full["val_score"], learned_alphas=best_full["learned_alphas"],
            learned_p_ann=best_full["learned_p_ann"], learned_w_prior=best_full["learned_w_prior"],
            cl_weight=cw_best,
        ),
        by_split=by_split,
        ood_by_ring=ood_by_ring,
        fast_adapt_by_shift=fa_by_shift,
        ablations_rep32=abl_by_split,
        online_traces=traces,
        new_episodes_compact=[{k: v for k, v in e.items() if k != "best_gap_curve"} for e in new_main_eps],
    )
    out_p = val_dir / "stage1_l3_concorde19d_unified.json"
    out_p.write_text(json.dumps(out_doc, indent=2), encoding="utf-8")
    print(f"\n[STAGE 1.3 COMPLETE] Saved {out_p} ({out_doc['total_wall_s']}s)", flush=True)


if __name__ == "__main__":
    main()
