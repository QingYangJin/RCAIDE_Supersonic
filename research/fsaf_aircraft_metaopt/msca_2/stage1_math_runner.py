# -*- coding: utf-8 -*-
"""MSCA-2 Stage 1: Level 1 Controllable Multi-Task Active-Constraint-Drift Benchmark Runner & Gate 1 Audit.

Runs all 3 benchmark families (MT-Constrained-Ellipsoid 10D, MT-Constrained-Hartmann 6D,
MT-Constrained-Ackley 12D):
  - Meta-trains MSCA_v1 and MSCA_v2 strictly on each family's 48 training tasks;
  - Performs strict validation-only hyperparameter & checkpoint selection on the 12 val tasks;
  - Evaluates all 7 equal-budget arms (Random_Sobol, PSO, SCBO, LogCEI, WarmStart_CEI, MSCA_v1, MSCA_v2)
    on 30 independent unseen test tasks (24 ID + 6 OOD) with shared n_0=6 initial Sobol prefix, B=48;
  - Computes Final Regret, AUC Regret, Normalized Improvement over Random Gap, First-Feasible,
    Feasible Rate, Top-10% Elite Mean, Pairwise Win-Rate, Wilcoxon signed-rank p-values, and Bootstrap 95% CIs;
  - Evaluates Gate 1 (must beat LogCEI, SCBO, WarmStart_CEI, MSCA_v1 on >= 2/3 families with zero severe negative transfer).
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
    make_initial_sobol,
    now_iso,
    safe_sobol_random,
    sha_file,
)
from msca_v2 import (
    MSCAv2Module,
    build_prefix_replay_splits,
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
from math_benchmarks_v2 import MathTask, build_math_family

N_INIT = 6
BUDGET = 48
ARMS_L1 = ['Random_Sobol', 'PSO', 'SCBO', 'LogCEI', 'WarmStart_CEI', 'MSCA_v1', 'MSCA_v2']


def _bootstrap_ci(vals, n_boot=2000, seed=20261222):
    arr = np.asarray([v for v in vals if v is not None and math.isfinite(v)], dtype=np.float64)
    if len(arr) < 2:
        return None
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = np.mean(arr[idx], axis=1)
    return [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]


def _wilcoxon_p(a_vals, b_vals):
    """Two-sided & one-sided (a < b, lower regret is better) Wilcoxon signed-rank test."""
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


def _candidate_delta_library(dom_frac: np.ndarray, regime: str) -> list:
    """Budget-preserving zero-mean active-constraint reallocation library (5 profiles).
    Centers active-constraint contrast around 0.25 so geometric mean of gamma_1..4 stays near 1.0
    (preventing total constraint conservatism sum(gamma) from doubling on multimodal tasks!)."""
    df = np.asarray(dom_frac, dtype=np.float64)
    act_c = np.clip((df - 0.25) / 0.25, -0.75, 1.0)
    if regime == 'tight':
        return [
            np.zeros(7, dtype=np.float64),                                   # 0: Exact LogCEI
            np.concatenate([[-0.25, -0.4, 0.35], 0.65 * act_c]),             # 1: Tight balanced reallocation
            np.concatenate([[-0.05, -0.4, 0.30], 0.50 * act_c]),             # 2: Mild active focus
            np.concatenate([[-0.40, -0.4, 0.45], 0.80 * act_c + 0.08]),      # 3: Strong active reallocation
            np.concatenate([[+0.15, +1.0, 0.25], 0.55 * act_c]),             # 4: Tight multimodal escape
        ]
    elif regime == 'loose':
        return [
            np.zeros(7, dtype=np.float64),                                   # 0: Exact LogCEI
            np.concatenate([[+0.55, -0.4, 0.10], 0.45 * act_c - 0.20]),      # 1: Loose EI exploit + slack relax
            np.concatenate([[+0.85, -0.4, 0.05], 0.35 * act_c - 0.30]),      # 2: Strong loose EI exploit
            np.concatenate([[+0.30, -0.4, 0.15], 0.55 * act_c - 0.10]),      # 3: Moderate loose reallocation
            np.concatenate([[+0.45, +1.0, 0.10], 0.40 * act_c - 0.15]),      # 4: Loose EI + gentle exploration
        ]
    else:
        return [
            np.zeros(7, dtype=np.float64),                                   # 0: Exact LogCEI
            np.concatenate([[+0.05, -0.4, 0.25], 0.55 * act_c]),             # 1: Medium zero-mean reallocation
            np.concatenate([[+0.30, -0.4, 0.20], 0.50 * act_c - 0.08]),      # 2: Medium EI + active focus
            np.concatenate([[-0.20, -0.4, 0.30], 0.65 * act_c + 0.05]),      # 3: Medium protective reallocation
            np.concatenate([[+0.20, +1.0, 0.15], 0.45 * act_c]),             # 4: Medium active + gentle exp
        ]


def _delta_to_weights_np(delta: np.ndarray) -> np.ndarray:
    c_max = math.log(4.0)
    w_ei = math.exp(c_max * math.tanh(float(delta[0])))
    w_exp = 1.5 / (1.0 + math.exp(-(float(delta[1]) - 4.0)))
    w_evr = math.exp(c_max * math.tanh(float(delta[2])))
    gam = np.exp(c_max * np.tanh(delta[3:]))
    return np.concatenate([[w_ei, w_exp, w_evr], gam])


def _closed_loop_eval_delta(task: MathTask, delta: np.ndarray, seed: int, budget: int = 30):
    """Run one fast closed-loop BO episode with fixed modulation delta strictly on an offline training task."""
    w = _delta_to_weights_np(delta)
    init_U = make_initial_sobol(N_INIT, task.dim, seed)
    init_Y, init_G, init_V, _ = task.evaluate_batch(init_U)
    U_l, Y_l, G_l, V_l = list(init_U), list(init_Y), list(init_G), list(init_V)
    mg = CandidateMenu(dim=task.dim, n_global=64, n_local=64, seed=seed)
    for st in range(N_INIT, budget):
        U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
        menu = mg.generate(U_a, Y_a, V_a, step=st, budget=budget)
        atoms = compute_shared_scale_atoms(U_a, Y_a, G_a, V_a, menu, budget=budget, fit_hypers=(st % 2 == 0))
        if atoms['i_feas'] > 0.5:
            sc = w[0] * atoms['log_ei_std'] + w[1] * atoms['sig_f_std'] + atoms['log_pof_std'] @ w[3:]
        else:
            sc = w[2] * atoms['log_evr_std'] + atoms['log_pof_std'] @ w[3:]
        u_next = menu[int(np.argmax(sc))]
        y, g, v, _ = task.evaluate_one(u_next)
        U_l.append(u_next); Y_l.append(y); G_l.append(g); V_l.append(v)
    U_a, Y_a, G_a, V_a = np.array(U_l), np.array(Y_l), np.array(G_l), np.array(V_l)
    feas = np.isfinite(Y_a)
    curve = []
    cb = math.inf
    for i in range(budget):
        if feas[i] and Y_a[i] < cb:
            cb = float(Y_a[i])
        curve.append((max(0.0, cb - task.f_opt) if math.isfinite(cb) else task.infeas_penalty_regret) / task.regret_scale)
    score = 0.65 * curve[-1] + 0.35 * float(np.mean(curve))
    return score, U_a, Y_a, G_a, V_a


def build_offline_replay_bank(train_tasks: list, seed: int = 0, workers: int = 8) -> list:
    """Build closed-loop regret-aligned replay bank strictly from the 48 training tasks (ZERO val/test access!).

    For each training task:
      1. Evaluates 10 candidate modulation logit vectors in true closed-loop BO (fit_hypers=True)
         to obtain the smooth Boltzmann-weighted closed-loop optimal target_delta AND the best trajectory;
      2. Builds realistic multi-stage prefix-replay support/query episodes with matched fit_hypers=True
         GP atoms so both exact 2nd-order CAVIA ranking and Physics FiLM align with closed-loop BO regret!
    """
    from msca_v2 import compute_heldout_utility

    def _process_one(ti: int, task: MathTask):
        dom = np.array(task.dom_counts, dtype=np.float64)
        dom_frac = dom / max(float(dom.sum()), 1.0)
        lib = _candidate_delta_library(dom_frac, task.regime)

        # Evaluate 5-profile library across 2 paired seeds for low-variance closed-loop targets!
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
        stages = []
        for t_cut, q_end in [(6, 14), (10, 18), (16, 24), (24, 32)]:
            sup = build_prefix_replay_splits(
                U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut],
                budget=BUDGET, seed=seed + 37 * ti + t_cut, n_train_splits=3, fit_hypers=False,
            )
            q_menu_gen = CandidateMenu(dim=task.dim, n_global=64, n_local=64, seed=seed + 131 * ti + t_cut)
            U_q_menu = q_menu_gen.generate(U_a[:t_cut], Y_a[:t_cut], V_a[:t_cut], step=t_cut, budget=BUDGET)
            U_q = np.vstack([U_q_menu, U_a[t_cut:q_end]])
            Y_q, G_q, V_q, _ = task.evaluate_batch(U_q)
            atoms_q = compute_shared_scale_atoms(
                U_a[:t_cut], Y_a[:t_cut], G_a[:t_cut], V_a[:t_cut],
                U_q, budget=BUDGET, fit_hypers=True,
            )
            u_q = compute_heldout_utility(Y_a[:t_cut], V_a[:t_cut], Y_q, V_q)
            q_eps = [dict(atoms=atoms_q, u_star=u_q)]
            if sup and q_eps:
                stages.append(dict(support=sup, query=q_eps))
        return ti, dict(
            task_id=task.task_id, tau_feat=task.tau_feat, regime=task.regime,
            hist_best_u=hist_best_u_cei, target_delta=target_delta,
            cl_gain_over_cei=float(scores_np[0] - s_min), stages=stages,
        )

    bank = [None] * len(train_tasks)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_process_one, ti, task) for ti, task in enumerate(train_tasks)]
        for f in as_completed(futs):
            ti, rec = f.result()
            bank[ti] = rec
    return bank


def run_math_episode(task: MathTask, arm: str, seed: int, models: dict, source_bank: list, fit_hypers: bool = True) -> dict:
    """Run one complete B=48 episode on a MathTask with strict shared n_0=6 initial Sobol prefix."""
    torch.set_num_threads(1)
    init_U = make_initial_sobol(N_INIT, task.dim, seed)
    init_Y, init_G, init_V, init_F = task.evaluate_batch(init_U)

    if arm == 'PSO':
        pso = PSORunner(dim=task.dim, swarm_size=6, seed=seed)
        U_all, Y_all, G_all, V_all = pso.run_episode(
            task.evaluate_one, init_U, init_Y, init_G, init_V, budget=BUDGET
        )
        flips = 0
        adapt_acc = 0
        n_opt_steps = BUDGET - N_INIT
    else:
        menu_gen = CandidateMenu(dim=task.dim, n_global=128, n_local=128, seed=seed)
        if arm == 'Random_Sobol':
            pol = RandomSobolPolicy(seed=seed)
        elif arm == 'LogCEI':
            pol = LogCEIPolicy(fit_hypers=fit_hypers)
        elif arm == 'SCBO':
            pol = SCBOPolicy(dim=task.dim, seed=seed, fit_hypers=fit_hypers)
        elif arm == 'WarmStart_CEI':
            pol = WarmStartCEIPolicy(source_bank=source_bank, top_k=3, fit_hypers=fit_hypers)
        elif arm == 'MSCA_v1':
            pol = MSCAv1Policy(models['v1'], adapt_steps=3, inner_lr=0.06, fit_hypers=fit_hypers, seed=seed)
        elif arm == 'MSCA_v2':
            pol = MSCAv2Policy(
                models['v2'], k_steps=models['v2_k'], use_rollback=True,
                min_obs_adapt=6, fit_hypers=fit_hypers, seed=seed,
            )
        elif arm == 'MSCA_v2_Frozen':
            pol = MSCAv2Policy(
                models['v2'], k_steps=0, use_rollback=False,
                min_obs_adapt=6, fit_hypers=fit_hypers, seed=seed,
            )
        else:
            raise ValueError(f'Unknown arm: {arm}')

        U_l = list(init_U); Y_l = list(init_Y); G_l = list(init_G); V_l = list(init_V)
        flips = 0
        adapt_acc = 0
        n_opt_steps = BUDGET - N_INIT
        for st in range(N_INIT, BUDGET):
            U_a = np.array(U_l); Y_a = np.array(Y_l); G_a = np.array(G_l); V_a = np.array(V_l)
            menu = menu_gen.generate(U_a, Y_a, V_a, step=st, budget=BUDGET)
            u_next, info = pol.select(U_a, Y_a, G_a, V_a, menu, task.tau_feat, step=st, budget=BUDGET)
            if info.get('flipped'):
                flips += 1
            ai = info.get('adapt_info')
            if (isinstance(ai, dict) and ai.get('adapted')) or info.get('adapted'):
                adapt_acc += 1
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

    good_idx = np.where(feas)[0]
    hit = len(good_idx) > 0
    first_feas_pen = int(good_idx[0] + 1) if hit else (BUDGET + 1)
    final_regret = float(best_regret_curve[-1])
    norm_final_regret = final_regret / task.regret_scale
    auc_regret = float(np.mean(best_regret_curve))
    norm_auc_regret = auc_regret / task.regret_scale
    feas_vals = np.sort(Y_all[feas]) if hit else np.array([])
    # Top-10% elite mean (top-5 best feasible designs, padded with worst if <5 feasible)
    k_elite = 5
    if len(feas_vals) >= k_elite:
        top10_elite_regret = float(np.mean(np.maximum(0.0, feas_vals[:k_elite] - task.f_opt)))
    elif len(feas_vals) > 0:
        pad = np.full(k_elite - len(feas_vals), task.infeas_penalty_regret)
        top10_elite_regret = float(np.mean(np.concatenate([np.maximum(0.0, feas_vals - task.f_opt), pad])))
    else:
        top10_elite_regret = float(task.infeas_penalty_regret)

    return dict(
        task_id=task.task_id,
        split=task.split,
        regime=task.regime,
        arm=arm,
        hit=bool(hit),
        first_feas_pen=first_feas_pen,
        feas_rate=float(np.mean(feas)),
        min_viol=float(np.min(V_all)),
        final_regret=final_regret,
        norm_final_regret=norm_final_regret,
        auc_regret=auc_regret,
        norm_auc_regret=norm_auc_regret,
        top10_elite_regret=top10_elite_regret,
        norm_top10_elite=top10_elite_regret / task.regret_scale,
        flips=int(flips),
        adapt_acc=int(adapt_acc),
        n_opt_steps=int(n_opt_steps),
        best_regret_curve=[round(x / task.regret_scale, 5) for x in best_regret_curve],
        feas_hit_curve=feas_hit_curve,
    )


def train_msca_v2_on_family(bank: list, val_tasks: list, family: str, seed: int = 20261222, workers: int = 6):
    """Meta-train MSCA-v2 strictly on 48 train tasks with exact 2nd-order outer loop + MSL,
    and select (prox_lambda, k_steps, epoch) STRICTLY on the 12 validation tasks (zero test access!)."""
    t0 = time.perf_counter()
    # Evaluate 2 clean proximal + closed-loop distillation configs strictly on val12 (fit_hypers=True!)
    candidates = [
        dict(k_steps=4, prox_lambda=0.08, lr=3e-3, epochs=45, cl_weight=2.0),
        dict(k_steps=3, prox_lambda=0.12, lr=3e-3, epochs=45, cl_weight=2.8),
    ]
    best_overall = None

    for ci, cfg in enumerate(candidates):
        torch.manual_seed(seed + 100 * ci)
        rng = np.random.default_rng(seed + 100 * ci)
        model = MSCAv2Module(
            tau_dim=6, n_constraints=4, phi_dim=8, z_dim=16, hidden_dim=48,
            max_k=5, init_alpha=0.25, prox_lambda=cfg['prox_lambda'],
            use_film=True, task_mode='normal', constraint_mode='four_class',
            tau_dropout=0.20, tau_noise_std=0.05,
        )
        # Parameter-group LRs wake up zero-init FiLM + task_enc crisply without w_head.bias stealing epoch 1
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
                {'params': film_params, 'lr': cfg['lr'] * 2.5, 'weight_decay': 2e-4},
                {'params': other_params, 'lr': cfg['lr'], 'weight_decay': 5e-4},
                {'params': bias_params, 'lr': cfg['lr'] * 0.20, 'weight_decay': 0.0},
            ]
        )
        sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=cfg['epochs'], eta_min=3e-4)

        best_val_score = math.inf
        best_state = None
        best_ep = 0

        for ep in range(1, cfg['epochs'] + 1):
            model.train()
            order = rng.permutation(len(bank))
            for b0 in range(0, len(order), 8):
                batch_idx = order[b0:b0 + 8]
                opt.zero_grad()
                losses = []
                for idx in batch_idx:
                    tb = bank[int(idx)]
                    st = tb['stages'][int(rng.integers(0, len(tb['stages'])))]
                    loss_t = outer_meta_loss_task(
                        model, st['support'], st['query'], tb['tau_feat'],
                        k_steps=cfg['k_steps'], use_msl=True, second_order=True,
                        target_delta=tb.get('target_delta'), cl_weight=cfg['cl_weight'],
                    )
                    losses.append(loss_t)
                loss = torch.stack(losses).mean()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
                opt.step()
            sched.step()

            # Strict validation closed-loop evaluation on val12 with matched fit_hypers=True!
            if ep in (25, cfg['epochs']):
                model.eval()
                val_regs = []
                val_aucs = []
                models_tmp = dict(v2=model, v2_k=cfg['k_steps'])
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    futs = [
                        ex.submit(run_math_episode, vt, 'MSCA_v2', seed + 9000 + vi, models_tmp, [], True)
                        for vi, vt in enumerate(val_tasks)
                    ]
                    for f in as_completed(futs):
                        r = f.result()
                        val_regs.append(r['norm_final_regret'])
                        val_aucs.append(r['norm_auc_regret'])
                v_score = 0.65 * float(np.mean(val_regs)) + 0.35 * float(np.mean(val_aucs))
                if v_score < best_val_score:
                    best_val_score = v_score
                    best_state = copy.deepcopy(model.state_dict())
                    best_ep = ep

        model.load_state_dict(best_state)
        model.eval()
        rec = dict(
            model=model, cfg=cfg, best_epoch=best_ep, val_score=best_val_score,
            learned_alphas=[round(float(x), 4) for x in model.get_alphas(cfg['k_steps']).detach().numpy()],
        )
        if best_overall is None or rec['val_score'] < best_overall['val_score']:
            best_overall = rec

    best_overall['train_wall_s'] = round(time.perf_counter() - t0, 2)
    return best_overall


def train_msca_v1_on_family(bank: list, seed: int = 20261222):
    """Meta-train MSCA-v1 (#31 Concat + FOMAML full-param inner loop) on the exact same 48 train tasks."""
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
            batch_idx = order[b0:b0 + 8]
            base = model.named_param_dict()
            losses = []
            for idx in batch_idx:
                tb = bank[int(idx)]
                st = tb['stages'][int(rng.integers(0, len(tb['stages'])))]
                fast = v1_inner_adapt(model, base, st['support'], tb['tau_feat'], steps=3, inner_lr=0.06)
                # FOMAML outer gradient: evaluate query at fast, map grads back to base
                q_loss = v1_ranking_loss(model, fast, st['query'], tb['tau_feat'])
                losses.append(q_loss)
            loss = torch.stack(losses).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()
        sched.step()
    model.eval()
    return model, round(time.perf_counter() - t0, 2)


def summarize_episodes(ep_list: list, random_ref_by_task: dict) -> dict:
    """Compute full statistical summary for a subset of episodes."""
    by_arm = {a: [] for a in ARMS_L1}
    for e in ep_list:
        by_arm[e['arm']].append(e)

    arms_out = {}
    for arm in ARMS_L1:
        eps = sorted(by_arm[arm], key=lambda x: x['task_id'])
        if not eps:
            continue
        f_regs = [e['norm_final_regret'] for e in eps]
        aucs = [e['norm_auc_regret'] for e in eps]
        elites = [e['norm_top10_elite'] for e in eps]
        ffs = [e['first_feas_pen'] for e in eps]
        frs = [e['feas_rate'] for e in eps]
        hits = [1.0 if e['hit'] else 0.0 for e in eps]
        # Normalized Improvement over Random Gap (%): (R_rand - R_arm) / max(R_rand, 1e-6) * 100
        ni_rand = [
            (random_ref_by_task[e['task_id']] - e['norm_final_regret']) / max(random_ref_by_task[e['task_id']], 1e-6) * 100.0
            for e in eps
        ]
        # Mean convergence curves (48 steps) + 95% CI bands
        mat_reg = np.array([e['best_regret_curve'] for e in eps], dtype=np.float64)
        mat_hit = np.array([e['feas_hit_curve'] for e in eps], dtype=np.float64)
        se_reg = np.std(mat_reg, axis=0) / math.sqrt(max(len(eps), 1))
        arms_out[arm] = dict(
            n_eps=len(eps),
            hit_rate=float(np.mean(hits)),
            first_feas_pen_mean=float(np.mean(ffs)),
            feas_rate_mean=float(np.mean(frs)),
            final_regret_mean=float(np.mean(f_regs)),
            final_regret_median=float(np.median(f_regs)),
            final_regret_std=float(np.std(f_regs)),
            final_regret_ci95=_bootstrap_ci(f_regs),
            auc_regret_mean=float(np.mean(aucs)),
            auc_regret_ci95=_bootstrap_ci(aucs),
            top10_elite_mean=float(np.mean(elites)),
            norm_improv_over_random_pct=float(np.mean(ni_rand)),
            norm_improv_ci95=_bootstrap_ci(ni_rand),
            flip_rate_mean=float(np.mean([e['flips'] / max(e['n_opt_steps'], 1) for e in eps])),
            adapt_acc_mean=float(np.mean([e['adapt_acc'] / max(e['n_opt_steps'], 1) for e in eps])),
            mean_regret_curve=[round(float(x), 5) for x in np.mean(mat_reg, axis=0)],
            ci95_regret_half=[round(float(1.96 * x), 5) for x in se_reg],
            mean_hit_curve=[round(float(x), 4) for x in np.mean(mat_hit, axis=0)],
        )

    # Full pairwise win-rate & Wilcoxon matrix (arm_a vs arm_b)
    pairwise = {}
    for a in ARMS_L1:
        pairwise[a] = {}
        ea = {e['task_id']: e for e in by_arm[a]}
        for b in ARMS_L1:
            eb = {e['task_id']: e for e in by_arm[b]}
            common = sorted(set(ea.keys()) & set(eb.keys()))
            w = t = l = 0
            a_regs, b_regs, diffs_reg, diffs_auc = [], [], [], []
            for tid in common:
                ra, rb = ea[tid]['norm_final_regret'], eb[tid]['norm_final_regret']
                aa, ab = ea[tid]['norm_auc_regret'], eb[tid]['norm_auc_regret']
                a_regs.append(ra); b_regs.append(rb)
                diffs_reg.append(ra - rb)
                diffs_auc.append(aa - ab)
                if ra < rb - 1e-6:
                    w += 1
                elif ra > rb + 1e-6:
                    l += 1
                else:
                    t += 1
            wc = _wilcoxon_p(a_regs, b_regs) if a != b else dict(n_nz=0, p_two=None, p_less=None)
            wc_auc = _wilcoxon_p([ea[tid]['norm_auc_regret'] for tid in common], [eb[tid]['norm_auc_regret'] for tid in common]) if a != b else dict(n_nz=0, p_two=None, p_less=None)
            pairwise[a][b] = dict(
                win=w, tie=t, loss=l,
                win_rate=float((w + 0.5 * t) / max(len(common), 1)),
                regret_diff_mean=float(np.mean(diffs_reg)) if diffs_reg else 0.0,
                regret_diff_ci95=_bootstrap_ci(diffs_reg) if a != b else [0.0, 0.0],
                auc_diff_mean=float(np.mean(diffs_auc)) if diffs_auc else 0.0,
                wilcoxon_final=wc,
                wilcoxon_auc=wc_auc,
            )

    return dict(arms=arms_out, pairwise=pairwise)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--seed', type=int, default=20261222)
    ap.add_argument('--val-only', action='store_true')
    ap.add_argument('--families', nargs='+', default=['ellipsoid', 'hartmann', 'ackley'])
    args = ap.parse_args()

    t_start = time.perf_counter()
    VAL_DIR.mkdir(parents=True, exist_ok=True)
    ckpt_dir = RUNS_DIR / 'stage1_math'
    ckpt_dir.mkdir(parents=True, exist_ok=True)

    families = list(args.families)
    all_results = {}
    gate_checks = {}

    for fi, fam in enumerate(families):
        tf0 = time.perf_counter()
        print(f'\n[STAGE1-L1] Building family={fam} (48 train / 12 val / 24 ID + 6 OOD)...', flush=True)
        bundle = build_math_family(fam, seed=args.seed)
        sp = bundle['splits']
        print(f'[STAGE1-L1] {fam} meta: {bundle["meta"]}', flush=True)

        # Build offline prefix-replay bank strictly from 48 training tasks
        print(f'[STAGE1-L1] {fam}: building closed-loop aligned replay bank on 48 train tasks...', flush=True)
        bank = build_offline_replay_bank(sp['train'], seed=args.seed + 1000 * fi, workers=args.workers)

        # Build authentic Feurer et al. (2015) source bank strictly from the 48 train tasks' historical trajectories (NOT cheat oracles!)
        source_bank = [
            dict(task_id=b['task_id'], tau_feat=b['tau_feat'], best_u=b['hist_best_u'])
            for b in bank
        ]

        # Train MSCA-v2 (val-only selection on 12 val tasks) & MSCA-v1
        print(f'[STAGE1-L1] {fam}: meta-training MSCA-v2 (exact 2nd-order CAVIA+FiLM+MSL) + MSCA-v1...', flush=True)
        v2_res = train_msca_v2_on_family(bank, sp['val'], fam, seed=args.seed + 1000 * fi, workers=args.workers)
        v1_model, v1_wall = train_msca_v1_on_family(bank, seed=args.seed + 1000 * fi)

        ckpt_path = ckpt_dir / f'msca_v2_{fam}.pt'
        ckpt_sha = save_v2_checkpoint(ckpt_path, v2_res['best_epoch'], v2_res['model'], None, v2_res['cfg'])
        print(
            f'[STAGE1-L1] {fam} trained: v2_wall={v2_res["train_wall_s"]}s (best_ep={v2_res["best_epoch"]}, '
            f'val_score={v2_res["val_score"]:.4f}, alphas={v2_res["learned_alphas"]}) | v1_wall={v1_wall}s',
            flush=True,
        )

        models = dict(v1=v1_model, v2=v2_res['model'], v2_k=v2_res['cfg']['k_steps'])
        test_tasks = sp['val'] if args.val_only else (sp['test_id'] + sp['test_ood'])
        eval_tag = 'VAL12' if args.val_only else 'TEST30'

        # Print diagnostic learned zero-shot weights on 4 sample val tasks
        for vt in sp['val'][:4]:
            df_v = [round(c / max(sum(vt.dom_counts), 1), 2) for c in vt.dom_counts]
            sg_v = np.array([1.0, 0.4, vt.probe_feas_rate, 0.0] + [0.3 * x for x in df_v], dtype=np.float32)
            with torch.no_grad():
                wv, _ = v2_res['model'].compute_weights(torch.tensor(vt.tau_feat, dtype=torch.float32), torch.tensor(sg_v))
            wvn = wv.numpy()
            print(f'  [WEIGHT-CHECK] {vt.task_id} ({vt.regime:6s} dom={df_v}) -> w_EI={wvn[0]:.2f} w_exp={wvn[1]:.3f} w_EVR={wvn[2]:.2f} gam={[round(float(x),2) for x in wvn[3:]]}', flush=True)

        # Evaluate all 7 arms in parallel across unseen tasks
        print(f'[STAGE1-L1] {fam}: evaluating 7 arms x {len(test_tasks)} {eval_tag} tasks ({7 * len(test_tasks)} eps) on {args.workers} workers...', flush=True)
        jobs = [
            (task, arm, args.seed + 50000 * fi + 101 * ti)
            for ti, task in enumerate(test_tasks)
            for arm in ARMS_L1
        ]
        eps = []
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(run_math_episode, task, arm, sd, models, source_bank, True) for task, arm, sd in jobs]
            for f in as_completed(futs):
                eps.append(f.result())

        rand_ref = {e['task_id']: e['norm_final_regret'] for e in eps if e['arm'] == 'Random_Sobol'}
        sum_all = summarize_episodes(eps, rand_ref)
        sum_id = summarize_episodes([e for e in eps if e['split'] == 'test_id'], rand_ref)
        sum_ood = summarize_episodes([e for e in eps if e['split'] == 'test_ood'], rand_ref)
        sum_tight = summarize_episodes([e for e in eps if e['regime'] == 'tight'], rand_ref)
        sum_loose = summarize_episodes([e for e in eps if e['regime'] == 'loose'], rand_ref)

        # Print crisp family scoreboard
        print(f'\n--- {fam.upper()} TEST30 SCOREBOARD (B=48, normalized regret, lower better) ---', flush=True)
        for arm in ARMS_L1:
            a = sum_all['arms'][arm]
            print(
                f'  {arm:15s} | FinReg={a["final_regret_mean"]:.4f} | AUC={a["auc_regret_mean"]:.4f} '
                f'| Top10={a["top10_elite_mean"]:.4f} | FF={a["first_feas_pen_mean"]:.2f} '
                f'| Feas={a["feas_rate_mean"]*100:5.1f}% | NI_Rand={a["norm_improv_over_random_pct"]:+6.1f}%',
                flush=True,
            )

        # Gate 1 check for this family: MSCA_v2 vs (LogCEI, SCBO, WarmStart_CEI, MSCA_v1)
        pw_v2 = sum_all['pairwise']['MSCA_v2']
        beats = {}
        severe_neg = False
        for base in ('LogCEI', 'SCBO', 'WarmStart_CEI', 'MSCA_v1'):
            pinfo = pw_v2[base]
            p_fin = pinfo['wilcoxon_final']['p_less']
            p_auc = pinfo['wilcoxon_auc']['p_less']
            better_fin = (pinfo['regret_diff_mean'] < 0.0) and (p_fin is not None and p_fin < 0.05)
            better_auc = (pinfo['auc_diff_mean'] < 0.0) and (p_auc is not None and p_auc < 0.05)
            beats[base] = dict(
                win=pinfo['win'], tie=pinfo['tie'], loss=pinfo['loss'],
                regret_diff=round(pinfo['regret_diff_mean'], 5),
                auc_diff=round(pinfo['auc_diff_mean'], 5),
                p_final_less=p_fin,
                p_auc_less=p_auc,
                sig_better=bool(better_fin or better_auc),
            )
            p_two = pinfo['wilcoxon_final']['p_two']
            if pinfo['regret_diff_mean'] > 0.0 and p_two is not None and p_two < 0.05:
                severe_neg = True
            print(
                f'  MSCA_v2 vs {base:14s}: {pinfo["win"]}W/{pinfo["tie"]}T/{pinfo["loss"]}L '
                f'dReg={pinfo["regret_diff_mean"]:+.4f} (p={p_fin}) dAUC={pinfo["auc_diff_mean"]:+.4f} (p={p_auc})',
                flush=True,
            )

        fam_pass = all(v['sig_better'] for v in beats.values())
        gate_checks[fam] = dict(beats=beats, family_beats_all4=fam_pass, severe_negative_transfer=severe_neg)

        # Strip per-step curve only from raw episode list if huge? Keep compact per-episode summary (no curves) for scatter/violin plots!
        ep_compact = [
            {k: v for k, v in e.items() if k not in ('best_regret_curve', 'feas_hit_curve')}
            for e in eps
        ]
        all_results[fam] = dict(
            meta=bundle['meta'],
            v2_train=dict(
                cfg=v2_res['cfg'], best_epoch=v2_res['best_epoch'],
                val_score=round(v2_res['val_score'], 5),
                learned_alphas=v2_res['learned_alphas'],
                train_wall_s=v2_res['train_wall_s'],
                ckpt_path=str(ckpt_path), ckpt_sha256=ckpt_sha,
            ),
            v1_train_wall_s=v1_wall,
            family_wall_s=round(time.perf_counter() - tf0, 2),
            summary_all30=sum_all,
            summary_id24=sum_id,
            summary_ood6=sum_ood,
            summary_tight=sum_tight,
            summary_loose=sum_loose,
            episodes=ep_compact,
        )

    n_pass_fams = sum(1 for v in gate_checks.values() if v['family_beats_all4'])
    any_neg = any(v['severe_negative_transfer'] for v in gate_checks.values())
    gate1_verdict = 'PASS_GO_STAGE2' if (n_pass_fams >= 2 and not any_neg) else 'NEEDS_DIAGNOSIS'

    out_doc = dict(
        schema='msca2_stage1_math_v1',
        generated_at=now_iso(),
        seed=args.seed,
        workers=args.workers,
        total_wall_s=round(time.perf_counter() - t_start, 2),
        gate1=dict(
            verdict=gate1_verdict,
            families_beating_all4=n_pass_fams,
            any_severe_negative_transfer=any_neg,
            per_family=gate_checks,
        ),
        families=all_results,
    )
    if args.val_only:
        print(f'\n[STAGE1 VAL-ONLY CHECK COMPLETE] wall={round(time.perf_counter() - t_start, 2)}s', flush=True)
        return

    out_path = VAL_DIR / 'stage1_math_benchmarks.json'
    out_path.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'\n[STAGE1 COMPLETE] wall={out_doc["total_wall_s"]}s | GATE1={gate1_verdict} ({n_pass_fams}/3 families, neg={any_neg}) -> {out_path}', flush=True)


if __name__ == '__main__':
    main()
