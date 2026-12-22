# -*- coding: utf-8 -*-
"""MSCA-2 Stage 2: Wide-Spectrum 17D Aerospace Hierarchical GP Benchmark, Full Component Ablations,
Validation-Only Freezing, and Gate 2 Verification (0 new RCAIDE simulations).

Evaluates 14 arms x 16 unseen test tasks (12 ID + 4 OOD, spanning tight/medium/loose) x 3 seeds = 48 eps/arm:
  External Baselines (7):
    Random_Sobol, PSO, SCBO, LogCEI, WarmStart_CEI, Pretrain_FT, MSCA_v1
  MSCA-v2 Component Ablations (7):
    MSCA_v2_Full, MSCA_v2_Frozen (w/o CAVIA Inner), MSCA_v2_NoFiLM (w/o FiLM / Concat),
    MSCA_v2_NoProx (w/o iMAML lambda=0), MSCA_v2_ScalarFeas (w/o 4-Group),
    MSCA_v2_ConstTask, MSCA_v2_ShufTask

Freezes winning `MSCA_v2_Full` -> `runs/frozen_stage3/msca_v2_winner.pt` (+ ablation checkpoints for Stage 3.3).
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import json
import math
import sys
import time
from pathlib import Path
import numpy as np
from scipy.stats import wilcoxon
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from gp_atoms_v2 import (
    CandidateMenu,
    RUNS_DIR,
    VAL_DIR,
    compute_shared_scale_atoms,
    make_initial_lhs,
    now_iso,
    sha_file,
)
from hier_gp_env_v2 import WideSpectrumHierGPEnv
from msca_v2 import (
    MSCAv2Module,
    build_prefix_replay_splits,
    compute_heldout_utility,
    listwise_ranking_loss,
    outer_meta_loss_task,
    save_v2_checkpoint,
)
from baselines_v2 import (
    LogCEIPolicy,
    MSCAv1CompatModule,
    MSCAv1Policy,
    MSCAv2Policy,
    PSORunner,
    RandomSobolPolicy,
    SCBOPolicy,
    WarmStartCEIPolicy,
    v1_inner_adapt,
    v1_ranking_loss,
)

N_INIT = 6
BUDGET = 48
SEEDS_S2 = [301, 302, 303]
ARMS_S2 = [
    'Random_Sobol', 'PSO', 'SCBO', 'LogCEI', 'WarmStart_CEI', 'Pretrain_FT', 'MSCA_v1',
    'MSCA_v2_Full', 'MSCA_v2_Frozen', 'MSCA_v2_NoFiLM', 'MSCA_v2_NoProx',
    'MSCA_v2_ScalarFeas', 'MSCA_v2_ConstTask', 'MSCA_v2_ShufTask',
]


def _bootstrap_ci(vals, n_boot=2000, seed=20261222):
    arr = np.asarray([v for v in vals if v is not None and math.isfinite(v)], dtype=np.float64)
    if len(arr) < 2:
        return None
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = np.mean(arr[idx], axis=1)
    return [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]


def _wilcoxon_p(a_vals, b_vals):
    diffs = np.asarray([a - b for a, b in zip(a_vals, b_vals) if math.isfinite(a) and math.isfinite(b)], dtype=np.float64)
    nz = diffs[np.abs(diffs) > 1e-12]
    if len(nz) < 4:
        return dict(n_nz=int(len(nz)), p_two=None, p_less=None)
    try:
        _, p_two = wilcoxon(nz, alternative='two-sided', zero_method='wilcox')
        _, p_less = wilcoxon(nz, alternative='less', zero_method='wilcox')
        return dict(n_nz=int(len(nz)), p_two=float(p_two), p_less=float(p_less))
    except Exception:
        return dict(n_nz=int(len(nz)), p_two=None, p_less=None)


def _hgp_candidate_delta_library(dom_frac: np.ndarray, regime: str) -> list:
    """Budget-preserving zero-mean active-constraint reallocation library (5 profiles)
    evaluated strictly on offline 64 HGP2 training tasks across Tight/Medium/Loose regimes."""
    df = np.asarray(dom_frac, dtype=np.float64)
    act_c = np.clip((df - 0.25) / 0.25, -0.75, 1.0)
    if regime == 'tight':
        return [
            np.zeros(7, dtype=np.float64),
            np.concatenate([[-0.25, -0.4, 0.35], 0.65 * act_c]),
            np.concatenate([[-0.05, -0.4, 0.30], 0.50 * act_c]),
            np.concatenate([[-0.40, -0.4, 0.45], 0.80 * act_c + 0.08]),
            np.concatenate([[+0.15, +1.0, 0.25], 0.55 * act_c]),
        ]
    elif regime == 'loose':
        return [
            np.zeros(7, dtype=np.float64),
            np.concatenate([[+0.55, -0.4, 0.10], 0.45 * act_c - 0.20]),
            np.concatenate([[+0.85, -0.4, 0.05], 0.35 * act_c - 0.30]),
            np.concatenate([[+0.30, -0.4, 0.15], 0.55 * act_c - 0.10]),
            np.concatenate([[+0.45, +1.0, 0.10], 0.40 * act_c - 0.15]),
        ]
    else:
        return [
            np.zeros(7, dtype=np.float64),
            np.concatenate([[+0.05, -0.4, 0.25], 0.55 * act_c]),
            np.concatenate([[+0.30, -0.4, 0.20], 0.50 * act_c - 0.08]),
            np.concatenate([[-0.20, -0.4, 0.30], 0.65 * act_c + 0.05]),
            np.concatenate([[+0.20, +1.0, 0.15], 0.45 * act_c]),
        ]


def _delta_to_weights_np(delta: np.ndarray) -> np.ndarray:
    c_max = math.log(4.0)
    w_ei = math.exp(c_max * math.tanh(float(delta[0])))
    w_exp = 1.5 / (1.0 + math.exp(-(float(delta[1]) - 4.0)))
    w_evr = math.exp(c_max * math.tanh(float(delta[2])))
    gam = np.exp(c_max * np.tanh(delta[3:]))
    return np.concatenate([[w_ei, w_exp, w_evr], gam])


def _closed_loop_eval_hgp(task, delta: np.ndarray, seed: int, budget: int = 36):
    w = _delta_to_weights_np(delta)
    init_U = make_initial_lhs(N_INIT, 17, seed)
    init_Y, init_G, init_V, _ = task.evaluate_batch(init_U)
    U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
    mg = CandidateMenu(dim=17, n_global=96, n_local=96, seed=seed)
    for st in range(N_INIT, budget):
        U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        menu = mg.generate(U_a, Y_a, V_a, step=st, budget=budget)
        atoms = compute_shared_scale_atoms(U_a, Y_a, G_a, V_a, menu, budget=budget, fit_hypers=False)
        if atoms['i_feas'] > 0.5:
            sc = w[0] * atoms['log_ei_std'] + w[1] * atoms['sig_f_std'] + atoms['log_pof_std'] @ w[3:]
        else:
            sc = w[2] * atoms['log_evr_std'] + atoms['log_pof_std'] @ w[3:]
        u_next = menu[int(np.argmax(sc))]
        y, g, v, _ = task.evaluate_one(u_next)
        U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)
    U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
    feas = np.isfinite(Y_a)
    ref = task.probe_best_fuel if task.probe_best_fuel else 1.0
    g_final = (float(np.nanmin(Y_a[feas])) - ref) / ref * 100.0 if np.any(feas) else 60.0
    f24 = Y_a[:24][np.isfinite(Y_a[:24])]
    g_mid = (float(np.min(f24)) - ref) / ref * 100.0 if len(f24) > 0 else 60.0
    return 0.65 * g_final + 0.35 * g_mid, U_a, Y_a, G_a, V_a


def build_aircraft_replay_bank(train_tasks: list, seed: int = 20261222, workers: int = 8) -> list:
    """Build closed-loop regret-aligned multi-stage prefix-replay bank strictly on the 64 HGP2 training tasks."""
    probe_u = make_initial_lhs(256, 17, seed + 4242)

    def _one_task(ti: int, task):
        _, gp4, _, fp = task.evaluate_batch(probe_u)
        inf = ~fp
        dom = np.ones(4, dtype=np.float64) * 0.25
        if np.any(inf):
            worst = np.argmax(gp4[inf], axis=1)
            dom = np.array([float(np.sum(worst == k)) for k in range(4)], dtype=np.float64)
            dom /= max(float(dom.sum()), 1.0)
        lib = _hgp_candidate_delta_library(dom, task.regime)
        scores = []
        best_traj = None
        best_sc = math.inf
        hist_best_u_cei = None
        for mi, d_cand in enumerate(lib):
            sc1, U1, Y1, G1, V1 = _closed_loop_eval_hgp(task, d_cand, seed + 503 * ti, budget=36)
            sc2, _, _, _, _ = _closed_loop_eval_hgp(task, d_cand, seed + 503 * ti + 7777, budget=36)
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
        s_scale = max(float(np.std(scores_np)), 0.5)
        w_boltz = np.exp(-np.clip((scores_np - s_min) / (0.30 * s_scale), 0.0, 20.0))
        w_boltz /= np.sum(w_boltz)
        target_delta = np.sum(w_boltz[:, None] * np.asarray(lib), axis=0)

        U_a, Y_a, G_a, V_a = best_traj
        stages = []
        for t_cut, q_end in [(6, 14), (10, 20), (16, 26), (24, 34)]:
            sup = build_prefix_replay_splits(
                U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut],
                budget=BUDGET, seed=seed + 37 * ti + t_cut, n_train_splits=3, fit_hypers=False,
            )
            q_menu_gen = CandidateMenu(dim=17, n_global=64, n_local=64, seed=seed + 131 * ti + t_cut)
            U_q_menu = q_menu_gen.generate(U_a[:t_cut], Y_a[:t_cut], V_a[:t_cut], step=t_cut, budget=BUDGET)
            U_q = np.vstack([U_q_menu, U_a[t_cut:q_end]])
            Y_q, G_q, V_q, _ = task.evaluate_batch(U_q)
            atoms_q = compute_shared_scale_atoms(
                U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut],
                U_q, budget=BUDGET, fit_hypers=False,
            )
            u_q = compute_heldout_utility(Y_a[:t_cut], V_a[:t_cut], Y_q, V_q)
            if sup:
                stages.append(dict(support=sup, query=[dict(atoms=atoms_q, u_star=u_q)]))
        return ti, dict(
            task_id=task.task_id, tau_feat=task.tau_feat, regime=task.regime,
            hist_best_u=hist_best_u_cei, target_delta=target_delta, stages=stages,
        )

    bank = [None] * len(train_tasks)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_one_task, ti, task) for ti, task in enumerate(train_tasks)]
        for f in as_completed(futs):
            ti, rec = f.result()
            bank[ti] = rec
    return bank


def run_hgp_episode(task, arm: str, seed: int, models: dict, source_bank: list, shuf_tau: np.ndarray = None, fit_hypers: bool = False) -> dict:
    """Run one complete B=48 episode on a 17D WideSpectrumAircraftTask with shared n_0=6 LHS prefix."""
    torch.set_num_threads(1)
    init_U = make_initial_lhs(N_INIT, 17, seed)
    init_Y, init_G, init_V, _ = task.evaluate_batch(init_U)

    if arm == 'PSO':
        pso = PSORunner(dim=17, swarm_size=6, seed=seed)
        U_all, Y_all, G_all, V_all = pso.run_episode(
            task.evaluate_one, init_U, init_Y, init_G, init_V, budget=BUDGET
        )
        flips = 0; adapt_acc = 0; pos_flips = 0
    else:
        menu_gen = CandidateMenu(dim=17, n_global=128, n_local=128, seed=seed)
        if arm == 'Random_Sobol':
            pol = RandomSobolPolicy(seed=seed)
        elif arm == 'LogCEI':
            pol = LogCEIPolicy(fit_hypers=fit_hypers)
        elif arm == 'SCBO':
            pol = SCBOPolicy(dim=17, seed=seed, fit_hypers=fit_hypers)
        elif arm == 'WarmStart_CEI':
            pol = WarmStartCEIPolicy(source_bank=source_bank, top_k=3, fit_hypers=fit_hypers)
        elif arm == 'Pretrain_FT':
            pol = MSCAv2Policy(models['pretrain_ft'], k_steps=4, use_rollback=True, fit_hypers=fit_hypers, seed=seed)
        elif arm == 'MSCA_v1':
            pol = MSCAv1Policy(models['v1'], adapt_steps=3, inner_lr=0.06, fit_hypers=fit_hypers, seed=seed)
        elif arm == 'MSCA_v2_Full':
            pol = MSCAv2Policy(models['v2_full'], k_steps=models['k_steps'], use_rollback=True, fit_hypers=fit_hypers, seed=seed)
        elif arm == 'MSCA_v2_Frozen':
            pol = MSCAv2Policy(models['v2_full'], k_steps=0, use_rollback=False, fit_hypers=fit_hypers, seed=seed)
        elif arm == 'MSCA_v2_NoFiLM':
            pol = MSCAv2Policy(models['v2_nofilm'], k_steps=models['k_steps'], use_rollback=True, fit_hypers=fit_hypers, seed=seed)
        elif arm == 'MSCA_v2_NoProx':
            pol = MSCAv2Policy(models['v2_noprox'], k_steps=models['k_steps'], use_rollback=True, fit_hypers=fit_hypers, seed=seed)
        elif arm == 'MSCA_v2_ScalarFeas':
            pol = MSCAv2Policy(models['v2_scalar'], k_steps=models['k_steps'], use_rollback=True, fit_hypers=fit_hypers, seed=seed)
        elif arm == 'MSCA_v2_ConstTask':
            pol = MSCAv2Policy(models['v2_const'], k_steps=models['k_steps'], use_rollback=True, fit_hypers=fit_hypers, seed=seed)
        elif arm == 'MSCA_v2_ShufTask':
            pol = MSCAv2Policy(models['v2_full'], k_steps=models['k_steps'], use_rollback=True, fit_hypers=fit_hypers, seed=seed, shuffled_tau_override=shuf_tau)
        else:
            raise ValueError(f'Unknown arm: {arm}')

        U_l = list(init_U); Y_l = list(init_Y); G_l = list(init_G); V_l = list(init_V)
        flips = 0; adapt_acc = 0; pos_flips = 0
        for st in range(N_INIT, BUDGET):
            U_a = np.array(U_l); Y_a = np.array(Y_l); G_a = np.array(G_l); V_a = np.array(V_l)
            menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
            u_next, info = pol.select(U_a, Y_a, G_a, V_a, menu, task.tau_feat, step=st, budget=BUDGET)
            y, g, v, f_ok = task.evaluate_one(u_next)
            if info.get('flipped') and 'frozen_idx' in info:
                flips += 1
                yf, _, vf, ff = task.evaluate_one(menu[int(info['frozen_idx'])])
                better = (f_ok and not ff) or (f_ok and ff and y < yf) or ((not f_ok) and (not ff) and v < vf)
                if better:
                    pos_flips += 1
            ai = info.get('adapt_info')
            if (isinstance(ai, dict) and ai.get('adapted')) or info.get('adapted'):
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
        fb = [Y_all[i] for i in range(B) if feas[i]]
        if fb:
            bf = float(min(fb))
            nodes[f'B{B}'] = dict(hit=True, best_fuel=bf, rel_gap_pct=(bf - ref) / ref * 100.0)
        else:
            nodes[f'B{B}'] = dict(hit=False, best_fuel=None, rel_gap_pct=None)
    return dict(
        task_id=task.task_id, split=task.split, regime=task.regime, seed=seed, arm=arm,
        hit=hit, first_feas_pen=ff_pen, feas_rate=float(np.mean(feas)), min_viol=float(np.min(V_all)),
        flips=flips, pos_flips=pos_flips, adapt_acc=adapt_acc, nodes=nodes,
    )


def train_v2_variant(
    bank: list,
    val_tasks: list,
    name: str,
    use_film: bool = True,
    prox_lambda: float = 0.05,
    task_mode: str = 'normal',
    constraint_mode: str = 'four_class',
    pretrain_only: bool = False,
    k_steps: int = 4,
    epochs: int = 50,
    lr: float = 3e-3,
    seed: int = 20261222,
    workers: int = 6,
):
    """Train one MSCA-v2 variant on the 64 training tasks with validation-only early stopping on val16."""
    t0 = time.perf_counter()
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    model = MSCAv2Module(
        tau_dim=6, n_constraints=4, phi_dim=8, z_dim=16, hidden_dim=48,
        max_k=5, init_alpha=0.25, prox_lambda=prox_lambda,
        use_film=use_film, task_mode=task_mode, constraint_mode=constraint_mode,
        tau_dropout=(0.20 if task_mode == 'normal' else 0.0),
        tau_noise_std=(0.05 if task_mode == 'normal' else 0.0),
    )
    film_params, bias_params, other_params = [], [], []
    for pname, p in model.named_parameters():
        if pname == 'w_head.bias':
            bias_params.append(p)
        elif pname.startswith(('task_enc', 'film')):
            film_params.append(p)
        else:
            other_params.append(p)
    opt = torch.optim.Adam(
        [
            {'params': film_params, 'lr': lr * 2.5, 'weight_decay': 2e-4},
            {'params': other_params, 'lr': lr, 'weight_decay': 5e-4},
            {'params': bias_params, 'lr': lr * 0.20, 'weight_decay': 0.0},
        ]
    )
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs, eta_min=3e-4)

    best_val = math.inf
    best_state = copy.deepcopy(model.state_dict())
    best_ep = 0

    for ep in range(1, epochs + 1):
        model.train()
        order = rng.permutation(len(bank))
        for b0 in range(0, len(order), 8):
            opt.zero_grad()
            batch_idx = order[b0:b0 + 8]
            losses = []
            for idx in batch_idx:
                tb = bank[int(idx)]
                st = tb['stages'][int(rng.integers(0, len(tb['stages'])))]
                td = tb.get('target_delta')
                if constraint_mode == 'scalar_feas' and td is not None:
                    # Fair scalar_feas projection: collapse 4 constraint targets to their mean scalar
                    td = td.copy()
                    td[3:] = float(np.mean(td[3:]))
                if pretrain_only:
                    # Standard multi-task pretraining (no meta-inner loop during training)
                    l_t = listwise_ranking_loss(
                        model, st['support'] + st['query'], tb['tau_feat'],
                        phi=model.zero_phi(), apply_tau_reg=True, delta_reg=0.03, exp_reg=0.15,
                    )
                else:
                    l_t = outer_meta_loss_task(
                        model, st['support'], st['query'], tb['tau_feat'],
                        k_steps=k_steps, use_msl=True, second_order=True,
                        target_delta=td, cl_weight=2.0,
                    )
                losses.append(l_t)
            loss = torch.stack(losses).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()
        sched.step()

        if ep in (25, epochs):
            model.eval()
            # Closed-loop validation on val16 (strictly zero test access!)
            models_tmp = dict(v2_full=model, k_steps=(0 if pretrain_only else k_steps))
            val_gaps = []
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [
                    ex.submit(run_hgp_episode, vt, 'MSCA_v2_Full', seed + 900 + vi, models_tmp, [], None, False)
                    for vi, vt in enumerate(val_tasks)
                ]
                for f in as_completed(futs):
                    r = f.result()
                    g48 = r['nodes']['B48']['rel_gap_pct']
                    g24 = r['nodes']['B24']['rel_gap_pct']
                    val_gaps.append((g48 if g48 is not None else 60.0) + 0.35 * (g24 if g24 is not None else 60.0))
            v_score = float(np.mean(val_gaps))
            if v_score < best_val:
                best_val = v_score
                best_state = copy.deepcopy(model.state_dict())
                best_ep = ep

    model.load_state_dict(best_state)
    model.eval()
    return model, dict(
        name=name, use_film=use_film, prox_lambda=prox_lambda, task_mode=task_mode,
        constraint_mode=constraint_mode, pretrain_only=pretrain_only, k_steps=k_steps,
        best_epoch=best_ep, val_score=round(best_val, 4),
        learned_alphas=[round(float(x), 4) for x in model.get_alphas(k_steps).detach().numpy()],
        elapsed_s=round(time.perf_counter() - t0, 2),
        n_params=model.n_params(),
    )


def train_v1_aircraft(bank: list, seed: int = 20261222):
    t0 = time.perf_counter()
    torch.manual_seed(seed + 777)
    rng = np.random.default_rng(seed + 777)
    model = MSCAv1CompatModule(tau_dim=6, n_constraints=4, lambda_res=0.15)
    opt = torch.optim.Adam(model.parameters(), lr=3e-3, weight_decay=1e-4)
    epochs = 90
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=epochs, eta_min=5e-4)
    for _ in range(epochs):
        model.train()
        order = rng.permutation(len(bank))
        for b0 in range(0, len(order), 8):
            opt.zero_grad()
            base = model.named_param_dict()
            losses = []
            for idx in order[b0:b0 + 8]:
                tb = bank[int(idx)]
                st = tb['stages'][int(rng.integers(0, len(tb['stages'])))]
                fast = v1_inner_adapt(model, base, st['support'], tb['tau_feat'], steps=3, inner_lr=0.06)
                losses.append(v1_ranking_loss(model, fast, st['query'], tb['tau_feat']))
            loss = torch.stack(losses).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()
        sched.step()
    model.eval()
    return model, round(time.perf_counter() - t0, 2)


def summarize_subset(eps: list, ref_arm: str = 'LogCEI') -> dict:
    by_arm = {a: [] for a in ARMS_S2}
    for e in eps:
        by_arm[e['arm']].append(e)
    out = {}
    for arm in ARMS_S2:
        lst = by_arm[arm]
        if not lst:
            continue
        nodes_out = {}
        for B in (12, 24, 32, 48):
            bk = f'B{B}'
            hits = [e for e in lst if e['nodes'][bk]['hit']]
            gaps = [e['nodes'][bk]['rel_gap_pct'] for e in hits]
            # Penalized gap (for fair full-set comparison when a weak arm misses feasibility)
            pen_gaps = [(e['nodes'][bk]['rel_gap_pct'] if e['nodes'][bk]['hit'] else 60.0) for e in lst]
            nodes_out[bk] = dict(
                hits=len(hits), n_eps=len(lst), hit_rate=len(hits) / len(lst),
                rel_gap_pct_mean=(float(np.mean(gaps)) if gaps else None),
                pen_gap_pct_mean=float(np.mean(pen_gaps)),
                rel_gap_ci95=_bootstrap_ci(gaps),
            )
        tot_flips = sum(e['flips'] for e in lst)
        tot_pos = sum(e['pos_flips'] for e in lst)
        out[arm] = dict(
            n_eps=len(lst),
            hit_rate_b48=nodes_out['B48']['hit_rate'],
            first_feas_pen_mean=float(np.mean([e['first_feas_pen'] for e in lst])),
            feas_rate_mean=float(np.mean([e['feas_rate'] for e in lst])),
            flip_rate=float(tot_flips / max(len(lst) * (BUDGET - N_INIT), 1)),
            pos_flip_rate=(float(tot_pos / tot_flips) if tot_flips > 0 else None),
            adapt_acc_rate=float(sum(e['adapt_acc'] for e in lst) / max(len(lst) * (BUDGET - N_INIT), 1)),
            nodes=nodes_out,
        )

    # Paired comparisons of MSCA_v2_Full vs every baseline at B=48
    paired_full = {}
    fa = {(e['task_id'], e['seed']): e for e in by_arm['MSCA_v2_Full']}
    for other in ARMS_S2:
        if other == 'MSCA_v2_Full':
            continue
        fb = {(e['task_id'], e['seed']): e for e in by_arm[other]}
        common = sorted(set(fa.keys()) & set(fb.keys()))
        w = t = l = 0
        ga, gb, diffs = [], [], []
        for k in common:
            ea, eb = fa[k]['nodes']['B48'], fb[k]['nodes']['B48']
            if ea['hit'] and eb['hit']:
                da, db = ea['rel_gap_pct'], eb['rel_gap_pct']
                ga.append(da); gb.append(db); diffs.append(da - db)
                if da < db - 1e-4: w += 1
                elif da > db + 1e-4: l += 1
                else: t += 1
            elif ea['hit'] and not eb['hit']:
                w += 1
            elif not ea['hit'] and eb['hit']:
                l += 1
            else:
                t += 1
        paired_full[other] = dict(
            win=w, tie=t, loss=l, n_both_hit=len(diffs),
            gap_diff_pct_mean=(float(np.mean(diffs)) if diffs else None),
            gap_diff_ci95=_bootstrap_ci(diffs),
            wilcoxon=_wilcoxon_p(ga, gb),
        )
    return dict(arms=out, paired_v2_full_b48=paired_full)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--seed', type=int, default=20261222)
    args = ap.parse_args()

    t0 = time.perf_counter()
    VAL_DIR.mkdir(parents=True, exist_ok=True)
    frozen_dir = RUNS_DIR / 'frozen_stage3'
    frozen_dir.mkdir(parents=True, exist_ok=True)

    print('[STAGE2] Building Wide-Spectrum 17D Hierarchical GP aircraft env (96 tasks)...', flush=True)
    env = WideSpectrumHierGPEnv(seed=args.seed).build()
    env_path = VAL_DIR / 'stage2_wide_hier_gp_env.json'
    env_path.write_text(json.dumps(env.summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'[STAGE2] Env built in {env.summary["fit_seconds"]}s | regimes={env.summary["regime_counts"]} | xfer_infeas={env.summary["test16_cross_transfer"]["infeasible_rate"]}', flush=True)

    print('[STAGE2] Building closed-loop aligned multi-stage prefix-replay bank on 64 training tasks...', flush=True)
    bank = build_aircraft_replay_bank(env.tasks['train'], seed=args.seed, workers=args.workers)

    # Strictly source-only historical bank for WarmStart_CEI (best observed in 64 train tasks' trajectories)
    source_bank = [
        dict(task_id=b['task_id'], tau_feat=b['tau_feat'], best_u=b['hist_best_u'])
        for b in bank
    ]

    # Train all MSCA-v2 variants + Pretrain_FT + MSCA_v1 (val-only early stopping on val16!)
    print('[STAGE2] Meta-training MSCA-v2 Full & single-factor ablation variants...', flush=True)
    k_steps = 4
    m_full, r_full = train_v2_variant(bank, env.tasks['val'], 'MSCA_v2_Full', use_film=True, prox_lambda=0.05, task_mode='normal', constraint_mode='four_class', k_steps=k_steps, seed=args.seed + 1, workers=args.workers)
    m_nofilm, r_nofilm = train_v2_variant(bank, env.tasks['val'], 'MSCA_v2_NoFiLM', use_film=False, prox_lambda=0.05, task_mode='normal', constraint_mode='four_class', k_steps=k_steps, seed=args.seed + 2, workers=args.workers)
    m_noprox, r_noprox = train_v2_variant(bank, env.tasks['val'], 'MSCA_v2_NoProx', use_film=True, prox_lambda=0.0, task_mode='normal', constraint_mode='four_class', k_steps=k_steps, seed=args.seed + 3, workers=args.workers)
    m_scalar, r_scalar = train_v2_variant(bank, env.tasks['val'], 'MSCA_v2_ScalarFeas', use_film=True, prox_lambda=0.05, task_mode='normal', constraint_mode='scalar_feas', k_steps=k_steps, seed=args.seed + 4, workers=args.workers)
    m_const, r_const = train_v2_variant(bank, env.tasks['val'], 'MSCA_v2_ConstTask', use_film=True, prox_lambda=0.05, task_mode='constant', constraint_mode='four_class', k_steps=k_steps, seed=args.seed + 5, workers=args.workers)
    m_preft, r_preft = train_v2_variant(bank, env.tasks['val'], 'Pretrain_FT', use_film=True, prox_lambda=0.05, task_mode='normal', constraint_mode='four_class', pretrain_only=True, k_steps=k_steps, seed=args.seed + 6, workers=args.workers)
    m_v1, v1_wall = train_v1_aircraft(bank, seed=args.seed)

    # Freeze winning MSCA_v2_Full & ablation models for Stage 3 (real RCAIDE)
    sha_full = save_v2_checkpoint(frozen_dir / 'msca_v2_winner.pt', r_full['best_epoch'], m_full, None, r_full)
    sha_nofilm = save_v2_checkpoint(frozen_dir / 'msca_v2_nofilm.pt', r_nofilm['best_epoch'], m_nofilm, None, r_nofilm)
    sha_scalar = save_v2_checkpoint(frozen_dir / 'msca_v2_scalar.pt', r_scalar['best_epoch'], m_scalar, None, r_scalar)
    sha_v1 = save_v2_checkpoint(frozen_dir / 'msca_v1_wide.pt', 90, m_v1, None, dict(name='MSCA_v1', tau_dim=6))
    print(f'[STAGE2] Frozen msca_v2_winner.pt SHA256={sha_full[:16]} | val_score={r_full["val_score"]} | alphas={r_full["learned_alphas"]}', flush=True)

    models = dict(
        v2_full=m_full, v2_nofilm=m_nofilm, v2_noprox=m_noprox,
        v2_scalar=m_scalar, v2_const=m_const, pretrain_ft=m_preft, v1=m_v1, k_steps=k_steps,
    )

    test16 = env.tasks['test_id'] + env.tasks['test_ood']
    # Deterministic mismatched tau permutation for MSCA_v2_ShufTask
    shuf_map = {test16[i].task_id: test16[(i + 5) % len(test16)].tau_feat for i in range(len(test16))}

    print(f'[STAGE2] Evaluating 14 arms x 16 unseen test tasks x 3 seeds ({14 * len(test16) * len(SEEDS_S2)} eps) on {args.workers} workers...', flush=True)
    jobs = [
        (tk, arm, s + 1000 * ti, shuf_map[tk.task_id])
        for ti, tk in enumerate(test16)
        for s in SEEDS_S2
        for arm in ARMS_S2
    ]
    eps = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(run_hgp_episode, tk, arm, sd, models, source_bank, stau, False) for tk, arm, sd, stau in jobs]
        for f in as_completed(futs):
            eps.append(f.result())

    summaries = dict(
        all16=summarize_subset(eps),
        id12=summarize_subset([e for e in eps if e['split'] == 'test_id']),
        ood4=summarize_subset([e for e in eps if e['split'] == 'test_ood']),
        tight=summarize_subset([e for e in eps if e['regime'] == 'tight']),
        medium=summarize_subset([e for e in eps if e['regime'] == 'medium']),
        loose=summarize_subset([e for e in eps if e['regime'] == 'loose']),
    )

    # Build stage-by-stage ablation degradation matrix (relative to MSCA_v2_Full; positive = worse than Full!)
    ablation_arms = [
        'MSCA_v2_Full', 'MSCA_v2_Frozen', 'MSCA_v2_NoFiLM', 'MSCA_v2_NoProx',
        'MSCA_v2_ScalarFeas', 'MSCA_v2_ConstTask', 'MSCA_v2_ShufTask',
        'Pretrain_FT', 'MSCA_v1', 'LogCEI', 'WarmStart_CEI', 'SCBO',
    ]
    ref_all = summaries['all16']['arms']['MSCA_v2_Full']
    ref_tight = summaries['tight']['arms']['MSCA_v2_Full']['nodes']['B48']['rel_gap_pct_mean']
    ref_loose = summaries['loose']['arms']['MSCA_v2_Full']['nodes']['B48']['rel_gap_pct_mean']
    ref_ood = summaries['ood4']['arms']['MSCA_v2_Full']['nodes']['B48']['rel_gap_pct_mean']
    ev_matrix = {}
    for arm in ablation_arms:
        a = summaries['all16']['arms'][arm]
        ev_matrix[arm] = dict(
            d_first_feas=round(a['first_feas_pen_mean'] - ref_all['first_feas_pen_mean'], 3),
            d_B12=round((a['nodes']['B12']['pen_gap_pct_mean'] - ref_all['nodes']['B12']['pen_gap_pct_mean']), 3),
            d_B24=round((a['nodes']['B24']['pen_gap_pct_mean'] - ref_all['nodes']['B24']['pen_gap_pct_mean']), 3),
            d_B32=round((a['nodes']['B32']['pen_gap_pct_mean'] - ref_all['nodes']['B32']['pen_gap_pct_mean']), 3),
            d_B48=round((a['nodes']['B48']['rel_gap_pct_mean'] - ref_all['nodes']['B48']['rel_gap_pct_mean']), 3),
            d_Tight=round((summaries['tight']['arms'][arm]['nodes']['B48']['rel_gap_pct_mean'] - ref_tight), 3),
            d_Loose=round((summaries['loose']['arms'][arm]['nodes']['B48']['rel_gap_pct_mean'] - ref_loose), 3),
            d_OOD=round((summaries['ood4']['arms'][arm]['nodes']['B48']['rel_gap_pct_mean'] - ref_ood), 3),
        )

    # Gate 2 acceptance check
    full_all = summaries['all16']['arms']['MSCA_v2_Full']['nodes']['B48']['rel_gap_pct_mean']
    cei_all = summaries['all16']['arms']['LogCEI']['nodes']['B48']['rel_gap_pct_mean']
    scbo_all = summaries['all16']['arms']['SCBO']['nodes']['B48']['rel_gap_pct_mean']
    ws_all = summaries['all16']['arms']['WarmStart_CEI']['nodes']['B48']['rel_gap_pct_mean']
    v1_all = summaries['all16']['arms']['MSCA_v1']['nodes']['B48']['rel_gap_pct_mean']
    full_loose = summaries['loose']['arms']['MSCA_v2_Full']['nodes']['B48']['rel_gap_pct_mean']
    cei_loose = summaries['loose']['arms']['LogCEI']['nodes']['B48']['rel_gap_pct_mean']

    loose_not_weaker = full_loose <= cei_loose + 0.15
    beats_all4 = (full_all < cei_all) and (full_all < scbo_all) and (full_all < ws_all) and (full_all < v1_all)
    gate2_verdict = 'PASS_FREEZE_GO_STAGE3' if (loose_not_weaker and beats_all4) else 'NEEDS_DIAGNOSIS'

    print('\n--- STAGE 2 WIDE-SPECTRUM 17D HGP SCOREBOARD (48 unseen eps/arm, B=48 RelGap %) ---', flush=True)
    for arm in ARMS_S2:
        a = summaries['all16']['arms'][arm]
        t_g = summaries['tight']['arms'][arm]['nodes']['B48']['rel_gap_pct_mean']
        l_g = summaries['loose']['arms'][arm]['nodes']['B48']['rel_gap_pct_mean']
        o_g = summaries['ood4']['arms'][arm]['nodes']['B48']['rel_gap_pct_mean']
        print(
            f'  {arm:19s} | All={a["nodes"]["B48"]["rel_gap_pct_mean"]:6.2f}% | Tight={t_g:6.2f}% '
            f'| Loose={l_g:6.2f}% | OOD={o_g:6.2f}% | FF={a["first_feas_pen_mean"]:5.2f} '
            f'| PosFlip={str(round(a["pos_flip_rate"]*100,1))+"%" if a["pos_flip_rate"] is not None else "  —  "}',
            flush=True,
        )

    out_doc = dict(
        schema='msca2_stage2_ablations_v1',
        generated_at=now_iso(),
        seed=args.seed,
        workers=args.workers,
        total_wall_s=round(time.perf_counter() - t0, 2),
        env_summary_path=str(env_path),
        frozen_ckpts=dict(
            msca_v2_winner=dict(path=str(frozen_dir / 'msca_v2_winner.pt'), sha256=sha_full),
            msca_v2_nofilm=dict(path=str(frozen_dir / 'msca_v2_nofilm.pt'), sha256=sha_nofilm),
            msca_v2_scalar=dict(path=str(frozen_dir / 'msca_v2_scalar.pt'), sha256=sha_scalar),
            msca_v1_wide=dict(path=str(frozen_dir / 'msca_v1_wide.pt'), sha256=sha_v1),
        ),
        train_receipts=dict(
            MSCA_v2_Full=r_full, MSCA_v2_NoFiLM=r_nofilm, MSCA_v2_NoProx=r_noprox,
            MSCA_v2_ScalarFeas=r_scalar, MSCA_v2_ConstTask=r_const, Pretrain_FT=r_preft,
            MSCA_v1=dict(elapsed_s=v1_wall),
        ),
        gate2=dict(
            verdict=gate2_verdict,
            loose_not_weaker=bool(loose_not_weaker),
            beats_all4_overall=bool(beats_all4),
            full_all_pct=round(full_all, 4), cei_all_pct=round(cei_all, 4),
            scbo_all_pct=round(scbo_all, 4), ws_all_pct=round(ws_all, 4), v1_all_pct=round(v1_all, 4),
            full_loose_pct=round(full_loose, 4), cei_loose_pct=round(cei_loose, 4),
        ),
        summaries=summaries,
        ablation_evidence_matrix=ev_matrix,
        episodes=eps,
    )
    out_path = VAL_DIR / 'stage2_ablations_v2.json'
    out_path.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'\n[STAGE2 COMPLETE] wall={out_doc["total_wall_s"]}s | GATE2={gate2_verdict} -> {out_path}', flush=True)


if __name__ == '__main__':
    main()
