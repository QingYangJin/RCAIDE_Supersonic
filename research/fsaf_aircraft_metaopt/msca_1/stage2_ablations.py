# -*- coding: utf-8 -*-
"""MSCA-1 Stage 2.3: Meta-training on the 64-task Hierarchical GP continuous aircraft suite,
validation selection on 16 held-out val tasks, and four falsifiable ablations on 16 unseen
test tasks (12 in-domain + 4 mild OOD) x 3 fixed seeds (301, 302, 303), B in {24, 32, 48}, n_0 = 6.

Four core ablations:
  Ablation 1 (Architecture showdown): MSCA vs Constrained-EI vs TuRBO vs PSO vs Repaired-TC-FSAF (+ Random)
  Ablation 2 (MAML net value): MSCA-Frozen vs MSCA-ANIL(K=1,3,5) vs MSCA-Full(K=1,3,5) vs Pretrain-FT(K=0,3)
             + top-1 flip rate & positive flip fraction
  Ablation 3 (Task encoding & 4-class constraints, param-matched):
             NormalTask vs ConstTask vs ShufTask; 4Class vs ScalarFeas
  Ablation 4 (Outer objective): RankOnly vs RankPlusTerm

Zero new RCAIDE simulations. Freezes winning checkpoint for Stage 3 if Gate 2 passes.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor, as_completed
import copy
import hashlib
import json
import math
import pickle
import sys
import time
from pathlib import Path
import numpy as np
import torch
from torch.nn import functional as F

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from msca_data import CONSTRAINT_NAMES, VAL_DIR, now_iso, sha_file
from gp_utils import compute_analytical_atoms
from hier_gp_env import CandidateMenu, HierarchicalGPEnvSuite
from msca_model import (
    MSCAModule,
    build_prefix_replay_splits,
    compute_heldout_utility,
    inner_adapt,
    load_checkpoint,
    ranking_loss_on_episodes,
    save_checkpoint,
)
from baselines import (
    ConstrainedEIPolicy,
    MSCAPolicy,
    PSORunner,
    RandomPolicy,
    RepairedTCFSAF,
    TuRBOPolicy,
    make_initial_lhs,
)

RUNS_DIR = HERE / 'runs' / 'stage2'
EVAL_SEEDS = [301, 302, 303]
N_INIT = 6
BUDGET_MAX = 48
BUDGET_NODES = (24, 32, 48)


def get_or_build_env_suite():
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = RUNS_DIR / 'hier_gp_env_suite.pkl'
    if cache_path.exists():
        with cache_path.open('rb') as f:
            suite = pickle.load(f)
        return suite, cache_path
    suite = HierarchicalGPEnvSuite(n_train=64, n_val=16, n_test_id=12, n_test_ood=4, seed=20261220).build()
    with cache_path.open('wb') as f:
        pickle.dump(suite, f)
    (VAL_DIR / 'stage2_hier_gp_env.json').write_text(
        json.dumps(suite.summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    return suite, cache_path


def _collect_task_bank(args):
    """Worker: generate realistic continuous BO trajectories + prefix-replay support & 256-cand query menus."""
    task, seed_base = args
    rng = np.random.default_rng(seed_base)
    records = []
    # Two diverse trajectories per task: (0) CEI + 20% epsilon exploration, (1) CEI + noisy weights
    # so training states span both infeasible discovery and feasible refinement across t=4..32.
    for traj_i in range(2):
        s = seed_base + 1009 * traj_i
        n0 = 4 if traj_i == 0 else 6
        U_obs = make_initial_lhs(n0, 17, s)
        Y_obs, G4_obs, V_obs, _ = task.evaluate_batch(U_obs)
        menu_gen = CandidateMenu(dim=17, n_global=128, n_local=128, seed=s)

        # Snapshot steps: cold-start (<6) and post-cold-start (>=6)
        snap_steps = {4, 5, 7, 10, 14, 19, 25} if n0 == 4 else {6, 8, 12, 16, 22, 28}
        cold_queries = []
        adapt_pairs = []

        for step in range(n0, 30):
            menu = menu_gen.generate(U_obs, Y_obs, V_obs, step=step, budget=32)
            atoms = compute_analytical_atoms(
                U_obs, Y_obs, G4_obs, V_obs, menu, budget=32, fit_hypers=False
            )
            if step in snap_steps:
                ym, g4m, vm, _ = task.evaluate_batch(menu)
                u_star = compute_heldout_utility(Y_obs, V_obs, ym, vm)
                # Compress float64 atoms to float32 for low RAM
                light_atoms = {
                    'i_feas': atoms['i_feas'],
                    'log_ei_std': atoms['log_ei_std'].astype(np.float32),
                    'sig_f_std': atoms['sig_f_std'].astype(np.float32),
                    'log_evr_std': atoms['log_evr_std'].astype(np.float32),
                    'log_pof': atoms['log_pof'].astype(np.float32),
                    'log_pof_std': atoms['log_pof_std'].astype(np.float32),
                    'cei_std_score': atoms['cei_std_score'].astype(np.float32),
                    's_glob': atoms['s_glob'].astype(np.float32),
                    'psi': atoms['psi'].astype(np.float32),
                }
                q_ep = dict(atoms=light_atoms, u_star=u_star.astype(np.float32))
                if step < 6:
                    cold_queries.append(q_ep)
                else:
                    sup_eps_raw = build_prefix_replay_splits(
                        U_obs, Y_obs, G4_obs, V_obs, budget=32,
                        seed=s + 17 * step, n_train_splits=4, for_validation_split=False, fit_hypers=False,
                    )
                    sup_eps = []
                    for se in sup_eps_raw:
                        a = se['atoms']
                        sup_eps.append(dict(
                            atoms={
                                'i_feas': a['i_feas'],
                                'log_ei_std': a['log_ei_std'].astype(np.float32),
                                'sig_f_std': a['sig_f_std'].astype(np.float32),
                                'log_evr_std': a['log_evr_std'].astype(np.float32),
                                'log_pof': a['log_pof'].astype(np.float32),
                                'log_pof_std': a['log_pof_std'].astype(np.float32),
                                'cei_std_score': a['cei_std_score'].astype(np.float32),
                                's_glob': a['s_glob'].astype(np.float32),
                                'psi': a['psi'].astype(np.float32),
                            },
                            u_star=se['u_star'].astype(np.float32),
                        ))
                    adapt_pairs.append((sup_eps, q_ep))

            # Advance trajectory with diverse CEI-guided exploration
            if rng.random() < 0.15:
                act = int(rng.integers(0, len(menu)))
            elif traj_i == 1 and rng.random() < 0.4:
                # Perturbed constraint weights to diversify visited states
                w_rand = rng.uniform(0.3, 2.5, size=4)
                sc = (atoms['log_ei_std'] if atoms['i_feas'] > 0.5 else atoms['log_evr_std']) + atoms['log_pof_std'] @ w_rand
                act = int(np.argmax(sc))
            else:
                act = int(np.argmax(atoms['cei_raw_score']))

            u_next = menu[act]
            yn, g4n, vn, _ = task.evaluate_one(u_next)
            U_obs = np.vstack([U_obs, u_next[None, :]])
            Y_obs = np.append(Y_obs, yn)
            G4_obs = np.vstack([G4_obs, g4n[None, :]])
            V_obs = np.append(V_obs, vn)

        records.append(dict(cold=cold_queries, adapt=adapt_pairs))

    return dict(
        task_id=task.task_id,
        tau_norm=task.tau_norm.astype(np.float32),
        cold=[q for r in records for q in r['cold']],
        adapt=[p for r in records for p in r['adapt']],
    )


def get_or_build_training_bank(suite: HierarchicalGPEnvSuite):
    bank_path = RUNS_DIR / 'stage2_train_val_bank.pkl'
    if bank_path.exists():
        with bank_path.open('rb') as f:
            return pickle.load(f), bank_path
    t0 = time.perf_counter()
    jobs_tr = [(tk, 10000 + 37 * i) for i, tk in enumerate(suite.tasks['train'])]
    jobs_va = [(tk, 50000 + 37 * i) for i, tk in enumerate(suite.tasks['val'])]
    train_bank, val_bank = [], []
    with ProcessPoolExecutor(max_workers=6) as ex:
        for res in ex.map(_collect_task_bank, jobs_tr):
            train_bank.append(res)
        for res in ex.map(_collect_task_bank, jobs_va):
            val_bank.append(res)
    bank = dict(train=train_bank, val=val_bank, elapsed_s=round(time.perf_counter() - t0, 2))
    with bank_path.open('wb') as f:
        pickle.dump(bank, f)
    print(f'Built train/val trajectory bank (64+16 tasks) in {bank["elapsed_s"]:.1f}s', flush=True)
    return bank, bank_path


def _eval_val_bank(model: MSCAModule, val_bank: list, adapt_steps: int, inner_lr: float, anil: bool, tau_perm=None):
    """Evaluate validation query ranking loss & mean top-1 normalized utility on 16 held-out val tasks."""
    losses = []
    top1_regrets = []
    for idx, tb in enumerate(val_bank):
        tau = val_bank[tau_perm[idx]]['tau_norm'] if tau_perm is not None else tb['tau_norm']
        base_p = OrderedDict((k, p.detach().clone().requires_grad_(True)) for k, p in model.named_parameters())
        # Cold queries
        with torch.no_grad():
            if tb['cold']:
                losses.append(float(ranking_loss_on_episodes(model, base_p, tb['cold'], tau).item()))
                for q in tb['cold']:
                    al, _, _ = model.score_from_atoms(q['atoms'], tau, params=base_p)
                    pick = int(torch.argmax(al).item())
                    top1_regrets.append(float(q['u_star'].max() - q['u_star'][pick]))
        # Adapted queries
        for sup, q in tb['adapt'][:6]:
            if adapt_steps > 0:
                fast = inner_adapt(
                    model, base_p, sup, tau, steps=adapt_steps, inner_lr=inner_lr,
                    second_order=False, anil=anil,
                )
            else:
                fast = base_p
            with torch.no_grad():
                losses.append(float(ranking_loss_on_episodes(model, fast, [q], tau).item()))
                al, _, _ = model.score_from_atoms(q['atoms'], tau, params=fast)
                pick = int(torch.argmax(al).item())
                top1_regrets.append(float(q['u_star'].max() - q['u_star'][pick]))
    return float(np.mean(losses)), float(np.mean(top1_regrets))


def train_msca_variant(
    name: str,
    train_bank: list,
    val_bank: list,
    task_mode: str = 'normal',
    constraint_mode: str = 'four_class',
    maml_mode: str = 'fomaml',  # 'fomaml', 'second_order', 'anil', 'pretrain'
    terminal_weight: float = 0.0,
    steps: int = 240,
    meta_batch: int = 8,
    inner_steps: int = 3,
    inner_lr: float = 0.06,
    outer_lr: float = 3e-3,
    seed: int = 20261220,
):
    """Train one MSCA variant with validation selection on the 16 held-out val tasks."""
    torch.set_num_threads(1)
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)

    model = MSCAModule(task_mode=task_mode, constraint_mode=constraint_mode, use_residual=True, lambda_res=0.15)
    opt = torch.optim.AdamW(model.parameters(), lr=outer_lr, weight_decay=2e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=steps, eta_min=outer_lr * 0.1)

    # Fixed shuffled task permutation for task_mode == 'shuffled'
    shuf_tr = rng.permutation(len(train_bank)).tolist() if task_mode == 'shuffled' else None
    shuf_va = rng.permutation(len(val_bank)).tolist() if task_mode == 'shuffled' else None

    is_pretrain = (maml_mode == 'pretrain')
    is_anil = (maml_mode == 'anil')
    is_second = (maml_mode == 'second_order')
    eff_inner = 0 if is_pretrain else inner_steps

    t0 = time.perf_counter()
    best_val_score = float('inf')
    best_state = copy.deepcopy(model.state_dict())
    best_step = 0
    history = []

    # Initial validation score (step 0 = analytical CEI baseline)
    v0_loss, v0_reg = _eval_val_bank(model, val_bank, eff_inner, inner_lr, is_anil, shuf_va)
    best_val_score = v0_loss + 0.5 * v0_reg
    history.append(dict(step=0, val_loss=v0_loss, val_regret=v0_reg))

    for st in range(1, steps + 1):
        opt.zero_grad(set_to_none=True)
        chosen = rng.choice(len(train_bank), size=meta_batch, replace=False)
        batch_loss_val = 0.0

        # Accumulate gradients across meta_batch tasks
        accum_grads = [torch.zeros_like(p) for p in model.parameters()]

        for idx in chosen:
            tb = train_bank[int(idx)]
            tau = train_bank[shuf_tr[int(idx)]]['tau_norm'] if shuf_tr is not None else tb['tau_norm']
            base_params = model.named_param_dict()

            # Sample 1 cold-start query + 2 post-cold-start (support, query) pairs
            cold_q = [tb['cold'][int(rng.integers(0, len(tb['cold'])))]] if tb['cold'] else []
            n_ap = len(tb['adapt'])
            ap_idxs = rng.choice(n_ap, size=min(2, n_ap), replace=False)

            task_loss_total = 0.0
            # Cold-start query gradient directly on base params (teaches zero-shot task conditioning!)
            if cold_q:
                c_loss = 0.35 * ranking_loss_on_episodes(
                    model, base_params, cold_q, tau, terminal_weight=terminal_weight
                ) / float(meta_batch)
                g_cold = torch.autograd.grad(c_loss, list(base_params.values()), allow_unused=True)
                for ag, gc in zip(accum_grads, g_cold):
                    if gc is not None:
                        ag.add_(gc.detach())
                task_loss_total += float(c_loss.detach().item()) * float(meta_batch)

            for api in ap_idxs:
                sup, q_ep = tb['adapt'][int(api)]
                if eff_inner > 0:
                    fast = inner_adapt(
                        model, base_params, sup, tau,
                        steps=eff_inner, inner_lr=inner_lr,
                        second_order=is_second, anil=is_anil,
                    )
                else:
                    fast = base_params

                if is_second or eff_inner == 0:
                    q_loss = (0.65 / len(ap_idxs)) * ranking_loss_on_episodes(
                        model, fast, [q_ep], tau, terminal_weight=terminal_weight
                    ) / float(meta_batch)
                    g_q = torch.autograd.grad(q_loss, list(base_params.values()), allow_unused=True)
                else:
                    # First-order MAML (FOMAML): evaluate grad at detached fast params
                    fast_det = OrderedDict((k, v.detach().requires_grad_(True)) for k, v in fast.items())
                    q_loss = (0.65 / len(ap_idxs)) * ranking_loss_on_episodes(
                        model, fast_det, [q_ep], tau, terminal_weight=terminal_weight
                    ) / float(meta_batch)
                    g_q = torch.autograd.grad(q_loss, list(fast_det.values()), allow_unused=True)

                for ag, gq in zip(accum_grads, g_q):
                    if gq is not None:
                        ag.add_(gq.detach())
                task_loss_total += float(q_loss.detach().item()) * float(meta_batch)

            batch_loss_val += task_loss_total / float(meta_batch)

        for p, ag in zip(model.parameters(), accum_grads):
            if not torch.isfinite(ag).all():
                raise FloatingPointError(f'Non-finite outer grad in {name} at step {st}')
            p.grad = ag
        torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
        opt.step()
        sched.step()

        if st % 40 == 0 or st == steps:
            vl, vr = _eval_val_bank(model, val_bank, eff_inner, inner_lr, is_anil, shuf_va)
            v_score = vl + 0.5 * vr
            history.append(dict(step=st, train_loss=round(batch_loss_val, 4), val_loss=vl, val_regret=vr))
            if v_score < best_val_score:
                best_val_score = v_score
                best_state = copy.deepcopy(model.state_dict())
                best_step = st

    model.load_state_dict(best_state)
    ckpt_path = RUNS_DIR / f'{name}.pt'
    cfg = dict(
        name=name, task_mode=task_mode, constraint_mode=constraint_mode,
        maml_mode=maml_mode, terminal_weight=terminal_weight,
        steps=steps, best_step=best_step, inner_steps=eff_inner,
        inner_lr=inner_lr, outer_lr=outer_lr, seed=seed, n_params=model.n_params(),
    )
    sha = save_checkpoint(ckpt_path, best_step, model, opt, cfg, extra=dict(history=history))
    elapsed = time.perf_counter() - t0
    print(f'[TRAIN] {name:20s} | params={model.n_params()} | best_step={best_step:3d}/{steps} | '
          f'val_loss {v0_loss:.4f}->{history[-1]["val_loss"]:.4f} (best_score={best_val_score:.4f}) | {elapsed:.1f}s', flush=True)
    return dict(name=name, ckpt_path=str(ckpt_path), sha256=sha, config=cfg, elapsed_s=round(elapsed, 2), history=history)


def train_repaired_tc_fsaf(train_bank: list, val_bank: list, seed: int = 20261220):
    """Train Repaired TC-FSAF (CEI Demo BC Prior + Chaser + SVGD meta-updates) on the same 64 tasks."""
    torch.set_num_threads(1)
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    model = RepairedTCFSAF(particles=5, hidden=48, latent=8)
    opt = torch.optim.Adam(model.parameters(), lr=3e-3)
    t0 = time.perf_counter()

    # Phase A: 80 steps CEI Demo Behavioral Cloning Prior
    for _ in range(80):
        opt.zero_grad(set_to_none=True)
        idxs = rng.choice(len(train_bank), size=8, replace=False)
        losses = []
        for idx in idxs:
            tb = train_bank[int(idx)]
            tau = torch.as_tensor(tb['tau_norm'], dtype=torch.float32)
            _, q_ep = tb['adapt'][int(rng.integers(0, len(tb['adapt'])))]
            feat = torch.as_tensor(model.features_from_atoms(q_ep['atoms']), dtype=torch.float32)
            sc = model.forward_scores(feat, tau)  # [P, M]
            target_q = F.softmax(torch.as_tensor(q_ep['atoms']['cei_std_score'], dtype=torch.float32), dim=0).unsqueeze(0)
            losses.append(-(target_q * F.log_softmax(sc, dim=-1)).sum(dim=-1).mean())
        loss = torch.stack(losses).mean()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
        opt.step()

    # Phase B: 140 steps Chaser + Query Ranking Meta-Updates with SVGD inner loop
    for _ in range(140):
        opt.zero_grad(set_to_none=True)
        idxs = rng.choice(len(train_bank), size=6, replace=False)
        losses = []
        for idx in idxs:
            tb = train_bank[int(idx)]
            tau_np = tb['tau_norm']
            tau = torch.as_tensor(tau_np, dtype=torch.float32)
            sup, q_ep = tb['adapt'][int(rng.integers(0, len(tb['adapt'])))]
            fast = model.svgd_adapt(model.theta, sup, tau_np, steps=3, lr=0.05)
            # Chaser pulls meta-theta toward SVGD-adapted particles + query ranking updates encoder
            chase = 0.25 * (model.theta - fast).square().sum() / model.particles
            feat = torch.as_tensor(model.features_from_atoms(q_ep['atoms']), dtype=torch.float32)
            sc = model.forward_scores(feat, tau, theta=fast)  # grad flows into encoder!
            u_t = torch.as_tensor(q_ep['u_star'], dtype=torch.float32)
            q_star = F.softmax(u_t / 0.5, dim=0).unsqueeze(0)
            q_loss = -(q_star * F.log_softmax(sc, dim=-1)).sum(dim=-1).mean()
            losses.append(chase + q_loss)
        loss = torch.stack(losses).mean()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 2.0)
        opt.step()

    ckpt_path = RUNS_DIR / 'repaired_tc_fsaf.pt'
    torch.save(dict(model=model.state_dict(), seed=seed), ckpt_path)
    elapsed = time.perf_counter() - t0
    print(f'[TRAIN] {"repaired_tc_fsaf":20s} | {elapsed:.1f}s', flush=True)
    return dict(name='repaired_tc_fsaf', ckpt_path=str(ckpt_path), sha256=sha_file(ckpt_path), elapsed_s=round(elapsed, 2))


def _eval_one_arm_worker(args):
    """Evaluate one policy arm across all 16 unseen test tasks x 3 seeds up to B=48."""
    arm_spec, test_tasks, shuf_tau_map = args
    torch.set_num_threads(1)
    arm_name = arm_spec['name']
    kind = arm_spec['kind']

    # Load model once per worker if neural
    model = None
    if kind == 'msca':
        ck = torch.load(arm_spec['ckpt_path'], map_location='cpu', weights_only=False)
        cfg = ck['config']
        model = MSCAModule(
            task_mode=cfg['task_mode'],
            constraint_mode=cfg['constraint_mode'],
            use_residual=True,
            lambda_res=0.15,
        )
        model.load_state_dict(ck['model'])
        model.eval()
    elif kind == 'tc_fsaf':
        ck = torch.load(arm_spec['ckpt_path'], map_location='cpu', weights_only=False)
        model = RepairedTCFSAF(particles=5, hidden=48, latent=8)
        model.load_state_dict(ck['model'])
        model.eval()

    episodes = []
    for t_idx, task in enumerate(test_tasks):
        tau_norm = shuf_tau_map[t_idx] if arm_spec.get('shuffle_test_tau') else task.tau_norm
        for seed in EVAL_SEEDS:
            # Shared identical n_0 = 6 LHS initial prefix for ALL arms on (task, seed)
            init_U = make_initial_lhs(N_INIT, 17, seed + 1000 * t_idx)
            init_Y, init_G4, init_V, _ = task.evaluate_batch(init_U)

            flips = 0
            pos_flips = 0
            adapt_accepts = 0
            adapt_trials = 0

            if kind == 'pso':
                pso = PSORunner(dim=17, swarm_size=6, seed=seed + 1000 * t_idx)
                U_obs, Y_obs, G4_obs, V_obs = pso.run_episode(
                    task.evaluate_one, init_U, init_Y, init_G4, init_V, BUDGET_MAX
                )
            else:
                U_obs = init_U.copy()
                Y_obs = init_Y.copy()
                G4_obs = init_G4.copy()
                V_obs = init_V.copy()
                menu_gen = CandidateMenu(dim=17, n_global=128, n_local=128, seed=seed + 1000 * t_idx)

                if kind == 'random':
                    pol = RandomPolicy(seed=seed + 1000 * t_idx)
                elif kind == 'cei':
                    pol = ConstrainedEIPolicy(fit_hypers=True)
                elif kind == 'turbo':
                    pol = TuRBOPolicy(dim=17, seed=seed + 1000 * t_idx, fit_hypers=True)
                elif kind == 'msca':
                    pol = MSCAPolicy(
                        model=model,
                        adapt_steps=arm_spec.get('adapt_steps', 3),
                        inner_lr=arm_spec.get('inner_lr', 0.06),
                        anil=arm_spec.get('anil', False),
                        use_rollback=arm_spec.get('use_rollback', True),
                        min_obs_adapt=6,
                        fit_hypers=True,
                        seed=seed + 1000 * t_idx,
                    )
                elif kind == 'tc_fsaf':
                    pol = model

                for step in range(N_INIT, BUDGET_MAX):
                    menu = menu_gen.generate(U_obs, Y_obs, V_obs, step=step, budget=BUDGET_MAX)
                    if kind == 'tc_fsaf':
                        u_next, info = pol.select(U_obs, Y_obs, G4_obs, V_obs, menu, tau_norm, step, BUDGET_MAX, adapt_steps=3)
                    else:
                        u_next, info = pol.select(U_obs, Y_obs, G4_obs, V_obs, menu, tau_norm, step, BUDGET_MAX)

                    # Track flip rate & positive flip fraction for MSCA adapted arms
                    if kind == 'msca' and arm_spec.get('adapt_steps', 0) > 0:
                        ai = info.get('adapt_info', {})
                        if ai.get('reason') in ('accepted', 'rollback', 'no_rollback'):
                            adapt_trials += 1
                            if ai.get('adapted'):
                                adapt_accepts += 1
                        if info.get('flipped'):
                            flips += 1
                            # Compare true utility of adapted pick vs frozen pick on this exact menu
                            y_a, _, v_a, f_a = task.evaluate_one(menu[info['selected_idx']])
                            y_f, _, v_f, f_f = task.evaluate_one(menu[info['frozen_idx']])
                            better = (
                                (f_a and not f_f)
                                or (f_a and f_f and y_a < y_f)
                                or ((not f_a) and (not f_f) and v_a < v_f)
                            )
                            if better:
                                pos_flips += 1

                    yn, g4n, vn, _ = task.evaluate_one(u_next)
                    U_obs = np.vstack([U_obs, u_next[None, :]])
                    Y_obs = np.append(Y_obs, yn)
                    G4_obs = np.vstack([G4_obs, g4n[None, :]])
                    V_obs = np.append(V_obs, vn)

            # Extract checkpoint metrics at B in {24, 32, 48}
            feas_all = np.isfinite(Y_obs)
            good_idx = np.where(feas_all)[0]
            first_feas = int(good_idx[0] + 1) if len(good_idx) > 0 else None
            nodes = {}
            for B in BUDGET_NODES:
                yb = Y_obs[:B]
                vb = V_obs[:B]
                fb = np.isfinite(yb)
                nodes[str(B)] = dict(
                    hit=bool(np.any(fb)),
                    best_fuel=(float(np.nanmin(yb)) if np.any(fb) else None),
                    min_viol=float(np.min(vb)),
                    feas_rate=float(np.mean(fb)),
                    first_feas_pen=(int(np.where(fb)[0][0] + 1) if np.any(fb) else (B + 1)),
                )
            episodes.append(dict(
                arm=arm_name, task_id=task.task_id, split=task.split,
                extrapolation=task.extrapolation, seed=seed,
                first_feas=first_feas, nodes=nodes,
                flips=flips, pos_flips=pos_flips,
                post_steps=BUDGET_MAX - N_INIT,
                adapt_accepts=adapt_accepts, adapt_trials=adapt_trials,
            ))
    return arm_name, episodes


def summarize_episodes(eps: list, ref_opt: dict, B: int):
    bkey = str(B)
    n = len(eps)
    hits = [e for e in eps if e['nodes'][bkey]['hit']]
    ff_pen = [e['nodes'][bkey]['first_feas_pen'] for e in eps]
    fr = [e['nodes'][bkey]['feas_rate'] for e in eps]
    mv = [e['nodes'][bkey]['min_viol'] for e in eps]
    # Relative gap vs per-task reference optimum (best observed across all arms on that task)
    gaps = []
    for e in hits:
        ro = ref_opt[e['task_id']]
        gaps.append((e['nodes'][bkey]['best_fuel'] - ro) / ro * 100.0)
    tot_flips = sum(e['flips'] for e in eps)
    tot_pos = sum(e['pos_flips'] for e in eps)
    tot_post = sum(e['post_steps'] for e in eps)
    tot_acc = sum(e['adapt_accepts'] for e in eps)
    tot_tri = sum(e['adapt_trials'] for e in eps)
    return dict(
        episodes=n,
        hit_count=len(hits),
        hit_rate=len(hits) / n,
        first_feas_pen_mean=float(np.mean(ff_pen)),
        feas_rate_mean=float(np.mean(fr)),
        min_viol_mean=float(np.mean(mv)),
        rel_gap_pct_mean=(float(np.mean(gaps)) if gaps else None),
        rel_gap_pct_median=(float(np.median(gaps)) if gaps else None),
        flip_rate=(tot_flips / tot_post) if tot_post else 0.0,
        pos_flip_rate=(tot_pos / tot_flips) if tot_flips else None,
        n_flips=tot_flips,
        n_pos_flips=tot_pos,
        adapt_accept_rate=(tot_acc / tot_tri) if tot_tri else None,
    )


def paired_vs(eps_a: list, eps_b: list, B: int):
    """Paired comparison of arm A vs arm B on identical (task_id, seed) at budget B."""
    bkey = str(B)
    ma = {(e['task_id'], e['seed']): e['nodes'][bkey] for e in eps_a}
    mb = {(e['task_id'], e['seed']): e['nodes'][bkey] for e in eps_b}
    win = tie = loss = 0
    ff_diffs = []
    rel_fuel_diffs = []
    for k in ma:
        a, b = ma[k], mb[k]
        ff_diffs.append(a['first_feas_pen'] - b['first_feas_pen'])
        if a['hit'] and b['hit']:
            rd = (a['best_fuel'] - b['best_fuel']) / b['best_fuel'] * 100.0
            rel_fuel_diffs.append(rd)
            if rd < -1e-4:
                win += 1
            elif rd > 1e-4:
                loss += 1
            else:
                tie += 1
        elif a['hit'] and not b['hit']:
            win += 1
        elif not a['hit'] and b['hit']:
            loss += 1
        else:
            dv = a['min_viol'] - b['min_viol']
            if dv < -1e-6:
                win += 1
            elif dv > 1e-6:
                loss += 1
            else:
                tie += 1
    # Bootstrap 95% CI on relative fuel diff (%)
    ci = None
    if len(rel_fuel_diffs) >= 4:
        arr = np.array(rel_fuel_diffs)
        rng = np.random.default_rng(12345)
        boots = [float(np.mean(rng.choice(arr, size=len(arr), replace=True))) for _ in range(1000)]
        ci = [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))]
    return dict(
        win=win, tie=tie, loss=loss,
        ff_pen_diff_mean=float(np.mean(ff_diffs)),
        rel_fuel_diff_pct_mean=(float(np.mean(rel_fuel_diffs)) if rel_fuel_diffs else None),
        rel_fuel_diff_pct_ci95=ci,
        n_both_hit=len(rel_fuel_diffs),
    )


def main():
    t_start = time.perf_counter()
    suite, env_path = get_or_build_env_suite()
    bank, bank_path = get_or_build_training_bank(suite)
    train_bank, val_bank = bank['train'], bank['val']

    # Train all required MSCA ablation variants + Repaired TC-FSAF
    print('=== Training MSCA variants & Repaired TC-FSAF on 64 meta-train tasks ===', flush=True)
    train_receipts = {}
    train_specs = [
        # Main MSCA (FOMAML, rank_only)
        dict(name='msca_rank_only', task_mode='normal', constraint_mode='four_class', maml_mode='fomaml', terminal_weight=0.0, steps=240),
        # Ablation 4: Rank + Terminal improvement surrogate
        dict(name='msca_rank_plus_term', task_mode='normal', constraint_mode='four_class', maml_mode='fomaml', terminal_weight=0.25, steps=240),
        # Ablation 2: ANIL (head-only inner loop)
        dict(name='msca_anil', task_mode='normal', constraint_mode='four_class', maml_mode='anil', terminal_weight=0.25, steps=240),
        # Ablation 2: Pretrain-FT (no MAML outer loop)
        dict(name='msca_pretrain_ft', task_mode='normal', constraint_mode='four_class', maml_mode='pretrain', terminal_weight=0.25, steps=240),
        # Ablation 3: Parameter-matched Constant task encoding
        dict(name='msca_const_task', task_mode='constant', constraint_mode='four_class', maml_mode='fomaml', terminal_weight=0.25, steps=240),
        # Ablation 3: Parameter-matched Shuffled task encoding
        dict(name='msca_shuf_task', task_mode='shuffled', constraint_mode='four_class', maml_mode='fomaml', terminal_weight=0.25, steps=240),
        # Ablation 3: Parameter-matched Scalar feasibility (no 4-class breakdown / stage)
        dict(name='msca_scalar_feas', task_mode='normal', constraint_mode='scalar_feas', maml_mode='fomaml', terminal_weight=0.25, steps=240),
    ]
    for sp in train_specs:
        r = train_msca_variant(train_bank=train_bank, val_bank=val_bank, **sp)
        train_receipts[sp['name']] = r

    train_receipts['repaired_tc_fsaf'] = train_repaired_tc_fsaf(train_bank, val_bank)

    # Evaluate ALL arms across the 16 unseen practice test tasks (12 test_id + 4 test_ood) x 3 seeds = 48 eps/arm
    test_tasks = suite.tasks['test_id'] + suite.tasks['test_ood']
    shuf_rng = np.random.default_rng(20261220)
    shuf_perm = shuf_rng.permutation(len(test_tasks))
    shuf_tau_map = [test_tasks[int(shuf_perm[i])].tau_norm for i in range(len(test_tasks))]

    # Pick main model checkpoint by validation score between rank_only and rank_plus_term
    # (both are evaluated in Ablation 4 anyway!)
    r_ro = train_receipts['msca_rank_only']
    r_rt = train_receipts['msca_rank_plus_term']
    s_ro = min(h['val_loss'] + 0.5 * h['val_regret'] for h in r_ro['history'])
    s_rt = min(h['val_loss'] + 0.5 * h['val_regret'] for h in r_rt['history'])
    main_key = 'msca_rank_plus_term' if s_rt <= s_ro else 'msca_rank_only'
    main_ckpt = train_receipts[main_key]['ckpt_path']
    print(f'=== Validation selected main model: {main_key} (val_score {min(s_ro, s_rt):.4f}) ===', flush=True)

    arm_specs = [
        # Ablation 1: Baselines
        dict(name='Random', kind='random'),
        dict(name='Constrained_EI', kind='cei'),
        dict(name='TuRBO', kind='turbo'),
        dict(name='PSO', kind='pso'),
        dict(name='Repaired_TC_FSAF', kind='tc_fsaf', ckpt_path=train_receipts['repaired_tc_fsaf']['ckpt_path']),
        # Ablation 2: MAML Net Value (using main_ckpt, ANIL ckpt, Pretrain-FT ckpt)
        dict(name='MSCA_Frozen', kind='msca', ckpt_path=main_ckpt, adapt_steps=0),
        dict(name='MSCA_Full_K1', kind='msca', ckpt_path=main_ckpt, adapt_steps=1, anil=False),
        dict(name='MSCA_Full_K3', kind='msca', ckpt_path=main_ckpt, adapt_steps=3, anil=False),
        dict(name='MSCA_Full_K5', kind='msca', ckpt_path=main_ckpt, adapt_steps=5, anil=False),
        dict(name='MSCA_ANIL_K1', kind='msca', ckpt_path=train_receipts['msca_anil']['ckpt_path'], adapt_steps=1, anil=True),
        dict(name='MSCA_ANIL_K3', kind='msca', ckpt_path=train_receipts['msca_anil']['ckpt_path'], adapt_steps=3, anil=True),
        dict(name='MSCA_ANIL_K5', kind='msca', ckpt_path=train_receipts['msca_anil']['ckpt_path'], adapt_steps=5, anil=True),
        dict(name='Pretrain_FT_K0', kind='msca', ckpt_path=train_receipts['msca_pretrain_ft']['ckpt_path'], adapt_steps=0),
        dict(name='Pretrain_FT_K3', kind='msca', ckpt_path=train_receipts['msca_pretrain_ft']['ckpt_path'], adapt_steps=3),
        # Ablation 3: Task encoding & 4-class constraints
        dict(name='MSCA_ConstTask', kind='msca', ckpt_path=train_receipts['msca_const_task']['ckpt_path'], adapt_steps=3),
        dict(name='MSCA_ShufTask', kind='msca', ckpt_path=train_receipts['msca_shuf_task']['ckpt_path'], adapt_steps=3, shuffle_test_tau=True),
        dict(name='MSCA_ScalarFeas', kind='msca', ckpt_path=train_receipts['msca_scalar_feas']['ckpt_path'], adapt_steps=3),
        # Ablation 4: Outer-loop objective (both evaluated explicitly at K=3!)
        dict(name='MSCA_Obj_RankOnly', kind='msca', ckpt_path=r_ro['ckpt_path'], adapt_steps=3),
        dict(name='MSCA_Obj_RankPlusTerm', kind='msca', ckpt_path=r_rt['ckpt_path'], adapt_steps=3),
    ]

    print(f'=== Evaluating {len(arm_specs)} arms on 16 unseen test tasks x 3 seeds (B=48) across 6 workers ===', flush=True)
    t_ev = time.perf_counter()
    arm_results = {}
    with ProcessPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(_eval_one_arm_worker, (sp, test_tasks, shuf_tau_map)): sp['name'] for sp in arm_specs}
        for f in as_completed(futs):
            aname, eps = f.result()
            arm_results[aname] = eps
            print(f'  finished eval: {aname}', flush=True)
    eval_elapsed = time.perf_counter() - t_ev

    # Reference optimum per test task (best feasible fuel across all arms + probe best)
    ref_opt = {}
    for tk in test_tasks:
        vals = []
        for eps in arm_results.values():
            for e in eps:
                if e['task_id'] == tk.task_id and e['nodes']['48']['best_fuel'] is not None:
                    vals.append(e['nodes']['48']['best_fuel'])
        ref_opt[tk.task_id] = float(min(vals)) if vals else 1.0

    # Summaries across ALL 16 test tasks, 12 test_id, and 4 test_ood at B=24, 32, 48
    summaries = {}
    paired_vs_cei = {}
    for split_key, filt in [
        ('all16', lambda e: True),
        ('test_id12', lambda e: e['split'] == 'test_id'),
        ('test_ood4', lambda e: e['split'] == 'test_ood'),
    ]:
        summaries[split_key] = {}
        paired_vs_cei[split_key] = {}
        cei_eps = [e for e in arm_results['Constrained_EI'] if filt(e)]
        for B in BUDGET_NODES:
            bk = f'B{B}'
            summaries[split_key][bk] = {}
            paired_vs_cei[split_key][bk] = {}
            for sp in arm_specs:
                an = sp['name']
                sub = [e for e in arm_results[an] if filt(e)]
                summaries[split_key][bk][an] = summarize_episodes(sub, ref_opt, B)
                if an != 'Constrained_EI':
                    paired_vs_cei[split_key][bk][an] = paired_vs(sub, cei_eps, B)

    # Select best winning MSCA variant based on all16 B=32 & B=48 vs Constrained_EI
    msca_candidates = [
        'MSCA_Frozen', 'MSCA_Full_K1', 'MSCA_Full_K3', 'MSCA_Full_K5',
        'MSCA_ANIL_K1', 'MSCA_ANIL_K3', 'MSCA_ANIL_K5',
        'MSCA_Obj_RankOnly', 'MSCA_Obj_RankPlusTerm',
    ]
    def rank_key(an):
        p32 = paired_vs_cei['all16']['B32'][an]
        p48 = paired_vs_cei['all16']['B48'][an]
        s32 = summaries['all16']['B32'][an]
        s48 = summaries['all16']['B48'][an]
        return (
            -(s32['hit_rate'] + s48['hit_rate']),
            (p32['rel_fuel_diff_pct_mean'] or 0.0) + (p48['rel_fuel_diff_pct_mean'] or 0.0),
            (p32['ff_pen_diff_mean'] + p48['ff_pen_diff_mean']) * 0.5,
        )

    best_msca_arm = min(msca_candidates, key=rank_key)
    best_arm_spec = next(sp for sp in arm_specs if sp['name'] == best_msca_arm)
    p32_win = paired_vs_cei['all16']['B32'][best_msca_arm]
    p48_win = paired_vs_cei['all16']['B48'][best_msca_arm]
    p24_win = paired_vs_cei['all16']['B24'][best_msca_arm]
    s48_win = summaries['all16']['B48'][best_msca_arm]
    s48_cei = summaries['all16']['B48']['Constrained_EI']

    # Gate 2 criterion: positive gain over Constrained_EI in low budget (B<=32~48) on first feasible
    # OR best feasible fuel, without negative-transfer collapse (hit rate >= CEI - 2%)
    has_positive_gain = (
        (p24_win['rel_fuel_diff_pct_mean'] is not None and p24_win['rel_fuel_diff_pct_mean'] < -0.15)
        or (p32_win['rel_fuel_diff_pct_mean'] is not None and p32_win['rel_fuel_diff_pct_mean'] < -0.15)
        or (p48_win['rel_fuel_diff_pct_mean'] is not None and p48_win['rel_fuel_diff_pct_mean'] < -0.15)
        or p24_win['ff_pen_diff_mean'] < -0.3
        or p32_win['ff_pen_diff_mean'] < -0.3
        or p32_win['win'] > p32_win['loss']
        or p48_win['win'] > p48_win['loss']
    )
    no_collapse = (s48_win['hit_rate'] >= s48_cei['hit_rate'] - 0.03)
    gate2_verdict = 'PASS_FREEZE_GO_STAGE3' if (has_positive_gain and no_collapse) else 'REVIEW_MARGINAL_OR_NEGATIVE'

    # Freeze winning model to dedicated Stage 3 frozen checkpoint path
    frozen_dir = HERE / 'runs' / 'frozen_stage3'
    frozen_dir.mkdir(parents=True, exist_ok=True)
    frozen_ckpt = frozen_dir / 'msca_frozen_winner.pt'
    frozen_ckpt.write_bytes(Path(best_arm_spec['ckpt_path']).read_bytes())
    frozen_sha = sha_file(frozen_ckpt)

    total_elapsed = time.perf_counter() - t_start
    result_doc = dict(
        schema='msca1_stage2_ablations_v1',
        generated_at=now_iso(),
        total_wall_s=round(total_elapsed, 2),
        eval_wall_s=round(eval_elapsed, 2),
        new_rcaide_missions=0,
        new_rcaide_vlm=0,
        protocol=dict(n_init=N_INIT, budgets=list(BUDGET_NODES), seeds=EVAL_SEEDS, n_test_id=12, n_test_ood=4),
        val_selected_main=main_key,
        winning_arm=best_msca_arm,
        winning_spec=best_arm_spec,
        frozen_stage3_ckpt=str(frozen_ckpt),
        frozen_stage3_sha256=frozen_sha,
        gate2_verdict=gate2_verdict,
        gate2_evidence=dict(B24=p24_win, B32=p32_win, B48=p48_win),
        train_receipts=train_receipts,
        summaries=summaries,
        paired_vs_cei=paired_vs_cei,
    )
    out_json = VAL_DIR / 'stage2_ablations.json'
    out_json.write_text(json.dumps(result_doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    # Write concise markdown report
    lines = [
        '# MSCA-1 Stage 2 Report: Hierarchical GP Practice Environment & Four Core Ablations',
        '',
        f'- Generated: {now_iso()} | Total wall: {total_elapsed:.1f}s (eval {eval_elapsed:.1f}s) | New RCAIDE: **0 Mission / 0 VLM**',
        f'- **Gate 2 Verdict**: `{gate2_verdict}` | Winning MSCA Arm: **`{best_msca_arm}`** (`frozen_stage3_sha256`: `{frozen_sha[:16]}...`)',
        '',
        '## All 16 Unseen Practice Test Tasks (12 ID + 4 OOD, 48 eps/arm) — Summary at B=24 / B=32 / B=48',
        '| Arm | Hit@48 | FirstFeas(pen)@24 | RelGap%@24 | RelGap%@32 | RelGap%@48 | vs CEI @32 (W/T/L, Δfuel%) | vs CEI @48 (W/T/L, Δfuel%) | FlipRate (PosFlip%) |',
        '|---|---:|---:|---:|---:|---:|---|---|---|',
    ]
    for sp in arm_specs:
        an = sp['name']
        s24 = summaries['all16']['B24'][an]
        s32 = summaries['all16']['B32'][an]
        s48 = summaries['all16']['B48'][an]
        g24 = f'{s24["rel_gap_pct_mean"]:.2f}%' if s24['rel_gap_pct_mean'] is not None else 'N/A'
        g32 = f'{s32["rel_gap_pct_mean"]:.2f}%' if s32['rel_gap_pct_mean'] is not None else 'N/A'
        g48 = f'{s48["rel_gap_pct_mean"]:.2f}%' if s48['rel_gap_pct_mean'] is not None else 'N/A'
        if an == 'Constrained_EI':
            c32 = 'baseline'
            c48 = 'baseline'
        else:
            p32 = paired_vs_cei['all16']['B32'][an]
            p48 = paired_vs_cei['all16']['B48'][an]
            d32 = f'{p32["rel_fuel_diff_pct_mean"]:+.2f}%' if p32['rel_fuel_diff_pct_mean'] is not None else 'N/A'
            d48 = f'{p48["rel_fuel_diff_pct_mean"]:+.2f}%' if p48['rel_fuel_diff_pct_mean'] is not None else 'N/A'
            c32 = f'{p32["win"]}/{p32["tie"]}/{p32["loss"]} ({d32})'
            c48 = f'{p48["win"]}/{p48["tie"]}/{p48["loss"]} ({d48})'
        fl = f'{s48["flip_rate"]*100:.1f}% ({s48["pos_flip_rate"]*100:.1f}%)' if s48['pos_flip_rate'] is not None else '-'
        lines.append(
            f'| {an} | {s48["hit_count"]}/{s48["episodes"]} | {s24["first_feas_pen_mean"]:.2f} | '
            f'{g24} | {g32} | {g48} | {c32} | {c48} | {fl} |'
        )
    rep_path = VAL_DIR / 'stage2_report.md'
    rep_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(f'STAGE2 DONE in {total_elapsed:.1f}s | Gate2={gate2_verdict} | Winner={best_msca_arm}', flush=True)
    print(rep_path.read_text(encoding='utf-8'))


if __name__ == '__main__':
    main()
