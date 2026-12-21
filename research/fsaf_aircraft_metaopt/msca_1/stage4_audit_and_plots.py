# -*- coding: utf-8 -*-
"""MSCA-1 Stage 4: Unified Statistical Audit, Multi-Dimensional Cost Ledger,
Physics-Mechanism Weight Evolution Visualizations, and Final Archive Summary.
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'
os.environ['MPLBACKEND'] = 'Agg'

import json
import math
import sys
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from msca_data import CONSTRAINT_NAMES, VAL_DIR, now_iso, read_tasks_table, sha_file
from stage3_online_runner import (
    ALL_STAGE3_TASKS,
    ARMS_6,
    BUDGET,
    EP_DIR,
    FROZEN_CKPT,
    I4_TASKS,
    LEDGER_PATH,
    N_INIT,
    O4_TASKS,
    STAGE3_SEEDS,
)

FIG_DIR = HERE / 'figures'
NODES_B = (12, 20, 32, 48)
WEIGHT_NAMES = ['w_EI', 'w_exp', 'w_EVR', 'gamma_throttle', 'gamma_mass', 'gamma_tank', 'gamma_stall']


def _load_episodes(tasks, seeds):
    eps = {}
    for t in tasks:
        eps[t] = {}
        for arm in ARMS_6:
            lst = []
            for s in seeds:
                p = EP_DIR / f'{t}_s{s}_{arm}.json'
                if p.exists():
                    d = json.loads(p.read_text(encoding='utf-8'))
                    if d.get('completed'):
                        lst.append(d)
            eps[t][arm] = lst
    return eps


def _ep_metrics_at(ep, B):
    st = ep['steps'][:B]
    feas = [x['feasible'] for x in st]
    fuels = [x['fuel_kg'] for x in st]
    viols = [x['violation'] for x in st if x['violation'] is not None]
    good = [i for i, f in enumerate(feas) if f]
    hit = len(good) > 0
    best_fuel = min(fuels[i] for i in good) if hit else None
    ff_pen = (good[0] + 1) if hit else (B + 1)
    f6 = [fuels[i] for i in range(min(6, len(st))) if feas[i] and fuels[i] is not None]
    best6 = min(f6) if f6 else None
    gain6 = ((best6 - best_fuel) / best6 * 100.0) if (hit and best6 is not None) else None
    return dict(
        hit=hit,
        first_feas=(good[0] + 1) if hit else None,
        first_feas_pen=ff_pen,
        best_fuel=best_fuel,
        best6=best6,
        gain_vs_6_pct=gain6,
        feas_rate=float(np.mean(feas)) if feas else 0.0,
        min_viol=min(viols) if viols else math.nan,
    )


def _bootstrap_ci(vals, n_boot=2000, seed=20261220):
    arr = np.asarray([v for v in vals if v is not None and math.isfinite(v)], dtype=np.float64)
    if len(arr) < 2:
        return None
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = np.mean(arr[idx], axis=1)
    return [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]


def compute_group_stats(eps_dict, task_list, seeds):
    """Compute per-arm summary & paired comparisons vs Constrained_EI / MSCA_Frozen for a task group."""
    # Reference best fuel per task across all arms (for normalized cross-task comparison)
    ref_opt = {}
    for t in task_list:
        vals = []
        for arm in ARMS_6:
            for ep in eps_dict[t][arm]:
                m = _ep_metrics_at(ep, BUDGET)
                if m['best_fuel'] is not None:
                    vals.append(m['best_fuel'])
        ref_opt[t] = min(vals) if vals else None

    arm_summary = {}
    for arm in ARMS_6:
        all_eps = [ep for t in task_list for ep in eps_dict[t][arm]]
        if not all_eps:
            continue
        m48 = [_ep_metrics_at(ep, BUDGET) for ep in all_eps]
        zero_feas = sum(1 for m in m48 if not m['hit'])
        ff_found = [m['first_feas'] for m in m48 if m['hit']]
        ff_pen = [m['first_feas_pen'] for m in m48]
        fr = [m['feas_rate'] for m in m48]
        mv = [m['min_viol'] for m in m48 if math.isfinite(m['min_viol'])]

        nodes_out = {}
        for B in NODES_B:
            mb = [_ep_metrics_at(ep, B) for ep in all_eps]
            hits = [m for m in mb if m['hit']]
            gaps = []
            for ep, m in zip(all_eps, mb):
                ro = ref_opt[ep['task_id']]
                if m['hit'] and ro is not None:
                    gaps.append((m['best_fuel'] - ro) / ro * 100.0)
            gains = [m['gain_vs_6_pct'] for m in mb if m['gain_vs_6_pct'] is not None]
            fuels = [m['best_fuel'] for m in hits]
            nodes_out[f'B{B}'] = dict(
                hits=len(hits),
                n_eps=len(all_eps),
                hit_rate=len(hits) / len(all_eps),
                mean_best_fuel=(float(np.mean(fuels)) if fuels else None),
                mean_rel_gap_pct=(float(np.mean(gaps)) if gaps else None),
                mean_gain_vs_6_pct=(float(np.mean(gains)) if gains else None),
                gain_vs_6_ci95=_bootstrap_ci(gains),
            )
        arm_summary[arm] = dict(
            n_eps=len(all_eps),
            hit_count=len(ff_found),
            hit_rate=len(ff_found) / len(all_eps),
            zero_feas_rate=zero_feas / len(all_eps),
            first_feas_mean_found=(float(np.mean(ff_found)) if ff_found else None),
            first_feas_median_found=(float(np.median(ff_found)) if ff_found else None),
            first_feas_pen_mean=float(np.mean(ff_pen)),
            feas_rate_mean=float(np.mean(fr)),
            min_viol_mean=(float(np.mean(mv)) if mv else None),
            nodes=nodes_out,
        )

    # Strict paired comparisons at each budget node
    def pair_arms(arm_a, arm_b, B):
        win = tie = loss = 0
        rel_diffs = []
        ff_diffs = []
        for t in task_list:
            ma = {ep['seed']: _ep_metrics_at(ep, B) for ep in eps_dict[t][arm_a]}
            mb = {ep['seed']: _ep_metrics_at(ep, B) for ep in eps_dict[t][arm_b]}
            for s in seeds:
                if s not in ma or s not in mb:
                    continue
                a, b = ma[s], mb[s]
                ff_diffs.append(a['first_feas_pen'] - b['first_feas_pen'])
                if a['hit'] and b['hit']:
                    rd = (a['best_fuel'] - b['best_fuel']) / b['best_fuel'] * 100.0
                    rel_diffs.append(rd)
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
                    if math.isfinite(a['min_viol']) and math.isfinite(b['min_viol']):
                        dv = a['min_viol'] - b['min_viol']
                        if dv < -1e-6:
                            win += 1
                        elif dv > 1e-6:
                            loss += 1
                        else:
                            tie += 1
                    else:
                        tie += 1
        return dict(
            win=win, tie=tie, loss=loss,
            ff_pen_diff_mean=(float(np.mean(ff_diffs)) if ff_diffs else None),
            ff_pen_diff_ci95=_bootstrap_ci(ff_diffs),
            rel_fuel_diff_pct_mean=(float(np.mean(rel_diffs)) if rel_diffs else None),
            rel_fuel_diff_pct_ci95=_bootstrap_ci(rel_diffs),
            n_both_hit=len(rel_diffs),
        )

    paired = {}
    for B in NODES_B:
        bk = f'B{B}'
        paired[bk] = {}
        for cmp_pair in [
            ('MSCA_Adapted', 'Constrained_EI'),
            ('MSCA_Frozen', 'Constrained_EI'),
            ('MSCA_Adapted', 'MSCA_Frozen'),
            ('MSCA_Adapted', 'TuRBO'),
            ('MSCA_Adapted', 'PSO'),
            ('MSCA_Adapted', 'Random_Sobol'),
            ('Constrained_EI', 'Random_Sobol'),
        ]:
            a, b = cmp_pair
            paired[bk][f'{a}_vs_{b}'] = pair_arms(a, b, B)

    return dict(ref_opt=ref_opt, arms=arm_summary, paired=paired)


def plot_convergence(eps_dict, out_path: Path):
    """Figure 1: Mean relative gap to best observed fuel & feasibility hit rate across I4 & O4."""
    fig, axes = plt.subplots(2, 2, figsize=(12.5, 8.0), dpi=180)
    colors = {
        'Random_Sobol': '#8c8c8c',
        'PSO': '#d62728',
        'TuRBO': '#9467bd',
        'Constrained_EI': '#1f77b4',
        'MSCA_Frozen': '#ff7f0e',
        'MSCA_Adapted': '#2ca02c',
    }
    xs = np.arange(1, BUDGET + 1)

    for col, (gname, tlist) in enumerate([('In-Domain Test Tasks (I4_01..I4_04)', I4_TASKS), ('OOD Test Tasks (O4_01, O4_05)', O4_TASKS)]):
        # Compute per-task best reference
        ref = {}
        for t in tlist:
            vals = [x['fuel_kg'] for arm in ARMS_6 for ep in eps_dict[t][arm] for x in ep['steps'][:BUDGET] if x['feasible'] and x['fuel_kg'] is not None]
            ref[t] = min(vals) if vals else 1.0

        ax_gap = axes[0, col]
        ax_hit = axes[1, col]
        for arm in ARMS_6:
            all_eps = [ep for t in tlist for ep in eps_dict[t][arm]]
            if not all_eps:
                continue
            gap_mat = np.full((len(all_eps), BUDGET), np.nan)
            hit_mat = np.zeros((len(all_eps), BUDGET))
            for r_i, ep in enumerate(all_eps):
                best = math.inf
                ro = ref[ep['task_id']]
                for s_i, st in enumerate(ep['steps'][:BUDGET]):
                    if st['feasible'] and st['fuel_kg'] is not None and st['fuel_kg'] < best:
                        best = st['fuel_kg']
                    if math.isfinite(best):
                        hit_mat[r_i, s_i] = 1.0
                        gap_mat[r_i, s_i] = (best - ro) / ro * 100.0
            hit_curve = np.mean(hit_mat, axis=0) * 100.0
            with np.errstate(all='ignore'):
                gap_curve = np.nanmean(gap_mat, axis=0)
            lw = 2.4 if arm.startswith('MSCA') or arm == 'Constrained_EI' else 1.5
            ls = '--' if arm == 'MSCA_Frozen' else '-'
            ax_gap.plot(xs, gap_curve, label=arm, color=colors[arm], linewidth=lw, linestyle=ls)
            ax_hit.plot(xs, hit_curve, label=arm, color=colors[arm], linewidth=lw, linestyle=ls)

        ax_gap.axvline(6, color='black', linestyle=':', linewidth=1.0, alpha=0.6)
        ax_gap.set_title(f'{gname}\nMean Relative Fuel Gap to Best Observed (%)', fontsize=10.5)
        ax_gap.set_ylabel('Rel. Gap (%) [lower is better]')
        ax_gap.grid(True, alpha=0.25)
        ax_gap.legend(fontsize=8, loc='upper right')

        ax_hit.axvline(6, color='black', linestyle=':', linewidth=1.0, alpha=0.6)
        ax_hit.set_xlabel('Real RCAIDE Evaluations (B)')
        ax_hit.set_ylabel('Feasible Hit Rate (%)')
        ax_hit.set_ylim(-5, 105)
        ax_hit.grid(True, alpha=0.25)

    plt.tight_layout()
    fig.savefig(out_path, dpi=180)
    fig.savefig(out_path.with_suffix('.pdf'))
    plt.close(fig)


def plot_weight_evolution(eps_dict, tasks_table, out_path: Path):
    """Figure 2: Physics-mechanism weight evolution (Frozen vs Adapted) & active constraint frequency
    across contrasting blind test regimes (O4_05 high-altitude OOD, I4_04 hard throttle-dominated ID,
    and I4_02 moderate ID); exports weight traces for ALL available Stage 3 tasks."""
    candidates = [t for t in ALL_STAGE3_TASKS if eps_dict[t]['MSCA_Adapted']]
    if not candidates:
        return {}

    exported = {}
    for tid in candidates:
        tau = tasks_table[tid]['tau']
        eps = eps_dict[tid]['MSCA_Adapted']
        by_step = {}
        for ep in eps:
            for tr in ep.get('weight_trace', []):
                st = int(tr['step']) + 1
                by_step.setdefault(st, []).append(tr)
        steps_sorted = sorted(by_step.keys())
        wf_mean = np.array([np.mean([x['w_frozen'] for x in by_step[s]], axis=0) for s in steps_sorted])
        wa_mean = np.array([np.mean([x['w_active'] for x in by_step[s]], axis=0) for s in steps_sorted])
        av_mean = np.array([np.mean([x['a_viol'] for x in by_step[s]], axis=0) for s in steps_sorted])
        acc_rate = [float(np.mean([x['adapted'] for x in by_step[s]])) for s in steps_sorted]
        flip_rate = [float(np.mean([x['flipped'] for x in by_step[s]])) for s in steps_sorted]
        exported[tid] = dict(
            tau=tau, steps=steps_sorted,
            w_frozen_mean=wf_mean.tolist(), w_active_mean=wa_mean.tolist(),
            a_viol_mean=av_mean.tolist(), adapt_accept_rate=acc_rate, flip_rate=flip_rate,
        )

    preferred = [t for t in ('I4_04', 'I4_02', 'O4_05') if t in candidates]
    if len(preferred) < min(3, len(candidates)):
        for t in candidates:
            if t not in preferred:
                preferred.append(t)
            if len(preferred) >= min(3, len(candidates)):
                break
    chosen = preferred

    fig, axes = plt.subplots(2, len(chosen), figsize=(5.8 * len(chosen), 7.6), dpi=180, squeeze=False)
    w_colors = {
        'w_EI': '#1f77b4', 'w_exp': '#17becf', 'w_EVR': '#bcbd22',
        'gamma_throttle': '#d62728', 'gamma_mass': '#9467bd',
        'gamma_tank': '#ff7f0e', 'gamma_stall': '#2ca02c',
    }
    c_colors = ['#d62728', '#9467bd', '#ff7f0e', '#2ca02c']

    for col, tid in enumerate(chosen):
        ex_t = exported[tid]
        tau = ex_t['tau']
        steps_sorted = ex_t['steps']
        wf_mean = np.array(ex_t['w_frozen_mean'])
        wa_mean = np.array(ex_t['w_active_mean'])
        av_mean = np.array(ex_t['a_viol_mean'])
        acc_rate = ex_t['adapt_accept_rate']

        ax_w = axes[0, col]
        for wi, wname in enumerate(WEIGHT_NAMES):
            ax_w.plot(steps_sorted, wa_mean[:, wi], label=f'{wname}', color=w_colors[wname], linewidth=2.0)
            ax_w.plot(steps_sorted, wf_mean[:, wi], color=w_colors[wname], linewidth=1.1, linestyle='--', alpha=0.55)
        ax_w.set_title(
            f'{tid} (Ma={tau["cruise_mach"]:.2f}, R={tau["cruise_range_km"]:.0f}km, '
            f'Pay={tau["payload_kg"]/1000:.1f}t, H={tau["cruise_alt_m"]/1000:.1f}km)\n'
            f'MSCA Weights (solid=Adapted, dashed=Frozen)',
            fontsize=9.0,
        )
        ax_w.set_ylabel('Bounded Weight [0.05, 5.0]')
        ax_w.grid(True, alpha=0.25)
        ax_w.legend(fontsize=7.2, ncol=2, loc='best')

        ax_c = axes[1, col]
        for ci, cname in enumerate(CONSTRAINT_NAMES):
            ax_c.plot(steps_sorted, av_mean[:, ci] * 100.0, label=f'viol: {cname}', color=c_colors[ci], linewidth=2.0)
        ax_c.plot(steps_sorted, np.array(acc_rate) * 100.0, label='LOO adapt accepted %', color='black', linestyle=':', linewidth=1.6)
        ax_c.set_xlabel('Evaluation Step (t)')
        ax_c.set_ylabel('Observed Violation / Accept Rate (%)')
        ax_c.set_ylim(-5, 105)
        ax_c.grid(True, alpha=0.25)
        ax_c.legend(fontsize=7.5, loc='best')

    plt.tight_layout()
    fig.savefig(out_path, dpi=180)
    fig.savefig(out_path.with_suffix('.pdf'))
    plt.close(fig)
    return exported


def plot_stage2_ablations(s2_doc: dict, out_path: Path):
    """Figure 3: Stage 2 four-group ablation comparison bar chart at B=32 & B=48."""
    s32 = s2_doc['summaries']['all16']['B32']
    s48 = s2_doc['summaries']['all16']['B48']
    groups = [
        ('Ablation 1: Architecture', ['Random', 'PSO', 'TuRBO', 'Repaired_TC_FSAF', 'Constrained_EI', s2_doc['winning_arm']]),
        ('Ablation 2: MAML Value', ['Pretrain_FT_K0', 'Pretrain_FT_K3', 'MSCA_Frozen', 'MSCA_ANIL_K3', 'MSCA_Full_K3']),
        ('Ablation 3: Task & Cons.', ['MSCA_ConstTask', 'MSCA_ShufTask', 'MSCA_ScalarFeas', 'MSCA_Full_K3']),
        ('Ablation 4: Outer Obj.', ['Constrained_EI', 'MSCA_Obj_RankOnly', 'MSCA_Obj_RankPlusTerm']),
    ]
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.2), dpi=180)
    for ax, (title, arms) in zip(axes.flat, groups):
        # Deduplicate while preserving order
        uniq_arms = list(dict.fromkeys(a for a in arms if a in s48))
        x = np.arange(len(uniq_arms))
        g32 = [s32[a]['rel_gap_pct_mean'] or 0.0 for a in uniq_arms]
        g48 = [s48[a]['rel_gap_pct_mean'] or 0.0 for a in uniq_arms]
        ax.bar(x - 0.18, g32, width=0.35, label='B=32', color='#5dade2')
        ax.bar(x + 0.18, g48, width=0.35, label='B=48', color='#1f618d')
        ax.set_xticks(x)
        ax.set_xticklabels(uniq_arms, rotation=22, ha='right', fontsize=8)
        ax.set_ylabel('Mean Rel. Fuel Gap (%) [lower better]')
        ax.set_title(title, fontsize=10)
        ax.grid(True, axis='y', alpha=0.25)
        ax.legend(fontsize=8)
    plt.tight_layout()
    fig.savefig(out_path, dpi=180)
    fig.savefig(out_path.with_suffix('.pdf'))
    plt.close(fig)


def main():
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    tasks_table = read_tasks_table()
    s1_aud = json.loads((VAL_DIR / 'stage1_data_audit.json').read_text(encoding='utf-8'))
    s2_doc = json.loads((VAL_DIR / 'stage2_ablations.json').read_text(encoding='utf-8'))
    s2_env = json.loads((VAL_DIR / 'stage2_hier_gp_env.json').read_text(encoding='utf-8'))

    eps_dict = _load_episodes(ALL_STAGE3_TASKS, STAGE3_SEEDS)
    i4_stats = compute_group_stats(eps_dict, I4_TASKS, STAGE3_SEEDS)
    o4_stats = compute_group_stats(eps_dict, O4_TASKS, STAGE3_SEEDS)
    all6_stats = compute_group_stats(eps_dict, ALL_STAGE3_TASKS, STAGE3_SEEDS)
    per_task_stats = {t: compute_group_stats(eps_dict, [t], STAGE3_SEEDS) for t in ALL_STAGE3_TASKS}

    # Exact online ledger cost accounting (overall + per-arm / per-task attribution)
    online_cost = dict(
        total_requests=0, new_real_evals=0, cache_hits=0, numerical_failures=0,
        missions=0, vlm=0, total_eval_wall_s=0.0,
    )
    per_arm_cost = {}
    per_task_cost = {}
    if LEDGER_PATH.exists():
        for line in LEDGER_PATH.read_text(encoding='utf-8').splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            caller = str(r.get('caller', ''))
            tid = str(r.get('task_id', ''))
            arm_key = 'shared_init'
            for a in ARMS_6:
                if f'_{a}_' in caller:
                    arm_key = a
                    break
            for bucket, key in ((per_arm_cost, arm_key), (per_task_cost, tid)):
                b = bucket.setdefault(key, dict(requests=0, new_evals=0, cache_hits=0, numerical_failures=0, missions=0, vlm=0, wall_s=0.0))
                b['requests'] += 1
                if r.get('cache_hit'):
                    b['cache_hits'] += 1
                else:
                    b['new_evals'] += 1
                    b['missions'] += int(r.get('n_mission_calls', 0))
                    b['vlm'] += int(r.get('vlm_calls', 0))
                    b['wall_s'] += float(r.get('wall_s', 0.0))
                    if r.get('numerical_failure'):
                        b['numerical_failures'] += 1

            online_cost['total_requests'] += 1
            if r.get('cache_hit'):
                online_cost['cache_hits'] += 1
            else:
                online_cost['new_real_evals'] += 1
                online_cost['missions'] += int(r.get('n_mission_calls', 0))
                online_cost['vlm'] += int(r.get('vlm_calls', 0))
                online_cost['total_eval_wall_s'] += float(r.get('wall_s', 0.0))
                if r.get('numerical_failure'):
                    online_cost['numerical_failures'] += 1
    online_cost['total_eval_wall_s'] = round(online_cost['total_eval_wall_s'], 2)
    for bucket in (per_arm_cost, per_task_cost):
        for v in bucket.values():
            v['wall_s'] = round(v['wall_s'], 2)

    offline_cost = dict(
        historical_real_records=s1_aud['totals']['n_total_valid'],
        historical_feasible=s1_aud['totals']['n_total_feasible'],
        hier_gp_fit_s=s2_env['fit_seconds'],
        maml_train_wall_s=round(sum(v['elapsed_s'] for v in s2_doc['train_receipts'].values()), 2),
        stage2_total_wall_s=s2_doc['total_wall_s'],
    )

    # Generate figures
    fig1 = FIG_DIR / 'fig1_convergence_i4_o4.png'
    fig2 = FIG_DIR / 'fig2_weight_evolution_physics.png'
    fig3 = FIG_DIR / 'fig3_stage2_ablations.png'
    plot_convergence(eps_dict, fig1)
    weight_export = plot_weight_evolution(eps_dict, tasks_table, fig2)
    plot_stage2_ablations(s2_doc, fig3)

    (VAL_DIR / 'stage4_weight_evolution.json').write_text(
        json.dumps(weight_export, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )

    final_doc = dict(
        schema='msca1_stage4_final_audit_v1',
        generated_at=now_iso(),
        frozen_ckpt_path=str(FROZEN_CKPT),
        frozen_ckpt_sha256=sha_file(FROZEN_CKPT) if FROZEN_CKPT.exists() else None,
        i4_stats=i4_stats,
        o4_stats=o4_stats,
        all6_stats=all6_stats,
        per_task_stats=per_task_stats,
        online_cost=online_cost,
        per_arm_online_cost=per_arm_cost,
        per_task_online_cost=per_task_cost,
        offline_cost=offline_cost,
        figures={
            'fig1_convergence_i4_o4.png': sha_file(fig1),
            'fig2_weight_evolution_physics.png': sha_file(fig2),
            'fig3_stage2_ablations.png': sha_file(fig3),
        },
    )
    out_json = VAL_DIR / 'stage4_final_audit.json'
    out_json.write_text(json.dumps(final_doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('STAGE 4 AUDIT & PLOTS COMPLETE:', out_json)


if __name__ == '__main__':
    main()
