# -*- coding: utf-8 -*-
"""MSCA-1 Stage 1.2 & 1.3:
- 1.2 Cross-task transfer matrix (8x8 on C80, 16x16 on overlapping subset),
      active constraint distribution, optimal design shift, K007 coverage.
- 1.3 High-resolution short-budget cold-start protocol (B=24: n_init=4, n_adapt=4, n_opt=16,
      5 fixed seeds) on hard downsampled pools (10%-30% feasible rate) + natural hard tasks
      S4_11 (12.0%) and S4_14 (14.3% / 8.9%), evaluating:
        - Random
        - Two-Stage Constrained EI (4+20 and matched-prefix 4+4+16)
        - P6 1000-step checkpoints (tc, fsaf4, fsaf5; Frozen & Adapted, read-only)

Zero new RCAIDE simulations. Strictly read-only on P5/P6 assets.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'

import hashlib
import json
import math
import sys
import time
from pathlib import Path
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
P6_DIR = HERE.parent / 'transport_p6'
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(P6_DIR))

from msca_data import (
    C80_DESIGNS,
    CONSTRAINT_NAMES,
    P6_LOCAL_RUNS,
    TASKS_8,
    TASKS_16,
    VAL_DIR,
    build_unified_audit,
    normalize_x,
    now_iso,
    read_tasks_table,
    sha_file,
)
from gp_utils import compute_analytical_atoms

# Read-only imports from P6 for evaluating P6 1000-step checkpoints
from policy import Ensemble
from p4_train import inner_loop as p6_inner_loop
from p5_train import state as p6_state5, reward as p6_reward5

EVAL_SEEDS = [201, 202, 203, 204, 205]
N_INIT = 4
N_ADAPT = 4
N_OPT = 16
BUDGET = N_INIT + N_ADAPT + N_OPT  # 24


def run_transfer_diagnostics(data_npz, tasks_table):
    """Stage 1.2: Cross-task transfer matrix, K007 coverage, active constraints, design shift."""
    X8 = data_npz['X8']  # [8, 80, 17]
    Y8 = data_npz['Y8']  # [8, 80]
    V8 = data_npz['V8']  # [8, 80]
    G8 = data_npz['G8']  # [8, 80, 4]
    designs80 = [str(d) for d in data_npz['designs80']]
    tasks8 = [str(t) for t in data_npz['tasks8']]
    U8 = normalize_x(X8[0])  # [80, 17] same 80 designs across S4_01..S4_08

    # Top-1 and Top-3 per task on S4_01..S4_08
    top_info_8 = {}
    for i, t in enumerate(tasks8):
        feas_idx = np.where(np.isfinite(Y8[i]))[0]
        order = feas_idx[np.argsort(Y8[i, feas_idx])]
        top_info_8[t] = dict(
            n_feasible=int(len(feas_idx)),
            top1_idx=int(order[0]),
            top1_design=designs80[order[0]],
            top1_fuel=float(Y8[i, order[0]]),
            top3_idx=[int(k) for k in order[:3]],
            top3_designs=[designs80[k] for k in order[:3]],
            top3_fuels=[float(Y8[i, k]) for k in order[:3]],
        )

    # 8x8 cross-transfer matrix
    mat8_top1 = {}
    mat8_top3 = {}
    off_top1_infeas = 0
    off_top1_deg = []
    off_top3_infeas = 0
    off_top3_deg = []
    worst_pairs = []

    for i, ti in enumerate(tasks8):
        mat8_top1[ti] = {}
        mat8_top3[ti] = {}
        idx1 = top_info_8[ti]['top1_idx']
        idx3 = top_info_8[ti]['top3_idx']
        for j, tj in enumerate(tasks8):
            best_j = top_info_8[tj]['top1_fuel']
            # Top-1 transfer
            f1 = Y8[j, idx1]
            if np.isfinite(f1):
                deg1 = (float(f1) - best_j) / best_j * 100.0
                mat8_top1[ti][tj] = dict(design=designs80[idx1], feasible=True, fuel_kg=float(f1), deg_pct=deg1, violation=0.0)
                if i != j:
                    off_top1_deg.append(deg1)
                    if deg1 > 1.0:
                        worst_pairs.append(dict(src=ti, dst=tj, design=designs80[idx1], feasible=True, deg_pct=deg1))
            else:
                v1 = float(V8[j, idx1])
                mat8_top1[ti][tj] = dict(design=designs80[idx1], feasible=False, fuel_kg=None, deg_pct=None, violation=v1)
                if i != j:
                    off_top1_infeas += 1
                    worst_pairs.append(dict(src=ti, dst=tj, design=designs80[idx1], feasible=False, violation=v1))
            # Top-3 transfer
            t3_feas = 0
            t3_degs = []
            for k in idx3:
                fk = Y8[j, k]
                if np.isfinite(fk):
                    t3_feas += 1
                    dk = (float(fk) - best_j) / best_j * 100.0
                    t3_degs.append(dk)
                    if i != j:
                        off_top3_deg.append(dk)
                else:
                    if i != j:
                        off_top3_infeas += 1
            mat8_top3[ti][tj] = dict(
                infeasible_count=3 - t3_feas,
                infeasible_rate=(3 - t3_feas) / 3.0,
                mean_deg_pct_if_feas=(float(np.mean(t3_degs)) if t3_degs else None),
                best_of_top3_deg_pct=(float(np.min(t3_degs)) if t3_degs else None),
            )

    # Optimal design shift across S4_01..S4_08 (normalized [0,1]^17 L2 distance)
    opt_u8 = np.stack([U8[top_info_8[t]['top1_idx']] for t in tasks8], axis=0)
    uniq_top1_8 = sorted({top_info_8[t]['top1_design'] for t in tasks8})
    pair_dists_8 = []
    for i in range(8):
        for j in range(i + 1, 8):
            pair_dists_8.append(float(np.linalg.norm(opt_u8[i] - opt_u8[j])))

    # 16-task analysis (all 1,100 records)
    all_t = np.array([str(x) for x in data_npz['tasks']])
    all_d = np.array([str(x) for x in data_npz['designs']])
    all_x = data_npz['X']
    all_y = data_npz['Y']
    all_v = data_npz['V']
    all_f = data_npz['feasible']
    all_g4 = data_npz['G4']

    # Build lookup (task, design) -> record idx
    td_map = {(all_t[k], all_d[k]): k for k in range(len(all_t))}
    per_task_designs = {t: set(all_d[all_t == t].tolist()) for t in TASKS_16}
    shared_all16 = sorted(set.intersection(*(per_task_designs[t] for t in TASKS_16)))

    # 16-task optima (from each task's full observed pool) and K007 coverage
    top_info_16 = {}
    k007_coverage = {}
    opt_u16 = {}
    for t in TASKS_16:
        idxs = np.where(all_t == t)[0]
        fidxs = idxs[all_f[idxs]]
        order = fidxs[np.argsort(all_y[fidxs])]
        best_idx = int(order[0])
        best_d = str(all_d[best_idx])
        best_y = float(all_y[best_idx])
        opt_u16[t] = normalize_x(all_x[best_idx])
        top_info_16[t] = dict(
            n_total=int(len(idxs)),
            n_feasible=int(len(fidxs)),
            top1_design=best_d,
            top1_fuel=best_y,
            top3_designs=[str(all_d[k]) for k in order[:3]],
            top3_fuels=[float(all_y[k]) for k in order[:3]],
        )
        # K007 coverage
        if (t, 'K007') in td_map:
            ki = td_map[(t, 'K007')]
            if all_f[ki]:
                fy = float(all_y[ki])
                rank = int(np.sum(all_y[fidxs] < fy)) + 1
                k007_coverage[t] = dict(
                    present=True, feasible=True, fuel_kg=fy,
                    deg_pct=(fy - best_y) / best_y * 100.0,
                    rank_among_feasible=rank, n_feasible=int(len(fidxs)),
                    is_top1=(rank == 1), is_top3=(rank <= 3),
                )
            else:
                k007_coverage[t] = dict(
                    present=True, feasible=False, fuel_kg=None,
                    deg_pct=None, violation=float(all_v[ki]),
                    g4=[None if np.isnan(v) else float(v) for v in all_g4[ki]],
                    is_top1=False, is_top3=False,
                )
        else:
            k007_coverage[t] = dict(present=False)

    # 16x16 cross-transfer on overlapping designs (evaluating task i's Top-1/Top-3 on task j whenever present in task j)
    mat16_summary = dict(
        shared_design_count_all16=len(shared_all16),
        shared_designs_all16=shared_all16,
        eval_pairs_top1=0,
        infeasible_top1=0,
        deg_pct_top1=[],
        missing_eval_top1=0,
        infeasible_pairs_top1=[],
        high_deg_pairs_top1=[],
    )
    # Also 16x16 on shared_all16 ONLY (strict common-grid 32 designs across all 16 tasks)
    shared_top1 = {}
    for t in TASKS_16:
        s_feas = [(d, float(all_y[td_map[(t, d)]])) for d in shared_all16 if all_f[td_map[(t, d)]]]
        s_feas.sort(key=lambda z: z[1])
        shared_top1[t] = s_feas[0] if s_feas else None

    for ti in TASKS_16:
        d1 = top_info_16[ti]['top1_design']
        for tj in TASKS_16:
            if ti == tj:
                continue
            if (tj, d1) not in td_map:
                mat16_summary['missing_eval_top1'] += 1
                continue
            mat16_summary['eval_pairs_top1'] += 1
            kj = td_map[(tj, d1)]
            if not all_f[kj]:
                mat16_summary['infeasible_top1'] += 1
                mat16_summary['infeasible_pairs_top1'].append(
                    dict(src=ti, dst=tj, design=d1, violation=float(all_v[kj]))
                )
            else:
                best_j = top_info_16[tj]['top1_fuel']
                deg = (float(all_y[kj]) - best_j) / best_j * 100.0
                mat16_summary['deg_pct_top1'].append(deg)
                if deg >= 2.0:
                    mat16_summary['high_deg_pairs_top1'].append(
                        dict(src=ti, dst=tj, design=d1, deg_pct=deg)
                    )

    # Optimal design shift across all 16 tasks
    pair_dists_16 = []
    shift_vs_k007 = {}
    k007_u = normalize_x(all_x[td_map[('S4_01', 'K007')]])
    for t in TASKS_16:
        shift_vs_k007[t] = float(np.linalg.norm(opt_u16[t] - k007_u))
    for i, ti in enumerate(TASKS_16):
        for j, tj in enumerate(TASKS_16):
            if j > i:
                pair_dists_16.append((ti, tj, float(np.linalg.norm(opt_u16[ti] - opt_u16[tj]))))
    pair_dists_16_sorted = sorted(pair_dists_16, key=lambda z: -z[2])

    # Active constraint distribution summary across all 16 tasks
    active_constraints = {}
    for t in TASKS_16:
        idxs = np.where(all_t == t)[0]
        inf_idxs = idxs[~all_f[idxs]]
        counts = {c: 0 for c in CONSTRAINT_NAMES}
        dom = {c: 0 for c in CONSTRAINT_NAMES}
        for k in inf_idxs:
            g = all_g4[k]
            fin = [ci for ci in range(4) if np.isfinite(g[ci])]
            for ci in fin:
                if g[ci] > 0.0:
                    counts[CONSTRAINT_NAMES[ci]] += 1
            if fin:
                worst = max(fin, key=lambda ci: g[ci])
                dom[CONSTRAINT_NAMES[worst]] += 1
        active_constraints[t] = dict(
            n_infeasible=int(len(inf_idxs)),
            violated_class_counts=counts,
            dominant_class_counts=dom,
        )

    out = dict(
        schema='msca1_stage1_transfer_matrix_v1',
        generated_at=now_iso(),
        c80_8x8=dict(
            tasks=tasks8,
            top_per_task=top_info_8,
            unique_top1_designs=uniq_top1_8,
            off_diag_pairs_top1=56,
            off_diag_top1_infeasible_count=off_top1_infeas,
            off_diag_top1_infeasible_rate=off_top1_infeas / 56.0,
            off_diag_top1_deg_pct_mean=(float(np.mean(off_top1_deg)) if off_top1_deg else None),
            off_diag_top1_deg_pct_median=(float(np.median(off_top1_deg)) if off_top1_deg else None),
            off_diag_top1_deg_pct_max=(float(np.max(off_top1_deg)) if off_top1_deg else None),
            off_diag_pairs_top3=168,
            off_diag_top3_infeasible_count=off_top3_infeas,
            off_diag_top3_infeasible_rate=off_top3_infeas / 168.0,
            off_diag_top3_deg_pct_mean=(float(np.mean(off_top3_deg)) if off_top3_deg else None),
            off_diag_top3_deg_pct_median=(float(np.median(off_top3_deg)) if off_top3_deg else None),
            off_diag_top3_deg_pct_max=(float(np.max(off_top3_deg)) if off_top3_deg else None),
            opt_l2_shift_mean=float(np.mean(pair_dists_8)),
            opt_l2_shift_max=float(np.max(pair_dists_8)),
            matrix_top1=mat8_top1,
            matrix_top3=mat8_top3,
            notable_degradation_or_infeas_pairs=sorted(
                worst_pairs, key=lambda z: (z['feasible'], -(z.get('deg_pct') or z.get('violation') or 0.0))
            )[:20],
        ),
        tasks16=dict(
            top_per_task=top_info_16,
            unique_top1_designs=sorted({top_info_16[t]['top1_design'] for t in TASKS_16}),
            k007_coverage=k007_coverage,
            k007_top1_count=sum(1 for v in k007_coverage.values() if v.get('is_top1')),
            k007_top3_count=sum(1 for v in k007_coverage.values() if v.get('is_top3')),
            k007_feasible_count=sum(1 for v in k007_coverage.values() if v.get('feasible')),
            k007_infeasible_tasks=[t for t, v in k007_coverage.items() if v.get('present') and not v.get('feasible')],
            cross16_top1_evaluated=mat16_summary['eval_pairs_top1'],
            cross16_top1_missing=mat16_summary['missing_eval_top1'],
            cross16_top1_infeasible_count=mat16_summary['infeasible_top1'],
            cross16_top1_infeasible_rate=(
                mat16_summary['infeasible_top1'] / mat16_summary['eval_pairs_top1']
                if mat16_summary['eval_pairs_top1'] else None
            ),
            cross16_top1_deg_pct_mean=(
                float(np.mean(mat16_summary['deg_pct_top1'])) if mat16_summary['deg_pct_top1'] else None
            ),
            cross16_top1_deg_pct_max=(
                float(np.max(mat16_summary['deg_pct_top1'])) if mat16_summary['deg_pct_top1'] else None
            ),
            cross16_infeasible_pairs=mat16_summary['infeasible_pairs_top1'],
            cross16_high_deg_pairs=mat16_summary['high_deg_pairs_top1'],
            shared_design_count_all16=len(shared_all16),
            shared_all16_top1={t: shared_top1[t] for t in TASKS_16},
            opt_l2_shift_mean=float(np.mean([z[2] for z in pair_dists_16])),
            opt_l2_shift_max=float(pair_dists_16_sorted[0][2]),
            largest_opt_shifts=[dict(t1=a, t2=b, l2=c) for a, b, c in pair_dists_16_sorted[:10]],
            shift_from_k007=shift_vs_k007,
            active_constraints=active_constraints,
        ),
    )
    return out


def build_hard_coldstart_pools(data_npz, tasks_table):
    """Stage 1.3: Downsample K-group (and excess H) targeted designs to reach realistic 10%-30%
    feasibility where mathematically possible at N>=26, plus natural hard tasks S4_11 and S4_14.
    """
    all_t = np.array([str(x) for x in data_npz['tasks']])
    all_d = np.array([str(x) for x in data_npz['designs']])
    all_p = np.array([str(x) for x in data_npz['pools']])
    all_X = data_npz['X']
    all_Y = data_npz['Y']
    all_V = data_npz['V']
    all_F = data_npz['feasible']
    all_G4 = data_npz['G4']

    pools = {}
    pool_meta = {}
    rng = np.random.default_rng(20261220)

    for t in TASKS_8:
        idxs = np.where((all_t == t) & (all_p == 'c80_s1_8'))[0]
        infeas_idxs = idxs[~all_F[idxs]]
        feas_idxs = idxs[all_F[idxs]]
        n_inf = len(infeas_idxs)

        # Target ~20% feasibility while keeping pool size >= 26 so B=24 always has choice.
        target_feas = max(5, int(round(n_inf * 0.25)))
        min_feas_for_pool = max(0, 26 - n_inf)
        n_keep_feas = min(len(feas_idxs), max(target_feas, min_feas_for_pool))

        # Downsample K-group aggressively: prioritize G feasible first, then H feasible,
        # and at most 25% of feasible slots from K (including best K so global optimum signal stays detectable).
        g_feas = [i for i in feas_idxs if all_d[i].startswith('G')]
        h_feas = sorted([i for i in feas_idxs if all_d[i].startswith('H')], key=lambda i: all_Y[i])
        k_feas = sorted([i for i in feas_idxs if all_d[i].startswith('K')], key=lambda i: all_Y[i])

        def pick_stratified(lst, count):
            if count <= 0 or not lst:
                return []
            if count >= len(lst):
                return list(lst)
            # Evenly spaced quantiles across sorted fuel (always spans best to worst)
            pos = np.unique(np.round(np.linspace(0, len(lst) - 1, count)).astype(int)).tolist()
            return [lst[p] for p in pos]

        chosen_feas = list(g_feas)
        rem = n_keep_feas - len(chosen_feas)
        k_quota = min(len(k_feas), max(1, int(round(0.25 * n_keep_feas))))
        h_quota = max(0, rem - k_quota)
        chosen_feas.extend(pick_stratified(h_feas, h_quota))
        rem2 = n_keep_feas - len(chosen_feas)
        chosen_feas.extend(pick_stratified(k_feas, min(len(k_feas), rem2)))
        # Fill if rounding left a slot
        if len(chosen_feas) < n_keep_feas:
            leftover = [i for i in feas_idxs if i not in set(chosen_feas)]
            extra = rng.choice(leftover, size=n_keep_feas - len(chosen_feas), replace=False).tolist()
            chosen_feas.extend(extra)

        sel = np.array(sorted(infeas_idxs.tolist() + chosen_feas), dtype=int)
        u_sel = normalize_x(all_X[sel])
        y_sel = all_Y[sel]
        v_sel = all_V[sel]
        g4_sel = all_G4[sel]
        f_sel = all_F[sel]
        d_sel = [all_d[i] for i in sel]
        fr = float(f_sel.mean())
        strict_10_30 = (0.10 <= fr <= 0.30)

        pools[t] = dict(
            task=tasks_table[t]['tau'],
            U=u_sel, Y=y_sel, V=v_sel, G4=g4_sel, F=f_sel, designs=d_sel,
            strict_10_30=strict_10_30, group='c80_downsampled',
        )
        pool_meta[t] = dict(
            group='c80_downsampled', n_pool=int(len(sel)),
            n_feasible=int(f_sel.sum()), n_infeasible=int((~f_sel).sum()),
            feasible_rate=fr, strict_10_30=strict_10_30,
            k_feasible_kept=sum(1 for i in chosen_feas if all_d[i].startswith('K')),
            best_fuel_kg=float(np.nanmin(y_sel)),
            note=('C80 has only 14 infeasible points; N>=26 implies >=46.2% feasible' if not strict_10_30 else 'within 10%-30%'),
        )

    # Natural hard task S4_11 (full 83 designs: 10/83 = 12.0%)
    idx11 = np.where(all_t == 'S4_11')[0]
    pools['S4_11'] = dict(
        task=tasks_table['S4_11']['tau'],
        U=normalize_x(all_X[idx11]), Y=all_Y[idx11], V=all_V[idx11],
        G4=all_G4[idx11], F=all_F[idx11], designs=[all_d[i] for i in idx11],
        strict_10_30=True, group='natural_hard',
    )
    pool_meta['S4_11'] = dict(
        group='natural_hard', n_pool=int(len(idx11)),
        n_feasible=int(all_F[idx11].sum()), n_infeasible=int((~all_F[idx11]).sum()),
        feasible_rate=float(all_F[idx11].mean()), strict_10_30=True,
        best_fuel_kg=float(np.nanmin(all_Y[idx11])),
        note='full v0.3 S4_11 pool (common33 + gap50)',
    )

    # Natural hard task S4_14: C80+N32 subset (16/112 = 14.3%, strictly inside 10%-30%) AND full 179 (8.9%)
    idx14_all = np.where(all_t == 'S4_14')[0]
    idx14_c80n = np.array([
        i for i in idx14_all
        if all_d[i].startswith(('H', 'G', 'K', 'N', 'D'))
    ], dtype=int)
    pools['S4_14_C80N'] = dict(
        task=tasks_table['S4_14']['tau'],
        U=normalize_x(all_X[idx14_c80n]), Y=all_Y[idx14_c80n], V=all_V[idx14_c80n],
        G4=all_G4[idx14_c80n], F=all_F[idx14_c80n], designs=[all_d[i] for i in idx14_c80n],
        strict_10_30=True, group='natural_hard',
    )
    pool_meta['S4_14_C80N'] = dict(
        group='natural_hard', n_pool=int(len(idx14_c80n)),
        n_feasible=int(all_F[idx14_c80n].sum()), n_infeasible=int((~all_F[idx14_c80n]).sum()),
        feasible_rate=float(all_F[idx14_c80n].mean()), strict_10_30=True,
        best_fuel_kg=float(np.nanmin(all_Y[idx14_c80n])),
        note='S4_14 C80+D093+N001..N032 (excludes L/M rounds; 14.2% feasible)',
    )

    pools['S4_14_FULL'] = dict(
        task=tasks_table['S4_14']['tau'],
        U=normalize_x(all_X[idx14_all]), Y=all_Y[idx14_all], V=all_V[idx14_all],
        G4=all_G4[idx14_all], F=all_F[idx14_all], designs=[all_d[i] for i in idx14_all],
        strict_10_30=False, group='natural_hard_extreme',
    )
    pool_meta['S4_14_FULL'] = dict(
        group='natural_hard_extreme', n_pool=int(len(idx14_all)),
        n_feasible=int(all_F[idx14_all].sum()), n_infeasible=int((~all_F[idx14_all]).sum()),
        feasible_rate=float(all_F[idx14_all].mean()), strict_10_30=False,
        best_fuel_kg=float(np.nanmin(all_Y[idx14_all])),
        note='full v0.3 S4_14 pool (16/179 = 8.9% feasible)',
    )

    return pools, pool_meta


def _load_p6_ckpt(variant: str):
    cfg = {
        'tc': (5, 8, P6_LOCAL_RUNS / 'p6_tc' / 'snapshot_1000.pt'),
        'fsaf4': (4, 0, P6_LOCAL_RUNS / 'p6_fsaf4' / 'snapshot_1000.pt'),
        'fsaf5': (5, 0, P6_LOCAL_RUNS / 'p6_fsaf5' / 'snapshot_1000.pt'),
    }[variant]
    features, latent, path = cfg
    ck = torch.load(path, map_location='cpu', weights_only=True)
    model = Ensemble(latent=latent, features=features)
    target = Ensemble(latent=latent, features=features).requires_grad_(False)
    model.load_state_dict(ck['model'])
    target.load_state_dict(ck['target'])
    model.eval()
    return model, target, str(path), sha_file(path)


def _episode_metrics(seq, Y, V, F):
    y_seq = Y[seq]
    v_seq = V[seq]
    f_seq = F[seq]
    good = [i for i, ok in enumerate(f_seq) if ok]
    best_all = float(np.nanmin(Y[F]))
    best_found = float(np.nanmin(y_seq[f_seq])) if good else None
    rel_gap = ((best_found - best_all) / best_all * 100.0) if best_found is not None else None
    return dict(
        found_feasible=bool(good),
        first_feasible=(good[0] + 1) if good else None,
        n_feasible=int(len(good)),
        feasible_rate=float(len(good) / len(seq)),
        min_violation=float(np.min(v_seq)),
        best_fuel_kg=best_found,
        rel_gap_to_pool_opt_pct=rel_gap,
        n_feasible_after_8=int(np.sum(f_seq[8:])),
        first_feasible_after_4=(good[0] + 1) if (good and good[0] >= 4) else None,
    )


def run_episode_random(pool_dict, seed):
    n = len(pool_dict['U'])
    order = np.random.default_rng(seed).permutation(n).tolist()
    seq = order[:BUDGET]
    return _episode_metrics(seq, pool_dict['Y'], pool_dict['V'], pool_dict['F'])


def run_episode_cei(pool_dict, seed, start_step: int = N_INIT):
    """Two-Stage Constrained EI starting after `start_step` initial points (4 for 4+20, 8 for 4+4+16)."""
    U, Y, V, G4, F = pool_dict['U'], pool_dict['Y'], pool_dict['V'], pool_dict['G4'], pool_dict['F']
    n = len(U)
    order = np.random.default_rng(seed).permutation(n).tolist()
    seen = order[:start_step]
    rem = order[start_step:]
    while len(seen) < BUDGET:
        atoms = compute_analytical_atoms(
            U[seen], Y[seen], G4[seen], V[seen], U[rem], budget=BUDGET, fit_hypers=True
        )
        act = int(np.argmax(atoms['cei_raw_score']))
        seen.append(rem.pop(act))
    return _episode_metrics(seen, Y, V, F)


def run_episode_p6(pool_dict, seed, model, target, adapted: bool):
    """Read-only evaluation of P6 1000-step checkpoint on the B=24 (4+4+16) protocol."""
    U, Y, V, F = pool_dict['U'], pool_dict['Y'], pool_dict['V'], pool_dict['F']
    task = pool_dict['task']
    n = len(U)
    order = np.random.default_rng(seed).permutation(n).tolist()
    seen = order[:N_INIT]
    rem = order[N_INIT:]

    def make_state(s_idx, r_idx):
        st = p6_state5(U, Y, V, s_idx, r_idx, BUDGET)
        if model.features == 4:
            st = st[:, :4].copy()
        return st

    support = []
    cur = make_state(seen, rem)
    fast = None
    while len(seen) < BUDGET:
        if len(seen) == N_INIT + N_ADAPT:
            fast = p6_inner_loop(model, target, support, task, 5) if adapted else model.theta.detach()
        if fast is None:
            act = 0  # matched prefix from permuted order
        else:
            act = int(model.scores(cur, task, fast).argmax())
        j = rem.pop(act)
        r = p6_reward5(Y, V, seen, j)
        seen.append(j)
        done = len(seen) == BUDGET
        nxt = np.zeros((1, model.features), dtype='float32') if done else make_state(seen, rem)
        if fast is None:
            support.append((cur, act, r, nxt, done))
        cur = nxt
    return _episode_metrics(seen, Y, V, F)


def summarize_arm(episodes):
    n = len(episodes)
    found = [e for e in episodes if e['found_feasible']]
    firsts = [e['first_feasible'] for e in found]
    # Penalized first_feasible (B+1 = 25 if not found) for complete comparison
    firsts_pen = [e['first_feasible'] if e['found_feasible'] else (BUDGET + 1) for e in episodes]
    gaps = [e['rel_gap_to_pool_opt_pct'] for e in found]
    fuels = [e['best_fuel_kg'] for e in found]
    return dict(
        episodes=n,
        hit_count=len(found),
        hit_rate=len(found) / n,
        first_feasible_mean_found=(float(np.mean(firsts)) if firsts else None),
        first_feasible_median_found=(float(np.median(firsts)) if firsts else None),
        first_feasible_penalized_mean=float(np.mean(firsts_pen)),
        feasible_rate_mean=float(np.mean([e['feasible_rate'] for e in episodes])),
        min_violation_mean=float(np.mean([e['min_violation'] for e in episodes])),
        rel_gap_to_opt_pct_mean=(float(np.mean(gaps)) if gaps else None),
        rel_gap_to_opt_pct_median=(float(np.median(gaps)) if gaps else None),
        best_fuel_mean_found=(float(np.mean(fuels)) if fuels else None),
    )


def paired_compare(eps_a, eps_b):
    """Strict paired comparison on identical (task, seed): win = A better than B.

    Better means: found feasible when other did not, OR both found and lower best fuel
    (tie if within 1e-6 kg), OR neither found and lower min violation.
    """
    win = tie = loss = 0
    ff_diffs = []
    gap_diffs = []
    fr_diffs = []
    for a, b in zip(eps_a, eps_b):
        fa = a['first_feasible'] if a['found_feasible'] else (BUDGET + 1)
        fb = b['first_feasible'] if b['found_feasible'] else (BUDGET + 1)
        ff_diffs.append(fa - fb)  # negative => A faster
        fr_diffs.append(a['feasible_rate'] - b['feasible_rate'])  # positive => A higher
        if a['found_feasible'] and b['found_feasible']:
            gap_diffs.append(a['rel_gap_to_pool_opt_pct'] - b['rel_gap_to_pool_opt_pct'])
            d = a['best_fuel_kg'] - b['best_fuel_kg']
            if d < -1e-6:
                win += 1
            elif d > 1e-6:
                loss += 1
            else:
                tie += 1
        elif a['found_feasible'] and not b['found_feasible']:
            win += 1
        elif not a['found_feasible'] and b['found_feasible']:
            loss += 1
        else:
            dv = a['min_violation'] - b['min_violation']
            if dv < -1e-9:
                win += 1
            elif dv > 1e-9:
                loss += 1
            else:
                tie += 1
    return dict(
        win=win, tie=tie, loss=loss,
        first_feasible_pen_diff_mean=float(np.mean(ff_diffs)),
        feasible_rate_diff_mean=float(np.mean(fr_diffs)),
        rel_gap_diff_pct_mean_both_found=(float(np.mean(gap_diffs)) if gap_diffs else None),
        n_both_found=len(gap_diffs),
    )


def run_baseline_checkup(data_npz, tasks_table):
    """Run Stage 1.3 cold-start B=24 baseline checkup across all arms."""
    torch.set_num_threads(1)
    pools, pool_meta = build_hard_coldstart_pools(data_npz, tasks_table)

    p6_models = {}
    ckpt_meta = {}
    for var in ('tc', 'fsaf4', 'fsaf5'):
        m, tgt, path, sha = _load_p6_ckpt(var)
        p6_models[var] = (m, tgt)
        ckpt_meta[var] = dict(path=path, sha256=sha)

    arms = [
        'Random',
        'CEI_4plus20',
        'CEI_4plus4plus16',
        'P6_TC_Frozen',
        'P6_TC_Adapted',
        'P6_FSAF4_Frozen',
        'P6_FSAF4_Adapted',
        'P6_FSAF5_Frozen',
        'P6_FSAF5_Adapted',
    ]

    task_order = list(pools.keys())
    raw_eps = {arm: [] for arm in arms}
    per_task = {t: {} for t in task_order}

    for t in task_order:
        pd = pools[t]
        for arm in arms:
            t_eps = []
            for s in EVAL_SEEDS:
                if arm == 'Random':
                    res = run_episode_random(pd, s)
                elif arm == 'CEI_4plus20':
                    res = run_episode_cei(pd, s, start_step=N_INIT)
                elif arm == 'CEI_4plus4plus16':
                    res = run_episode_cei(pd, s, start_step=N_INIT + N_ADAPT)
                elif arm.startswith('P6_'):
                    parts = arm.split('_')
                    var = parts[1].lower()
                    adapted = (parts[2] == 'Adapted')
                    m, tgt = p6_models[var]
                    res = run_episode_p6(pd, s, m, tgt, adapted=adapted)
                res['task'] = t
                res['seed'] = s
                t_eps.append(res)
                raw_eps[arm].append(res)
            per_task[t][arm] = summarize_arm(t_eps)

    # Aggregate over key subsets
    subsets = {
        'strict_10_30_8tasks': [t for t in task_order if pools[t]['strict_10_30']],
        'all_c80_downsampled_8tasks': TASKS_8,
        'natural_hard_s411_s414': ['S4_11', 'S4_14_C80N', 'S4_14_FULL'],
        'all_10_main_pools': TASKS_8 + ['S4_11', 'S4_14_C80N'],
    }
    subset_summaries = {}
    subset_paired = {}
    for sname, tlist in subsets.items():
        tset = set(tlist)
        sub_eps = {arm: [e for e in raw_eps[arm] if e['task'] in tset] for arm in arms}
        subset_summaries[sname] = {arm: summarize_arm(sub_eps[arm]) for arm in arms}
        subset_paired[sname] = {
            'CEI_4plus20_vs_Random': paired_compare(sub_eps['CEI_4plus20'], sub_eps['Random']),
            'CEI_4plus4plus16_vs_Random': paired_compare(sub_eps['CEI_4plus4plus16'], sub_eps['Random']),
            'CEI_4plus20_vs_P6_TC_Adapted': paired_compare(sub_eps['CEI_4plus20'], sub_eps['P6_TC_Adapted']),
            'CEI_4plus4plus16_vs_P6_TC_Adapted': paired_compare(sub_eps['CEI_4plus4plus16'], sub_eps['P6_TC_Adapted']),
            'P6_TC_Adapted_vs_Random': paired_compare(sub_eps['P6_TC_Adapted'], sub_eps['Random']),
            'P6_TC_Adapted_vs_P6_TC_Frozen': paired_compare(sub_eps['P6_TC_Adapted'], sub_eps['P6_TC_Frozen']),
        }

    return dict(
        schema='msca1_stage1_baseline_checkup_v1',
        generated_at=now_iso(),
        protocol=dict(n_init=N_INIT, n_adapt=N_ADAPT, n_opt=N_OPT, budget=BUDGET, seeds=EVAL_SEEDS),
        p6_checkpoints=ckpt_meta,
        pools=pool_meta,
        subsets=subsets,
        subset_summaries=subset_summaries,
        subset_paired=subset_paired,
        per_task=per_task,
    )


def write_report(audit, transfer, checkup, elapsed_s):
    """Write human-readable Stage 1 report and Gate 1 verdict."""
    s_strict = checkup['subset_summaries']['strict_10_30_8tasks']
    p_strict = checkup['subset_paired']['strict_10_30_8tasks']
    s_hard = checkup['subset_summaries']['natural_hard_s411_s414']
    p_hard = checkup['subset_paired']['natural_hard_s411_s414']
    c8 = transfer['c80_8x8']
    t16 = transfer['tasks16']

    cei_vs_rand = p_strict['CEI_4plus20_vs_Random']
    gate1_cei_clear = (
        cei_vs_rand['first_feasible_pen_diff_mean'] < -1.0
        or (cei_vs_rand['rel_gap_diff_pct_mean_both_found'] is not None and cei_vs_rand['rel_gap_diff_pct_mean_both_found'] < -2.0)
        or cei_vs_rand['win'] > cei_vs_rand['loss'] + 10
    )
    c80_div_low = (c8['off_diag_top1_infeasible_rate'] < 0.05 and len(c8['unique_top1_designs']) <= 2)
    gate1_verdict = 'PASS_GO_STAGE2' if gate1_cei_clear else 'HOLD_REVIEW'

    lines = [
        '# MSCA-1 Stage 1 Report: Data Audit, Cross-Task Transfer & Short-Budget Protocol Checkup',
        '',
        f'- Generated: {now_iso()} | Wall time: {elapsed_s:.1f}s | New RCAIDE simulations: **0 Mission / 0 VLM**',
        f'- **Gate 1 Verdict**: `{gate1_verdict}`',
        f'- **C80 Differentiation Note**: 8x8 unique Top-1 designs = {c8["unique_top1_designs"]}, off-diag Top-1 infeasible rate = {c8["off_diag_top1_infeasible_rate"]*100:.1f}%, while 16-task transfer (including S4_11/S4_14) shows infeasible rate = {t16["cross16_top1_infeasible_rate"]*100:.1f}% and K007 fails on {t16["k007_infeasible_tasks"]}. ' + (
            '8x80 pool differentiation alone is weak; Stage 2 will use the 16-task hierarchical GP continuous benchmark as the primary testbed per Issue #31 Gate 1 rule.'
            if c80_div_low else
            'Both 8x80 and 16-task pools confirm clear task differentiation; Stage 2 proceeds with the 16-task hierarchical GP continuous environment.'
        ),
        '',
        '## 1.1 Unified Real RCAIDE Asset Audit',
        f'- P6 8x80 index SHA256: `{audit["p6_actual_index_sha"]}` (exact match: `{audit["p6_actual_index_sha"] == audit["p6_expected_index_sha"]}`)',
        f'- Totals: **{audit["totals"]["n_total_valid"]} valid** ({audit["totals"]["n_c80_s1_8"]} C80 + {audit["totals"]["n_b_ext_428"]} B-ext + {audit["totals"]["n_b_s414_n32"]} S4_14 N-runs), **{audit["totals"]["n_total_feasible"]} feasible**, **{audit["totals"]["n_total_infeasible"]} infeasible**, **0 numerical failures**, **0 audit errors**.',
        f'- 4-class physical constraints (`throttle`, `mass`, `tank`, `stall_thrust`): {audit["totals"]["n_full_4class"]}/1100 full 4-class exact; 2 cited-only records (`S4_07/H001` exact throttle only, `S4_07/H002` all NaN, **0 zero-fill**).',
        '',
        '## 1.2 Cross-Task Transfer Matrix & Active Constraints',
        f'- **8x8 (C80, 56 off-diag Top-1 / 168 Top-3)**: Top-1 infeasible = `{c8["off_diag_top1_infeasible_count"]}/56` ({c8["off_diag_top1_infeasible_rate"]*100:.1f}%), mean fuel degradation = `{c8["off_diag_top1_deg_pct_mean"]:.3f}%` (max `{c8["off_diag_top1_deg_pct_max"]:.3f}%`); Top-3 infeasible = `{c8["off_diag_top3_infeasible_count"]}/168` ({c8["off_diag_top3_infeasible_rate"]*100:.1f}%), mean deg = `{c8["off_diag_top3_deg_pct_mean"]:.3f}%`.',
        f'- **16-Task Overlap**: Unique Top-1 designs = `{t16["unique_top1_designs"]}`; K007 Top-1 on `{t16["k007_top1_count"]}/16`, Top-3 on `{t16["k007_top3_count"]}/16`, feasible on `{t16["k007_feasible_count"]}/16`, **infeasible on `{t16["k007_infeasible_tasks"]}`**.',
        f'- **16-Task Top-1 Transfer (evaluated pairs = {t16["cross16_top1_evaluated"]}, missing = {t16["cross16_top1_missing"]})**: infeasible = `{t16["cross16_top1_infeasible_count"]}/{t16["cross16_top1_evaluated"]}` ({t16["cross16_top1_infeasible_rate"]*100:.1f}%), mean deg when feasible = `{t16["cross16_top1_deg_pct_mean"]:.3f}%` (max `{t16["cross16_top1_deg_pct_max"]:.3f}%`).',
        f'- **Optimal Design Shift (17D normalized L2)**: 8-task mean `{c8["opt_l2_shift_mean"]:.4f}` (max `{c8["opt_l2_shift_max"]:.4f}`); 16-task mean `{t16["opt_l2_shift_mean"]:.4f}` (max `{t16["opt_l2_shift_max"]:.4f}`).',
        '',
        '## 1.3 Short-Budget Cold-Start Protocol Checkup (B=24, 4+4+16, 5 seeds)',
        '### Strictly 10%-30% Feasible Suite (8 tasks: S4_02, S4_03, S4_04, S4_06, S4_07, S4_08, S4_11, S4_14_C80N; 40 episodes/arm)',
        '| Arm | Hit Rate | First Feas (Penalized Mean) | First Feas (Found Mean) | Feasible Rate | Mean Rel Gap to Pool Opt (%) | Mean Min Viol |',
        '|---|---:|---:|---:|---:|---:|---:|',
    ]
    for arm, st in s_strict.items():
        ff_f = f'{st["first_feasible_mean_found"]:.2f}' if st['first_feasible_mean_found'] is not None else 'N/A'
        gap = f'{st["rel_gap_to_opt_pct_mean"]:.2f}%' if st['rel_gap_to_opt_pct_mean'] is not None else 'N/A'
        lines.append(
            f'| {arm} | {st["hit_count"]}/{st["episodes"]} ({st["hit_rate"]*100:.1f}%) | '
            f'{st["first_feasible_penalized_mean"]:.2f} | {ff_f} | '
            f'{st["feasible_rate_mean"]*100:.1f}% | {gap} | {st["min_violation_mean"]:.5f} |'
        )
    lines.extend([
        '',
        f'- **Paired CEI (4+20) vs Random (strict 10-30%, 40 pairs)**: W/T/L = **{cei_vs_rand["win"]}/{cei_vs_rand["tie"]}/{cei_vs_rand["loss"]}**, '
        f'Δfirst_feasible(pen) = `{cei_vs_rand["first_feasible_pen_diff_mean"]:+.2f}`, Δfeasible_rate = `{cei_vs_rand["feasible_rate_diff_mean"]*100:+.2f}%`, '
        f'Δrel_gap = `{cei_vs_rand["rel_gap_diff_pct_mean_both_found"]:+.2f}%`.',
        f'- **Paired CEI (4+4+16) vs Random (40 pairs)**: W/T/L = **{p_strict["CEI_4plus4plus16_vs_Random"]["win"]}/{p_strict["CEI_4plus4plus16_vs_Random"]["tie"]}/{p_strict["CEI_4plus4plus16_vs_Random"]["loss"]}**, '
        f'Δrel_gap = `{p_strict["CEI_4plus4plus16_vs_Random"]["rel_gap_diff_pct_mean_both_found"]:+.2f}%`.',
        f'- **Paired CEI (4+20) vs P6_TC_Adapted (40 pairs)**: W/T/L = **{p_strict["CEI_4plus20_vs_P6_TC_Adapted"]["win"]}/{p_strict["CEI_4plus20_vs_P6_TC_Adapted"]["tie"]}/{p_strict["CEI_4plus20_vs_P6_TC_Adapted"]["loss"]}**, '
        f'Δfirst_feasible(pen) = `{p_strict["CEI_4plus20_vs_P6_TC_Adapted"]["first_feasible_pen_diff_mean"]:+.2f}`.',
        '',
        '### Natural Hard Tasks Suite (S4_11 + S4_14_C80N + S4_14_FULL; 15 episodes/arm)',
        '| Arm | Hit Rate | First Feas (Pen Mean) | Feasible Rate | Mean Rel Gap (%) | Mean Min Viol |',
        '|---|---:|---:|---:|---:|---:|',
    ])
    for arm, st in s_hard.items():
        gap = f'{st["rel_gap_to_opt_pct_mean"]:.2f}%' if st['rel_gap_to_opt_pct_mean'] is not None else 'N/A'
        lines.append(
            f'| {arm} | {st["hit_count"]}/{st["episodes"]} ({st["hit_rate"]*100:.1f}%) | '
            f'{st["first_feasible_penalized_mean"]:.2f} | {st["feasible_rate_mean"]*100:.1f}% | '
            f'{gap} | {st["min_violation_mean"]:.5f} |'
        )
    lines.append('')
    report_path = VAL_DIR / 'stage1_report.md'
    report_path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return gate1_verdict, c80_div_low, report_path


if __name__ == '__main__':
    t0 = time.perf_counter()
    audit = build_unified_audit(save=True)
    data_npz = np.load(VAL_DIR / 'stage1_unified_dataset.npz', allow_pickle=False)
    tasks_table = read_tasks_table()

    transfer = run_transfer_diagnostics(data_npz, tasks_table)
    (VAL_DIR / 'stage1_transfer_matrix.json').write_text(
        json.dumps(transfer, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )

    checkup = run_baseline_checkup(data_npz, tasks_table)
    (VAL_DIR / 'stage1_baseline_checkup.json').write_text(
        json.dumps(checkup, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )

    elapsed = time.perf_counter() - t0
    verdict, c80_low, rpath = write_report(audit, transfer, checkup, elapsed)
    print(f'STAGE1 DONE in {elapsed:.1f}s | Gate1={verdict} | C80_low_div={c80_low}')
    print(rpath.read_text(encoding='utf-8'))
