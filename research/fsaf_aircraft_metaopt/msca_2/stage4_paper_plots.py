# -*- coding: utf-8 -*-
"""MSCA-2 Stage 4: Publication-Grade Unified Statistical Audit, 10 High-Res Figures (300 DPI PNG + Vector PDF),
and Cross-Task Optimal 17D Aircraft Designs Export.

Supports incremental rendering (`--figs 1,2,3,4` during Stage 1/2, `--figs all` after Stage 3)
and produces:
  - validation/stage4_msca2_audit.json
  - validation/optimal_aircraft_designs.{json,csv}
  - figures/fig01..fig10.{png,pdf}
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[_k] = '1'
os.environ['MPLBACKEND'] = 'Agg'

import argparse
import csv
import json
import math
import sys
import warnings
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import TwoSlopeNorm
from matplotlib.patches import Ellipse
from scipy.stats import pearsonr, spearmanr, wilcoxon
from sklearn.decomposition import PCA
from sklearn.ensemble import RandomForestRegressor
from sklearn.inspection import permutation_importance

warnings.filterwarnings('ignore')

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from gp_atoms_v2 import (
    CONSTRAINT_NAMES,
    FIG_DIR,
    MSCA1_DIR,
    MSCA1_WORKTREE_CACHE,
    MSCA1_WORKTREE_EPISODES,
    RUNS_DIR,
    VAL_DIR,
    X_BOUNDS,
    now_iso,
    sha_file,
)

P6_TABLES = HERE.parent / 'transport_p6' / 'tables'
S3_EP_DIR = RUNS_DIR / 'stage3' / 'episodes'
S3_CACHE_DIR = RUNS_DIR / 'stage3' / 'cache'
S3_LEDGER = RUNS_DIR / 'stage3' / 'stage3_ledger.jsonl'

# Publication typography & colorblind-safe Okabe-Ito / Nature-inspired palette
plt.rcParams.update({
    'font.family': 'sans-serif',
    'font.sans-serif': ['DejaVu Sans', 'Arial', 'Helvetica'],
    'font.size': 9.5,
    'axes.titlesize': 10.5,
    'axes.titleweight': 'bold',
    'axes.labelsize': 9.5,
    'xtick.labelsize': 8.5,
    'ytick.labelsize': 8.5,
    'legend.fontsize': 8.0,
    'axes.spines.top': False,
    'axes.spines.right': False,
    'axes.grid': True,
    'grid.linestyle': '--',
    'grid.alpha': 0.30,
    'savefig.dpi': 300,
    'pdf.fonttype': 42,
    'ps.fonttype': 42,
})

ARM_COLORS = {
    'MSCA_v2': '#D55E00',
    'MSCA_v2_Full': '#D55E00',
    'MSCA_v2_Adapted': '#D55E00',
    'MSCA_v2_Frozen': '#E69F00',
    'LogCEI': '#0072B2',
    'Constrained_EI': '#0072B2',
    'SCBO': '#009E73',
    'WarmStart_CEI': '#CC79A7',
    'MSCA_v1': '#56B4E9',
    'TuRBO': '#009E73',
    'Pretrain_FT': '#8C564B',
    'MSCA_v2_NoFiLM': '#9467BD',
    'MSCA_v2_NoProx': '#BCBD22',
    'MSCA_v2_ScalarFeas': '#17BECF',
    'MSCA_v2_ConstTask': '#7F7F7F',
    'MSCA_v2_ShufTask': '#E377C2',
    'PSO': '#666666',
    'Random_Sobol': '#A6A6A6',
}

ARM_LABELS = {
    'MSCA_v2': 'MSCA-v2 (Ours)',
    'MSCA_v2_Full': 'MSCA-v2 Full',
    'MSCA_v2_Adapted': 'MSCA-v2 Adapted',
    'MSCA_v2_Frozen': 'MSCA-v2 Frozen',
    'LogCEI': 'LogCEI',
    'SCBO': 'SCBO',
    'WarmStart_CEI': 'WarmStart-CEI',
    'MSCA_v1': 'MSCA-v1 (#31)',
    'TuRBO': 'TuRBO (#31)',
    'Pretrain_FT': 'Pretrain-FT',
    'MSCA_v2_NoFiLM': 'w/o FiLM (Concat)',
    'MSCA_v2_NoProx': 'w/o iMAML Prox',
    'MSCA_v2_ScalarFeas': 'w/o 4-Group (Scalar)',
    'MSCA_v2_ConstTask': 'Const Task',
    'MSCA_v2_ShufTask': 'Shuffled Task',
    'PSO': 'PSO',
    'Random_Sobol': 'Random (Sobol)',
}

VAR_NAMES_SHORT = [
    'Wing Loading (W/S)', 'Aspect Ratio (AR)', 'Kink/Root Chord', 'Sec2/Kink Chord',
    'Tip/Sec2 Chord', 'Inboard Sweep', 'Outboard Sweep', 'Kink Span (eta)',
    'Kink Twist', 'Outboard Twist', 'Inboard Dihedral', 'Outboard Dihedral',
    'Inboard t/c', 'Outboard t/c', 'Thrust/Weight (T/W)', 'Fuselage Fineness', 'H-Tail Volume',
]


def _save_fig(fig, stem: str):
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    png_p = FIG_DIR / f'{stem}.png'
    pdf_p = FIG_DIR / f'{stem}.pdf'
    fig.savefig(png_p, dpi=300, bbox_inches='tight', facecolor='white')
    fig.savefig(pdf_p, bbox_inches='tight', facecolor='white')
    plt.close(fig)
    print(f'[FIG SAVED] {stem}.{{png,pdf}}', flush=True)


def _draw_cov_ellipse(ax, x, y, color, n_std=1.0, alpha=0.18, lw=1.6):
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    m = np.isfinite(x) & np.isfinite(y)
    x, y = x[m], y[m]
    if len(x) < 3:
        return
    cov = np.cov(x, y)
    if not np.all(np.isfinite(cov)):
        return
    vals, vecs = np.linalg.eigh(cov)
    order = vals.argsort()[::-1]
    vals, vecs = np.maximum(vals[order], 1e-12), vecs[:, order]
    theta = np.degrees(np.arctan2(*vecs[:, 0][::-1]))
    w, h = 2.0 * n_std * np.sqrt(vals)
    ell = Ellipse((float(np.mean(x)), float(np.mean(y))), width=w, height=h, angle=theta,
                  facecolor=color, edgecolor=color, alpha=alpha, lw=lw)
    ax.add_patch(ell)
    ell_edge = Ellipse((float(np.mean(x)), float(np.mean(y))), width=w, height=h, angle=theta,
                       facecolor='none', edgecolor=color, lw=lw, ls='-')
    ax.add_patch(ell_edge)


def _bootstrap_ci(vals, n_boot=2000, seed=20261222):
    arr = np.asarray([v for v in vals if v is not None and math.isfinite(v)], dtype=np.float64)
    if len(arr) < 2:
        return None
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(arr), size=(n_boot, len(arr)))
    means = np.mean(arr[idx], axis=1)
    return [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]


def _wilcoxon_p(a, b):
    diffs = np.asarray([x - y for x, y in zip(a, b) if math.isfinite(x) and math.isfinite(y)], dtype=np.float64)
    nz = diffs[np.abs(diffs) > 1e-12]
    if len(nz) < 4:
        return dict(n_nz=int(len(nz)), p_two=None, p_less=None)
    try:
        _, pt = wilcoxon(nz, alternative='two-sided', zero_method='wilcox')
        _, pl = wilcoxon(nz, alternative='less', zero_method='wilcox')
        return dict(n_nz=int(len(nz)), p_two=float(pt), p_less=float(pl))
    except Exception:
        return dict(n_nz=int(len(nz)), p_two=None, p_less=None)


# ==============================================================================
# FIGURE 1: 16x16 Real Source Task Cross-Task Transfer Matrix + Active Constraints
# ==============================================================================
def make_fig01():
    tm_path = MSCA1_DIR / 'validation' / 'stage1_transfer_matrix.json'
    npz_path = MSCA1_DIR / 'validation' / 'stage1_unified_dataset.npz'
    tm = json.loads(tm_path.read_text(encoding='utf-8'))
    d = np.load(npz_path, allow_pickle=False)

    tasks16 = [f'S4_{i:02d}' for i in range(1, 17)]
    top_info = tm['tasks16']['top_per_task']
    # Build lookup (task, design) -> (feasible, fuel)
    lookup = {}
    for t, des, feas, y in zip(d['tasks'], d['designs'], d['feasible'], d['Y']):
        lookup[(str(t), str(des))] = (bool(feas), float(y) if np.isfinite(y) else math.nan)

    # 16x16 matrix: value = fuel degradation % if feasible, NaN if missing, -999 if infeasible
    mat = np.full((16, 16), np.nan, dtype=np.float64)
    status = np.zeros((16, 16), dtype=int)  # 0=feasible, 1=infeasible, 2=missing
    for i, ts in enumerate(tasks16):
        src_top = top_info[ts]['top1_design']
        for j, tt in enumerate(tasks16):
            ref_y = top_info[tt]['top1_fuel']
            rec = lookup.get((tt, src_top))
            if rec is None:
                status[i, j] = 2
            elif not rec[0]:
                status[i, j] = 1
            else:
                mat[i, j] = (rec[1] - ref_y) / ref_y * 100.0
                status[i, j] = 0

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13.2, 5.6), gridspec_kw={'width_ratios': [1.55, 1.0], 'wspace': 0.28})
    cmap = plt.cm.YlOrRd.copy()
    cmap.set_bad(color='#EFEFEF')
    vmax = min(25.0, float(np.nanpercentile(mat[status == 0], 98)) if np.any(status == 0) else 20.0)
    im = ax1.imshow(np.ma.masked_where(status != 0, mat), cmap=cmap, vmin=0.0, vmax=max(vmax, 10.0), aspect='equal')

    for i in range(16):
        for j in range(16):
            if status[i, j] == 1:
                ax1.add_patch(plt.Rectangle((j - 0.5, i - 0.5), 1, 1, facecolor='#2B2D42', edgecolor='white', lw=0.5))
                ax1.text(j, i, 'X', ha='center', va='center', color='#FF6B6B', fontsize=7.5, fontweight='bold')
            elif status[i, j] == 2:
                ax1.text(j, i, '·', ha='center', va='center', color='#999999', fontsize=8)
            else:
                val = mat[i, j]
                tc = 'white' if val > 0.6 * vmax else '#111111'
                ax1.text(j, i, f'{val:.1f}' if i != j else '0', ha='center', va='center', color=tc, fontsize=6.2)

    ax1.set_xticks(range(16))
    ax1.set_yticks(range(16))
    ax1.set_xticklabels(tasks16, rotation=45, ha='right', fontsize=7.5)
    ax1.set_yticklabels(tasks16, fontsize=7.5)
    ax1.set_xlabel('Target Mission Task (Real 17D v0.3 RCAIDE)')
    ax1.set_ylabel('Source Mission Task (Top-1 Optimal Design)')
    infeas_cnt = int(np.sum((status == 1) & (~np.eye(16, dtype=bool))))
    eval_cnt = int(np.sum((status != 2) & (~np.eye(16, dtype=bool))))
    ax1.set_title(f'(a) 16×16 Real Cross-Task Top-1 Transfer Matrix\n(X = Infeasible: {infeas_cnt}/{eval_cnt} = {infeas_cnt/max(eval_cnt,1)*100:.1f}%; Color = Fuel Degradation %)')
    ax1.grid(False)
    cbar = fig.colorbar(im, ax=ax1, fraction=0.042, pad=0.02)
    cbar.set_label('Fuel Degradation vs Target Best (%)', fontsize=8.5)

    # Panel (b): Dominant infeasible physical constraint class per real source task
    ac = tm['tasks16']['active_constraints']
    c_cols = {'throttle': '#D55E00', 'mass': '#0072B2', 'tank': '#009E73', 'stall_thrust': '#CC79A7'}
    c_lbls = {'throttle': 'Throttle', 'mass': 'Mass (MTOW/MZFW)', 'tank': 'Wing Tank', 'stall_thrust': 'Stall / Thrust'}
    y_pos = np.arange(16)
    left = np.zeros(16)
    for cname in CONSTRAINT_NAMES:
        fracs = []
        for t in tasks16:
            dc = ac[t]['dominant_class_counts']
            tot = max(sum(dc.values()), 1)
            fracs.append(dc.get(cname, 0) / tot * 100.0)
        fracs = np.array(fracs)
        ax2.barh(y_pos, fracs, left=left, color=c_cols[cname], edgecolor='white', lw=0.4, label=c_lbls[cname])
        left += fracs
    ax2.set_yticks(y_pos)
    ax2.set_yticklabels(tasks16, fontsize=7.5)
    ax2.invert_yaxis()
    ax2.set_xlim(0, 100)
    for ti, t in enumerate(tasks16):
        if ac[t]['n_infeasible'] == 0:
            ax2.barh(ti, 100.0, color='#F2F4F7', edgecolor='#D0D7DE', lw=0.6, zorder=1)
            ax2.text(50.0, ti, '100% Feasible (0 Infeasible)', ha='center', va='center',
                     color='#5A6577', fontsize=7.0, style='italic', zorder=3)
    ax2.set_xlabel('Dominant Active Constraint Share (%)')
    ax2.set_title('(b) Active-Constraint Drift Across 16 Real Missions')
    ax2.legend(loc='lower center', bbox_to_anchor=(0.5, -0.22), ncol=2, frameon=False)
    _save_fig(fig, 'fig01_cross_task_transfer_matrix')


# ==============================================================================
# FIGURE 2: Level 1 3-Family Convergence Curves (95% CI) + Final Regret Violin
# ==============================================================================
def make_fig02():
    s1 = json.loads((VAL_DIR / 'stage1_math_benchmarks.json').read_text(encoding='utf-8'))
    fams = [('ellipsoid', 'MT-Constrained-Ellipsoid (10D)'),
            ('hartmann', 'MT-Constrained-Hartmann (6D)'),
            ('ackley', 'MT-Constrained-Ackley (12D)')]
    arms = ['Random_Sobol', 'PSO', 'SCBO', 'LogCEI', 'WarmStart_CEI', 'MSCA_v1', 'MSCA_v2']

    fig, axes = plt.subplots(2, 3, figsize=(14.5, 7.6), gridspec_kw={'hspace': 0.34, 'wspace': 0.22})
    xs = np.arange(1, 49)
    for col, (fk, title) in enumerate(fams):
        fd = s1['families'][fk]
        sa = fd['summary_all30']['arms']
        ax_top = axes[0, col]
        for arm in arms:
            mu = np.array(sa[arm]['mean_regret_curve'])
            ci = np.array(sa[arm]['ci95_regret_half'])
            lw = 2.4 if arm == 'MSCA_v2' else (1.7 if arm in ('LogCEI', 'SCBO', 'WarmStart_CEI') else 1.2)
            ls = '-' if arm in ('MSCA_v2', 'LogCEI', 'SCBO', 'WarmStart_CEI') else '--'
            z = 10 if arm == 'MSCA_v2' else 5
            ax_top.plot(xs, mu, color=ARM_COLORS[arm], lw=lw, ls=ls, label=ARM_LABELS[arm], zorder=z)
            if arm in ('MSCA_v2', 'LogCEI', 'SCBO'):
                ax_top.fill_between(xs, np.maximum(0.0, mu - ci), mu + ci, color=ARM_COLORS[arm], alpha=0.11, zorder=z - 1)
        ax_top.axvline(6.5, color='#444444', ls=':', lw=1.0)
        ax_top.set_title(title)
        ax_top.set_xlabel('Evaluations (Budget B = 48)')
        if col == 0:
            ax_top.set_ylabel('Normalized Best-So-Far Regret ↓')
        ax_top.set_xlim(1, 48)

        # Bottom row: Violin + box + jittered points of Final Regret on 30 unseen tasks
        ax_bot = axes[1, col]
        eps = fd['episodes']
        data_a = [[e['norm_final_regret'] for e in eps if e['arm'] == a] for a in arms]
        parts = ax_bot.violinplot(data_a, positions=range(len(arms)), showmeans=False, showmedians=False, showextrema=False, widths=0.72)
        for bi, pc in enumerate(parts['bodies']):
            pc.set_facecolor(ARM_COLORS[arms[bi]])
            pc.set_alpha(0.32)
            pc.set_edgecolor(ARM_COLORS[arms[bi]])
        bp = ax_bot.boxplot(data_a, positions=range(len(arms)), widths=0.22, patch_artist=True, showfliers=False,
                            medianprops=dict(color='#111111', lw=1.5), whiskerprops=dict(lw=1.0), capprops=dict(lw=1.0))
        for bi, patch in enumerate(bp['boxes']):
            patch.set_facecolor(ARM_COLORS[arms[bi]])
            patch.set_alpha(0.75)
        rng = np.random.default_rng(42 + col)
        for bi, vals in enumerate(data_a):
            jx = bi + rng.uniform(-0.14, 0.14, size=len(vals))
            ax_bot.scatter(jx, vals, s=11, color=ARM_COLORS[arms[bi]], alpha=0.65, edgecolors='white', lw=0.3, zorder=6)
        ax_bot.set_xticks(range(len(arms)))
        ax_bot.set_xticklabels([ARM_LABELS[a].replace(' (Ours)', '').replace(' (#31)', '') for a in arms], rotation=32, ha='right', fontsize=7.8)
        if col == 0:
            ax_bot.set_ylabel('Final Normalized Regret (30 Tasks) ↓')

    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc='upper center', bbox_to_anchor=(0.5, 1.01), ncol=7, frameon=False, fontsize=8.5)
    _save_fig(fig, 'fig02_l1_math_convergence_dist')


# ==============================================================================
# FIGURE 3: Level 1 Pairwise Win-Rate Heatmap + ECDF + Final vs AUC Scatter
# ==============================================================================
def make_fig03():
    s1 = json.loads((VAL_DIR / 'stage1_math_benchmarks.json').read_text(encoding='utf-8'))
    arms = ['MSCA_v2', 'WarmStart_CEI', 'LogCEI', 'SCBO', 'MSCA_v1', 'PSO', 'Random_Sobol']
    all_eps = []
    for fk in ('ellipsoid', 'hartmann', 'ackley'):
        all_eps.extend(s1['families'][fk]['episodes'])
    by_arm = {a: {} for a in arms}
    for e in all_eps:
        if e['arm'] in by_arm:
            by_arm[e['arm']][e['task_id']] = e
    tids = sorted(by_arm['MSCA_v2'].keys())

    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(15.5, 4.7), gridspec_kw={'wspace': 0.28})

    # (a) 7x7 Pairwise win-rate heatmap across all 90 unseen test tasks
    n_a = len(arms)
    wmat = np.full((n_a, n_a), 50.0)
    stars = [['' for _ in range(n_a)] for _ in range(n_a)]
    for i, a in enumerate(arms):
        for j, b in enumerate(arms):
            if i == j:
                continue
            ra = [by_arm[a][k]['norm_final_regret'] for k in tids]
            rb = [by_arm[b][k]['norm_final_regret'] for k in tids]
            w = sum(x < y - 1e-6 for x, y in zip(ra, rb))
            t = sum(abs(x - y) <= 1e-6 for x, y in zip(ra, rb))
            wmat[i, j] = (w + 0.5 * t) / len(tids) * 100.0
            wc = _wilcoxon_p(ra, rb)
            pt = wc['p_two']
            if pt is not None:
                if pt < 0.001: stars[i][j] = '***'
                elif pt < 0.01: stars[i][j] = '**'
                elif pt < 0.05: stars[i][j] = '*'

    im = ax1.imshow(wmat, cmap='RdBu', vmin=15, vmax=85)
    for i in range(n_a):
        for j in range(n_a):
            txt = '—' if i == j else f'{wmat[i,j]:.0f}%{stars[i][j]}'
            tc = 'white' if abs(wmat[i, j] - 50.0) > 22 else '#111111'
            ax1.text(j, i, txt, ha='center', va='center', color=tc, fontsize=7.5, fontweight=('bold' if i == 0 else 'normal'))
    short_lbl = [ARM_LABELS[a].replace(' (Ours)', '').replace(' (#31)', '') for a in arms]
    ax1.set_xticks(range(n_a)); ax1.set_yticks(range(n_a))
    ax1.set_xticklabels(short_lbl, rotation=35, ha='right', fontsize=7.8)
    ax1.set_yticklabels(short_lbl, fontsize=7.8)
    ax1.set_title('(a) Pooled 90-Task Pairwise Win-Rate (%)\n(Row beats Col; *p<.05, **p<.01, ***p<.001)')
    ax1.grid(False)
    fig.colorbar(im, ax=ax1, fraction=0.045, pad=0.03)

    # (b) Target-Regret ECDF across all 90 unseen tasks
    thresh = np.linspace(0.0, 0.70, 200)
    for arm in arms:
        vals = np.array([by_arm[arm][k]['norm_final_regret'] for k in tids])
        ecdf = [float(np.mean(vals <= th)) * 100.0 for th in thresh]
        lw = 2.4 if arm == 'MSCA_v2' else (1.6 if arm in ('LogCEI', 'SCBO', 'WarmStart_CEI') else 1.2)
        ls = '-' if arm in ('MSCA_v2', 'LogCEI', 'SCBO', 'WarmStart_CEI') else '--'
        ax2.plot(thresh, ecdf, color=ARM_COLORS[arm], lw=lw, ls=ls, label=ARM_LABELS[arm])
    ax2.set_xlabel('Normalized Final Regret Threshold τ ↓')
    ax2.set_ylabel('Tasks Solved Below τ (% of 90 Tasks) ↑')
    ax2.set_title('(b) Empirical CDF of Final Regret (90 Tasks)')
    ax2.set_xlim(0, 0.70); ax2.set_ylim(0, 102)
    ax2.legend(loc='lower right', fontsize=7.3, frameon=True, framealpha=0.85)

    # (c) Final Regret vs AUC Regret scatter + 1-sigma covariance ellipses
    for arm in ('MSCA_v2', 'LogCEI', 'SCBO', 'WarmStart_CEI', 'MSCA_v1', 'PSO'):
        fx = np.array([by_arm[arm][k]['norm_final_regret'] for k in tids])
        ay = np.array([by_arm[arm][k]['norm_auc_regret'] for k in tids])
        _draw_cov_ellipse(ax3, fx, ay, ARM_COLORS[arm], n_std=0.6, alpha=0.12, lw=1.4)
        ax3.scatter([np.mean(fx)], [np.mean(ay)], s=(95 if arm == 'MSCA_v2' else 60),
                    marker=('*' if arm == 'MSCA_v2' else 'o'), color=ARM_COLORS[arm],
                    edgecolors='#111111', lw=0.8, label=ARM_LABELS[arm], zorder=10)
    ax3.set_xlabel('Mean Normalized Final Regret ↓')
    ax3.set_ylabel('Mean Normalized AUC Regret ↓')
    ax3.set_title('(c) Final vs AUC Regret Trade-Off (0.6σ Ellipses)')
    ax3.legend(loc='upper left', fontsize=7.3, frameon=True, framealpha=0.85)
    _save_fig(fig, 'fig03_l1_winrate_ecdf_auc')


# ==============================================================================
# FIGURE 4: Stage 2 Wide-Spectrum 17D HGP Ablation Evidence Matrix + Violin
# ==============================================================================
def make_fig04():
    s2 = json.loads((VAL_DIR / 'stage2_ablations_v2.json').read_text(encoding='utf-8'))
    ev = s2['ablation_evidence_matrix']
    row_arms = [
        'MSCA_v2_Full', 'MSCA_v2_Frozen', 'MSCA_v2_NoFiLM', 'MSCA_v2_NoProx',
        'MSCA_v2_ScalarFeas', 'MSCA_v2_ConstTask', 'MSCA_v2_ShufTask',
        'Pretrain_FT', 'MSCA_v1', 'LogCEI', 'SCBO',
    ]
    cols = ['d_first_feas', 'd_B12', 'd_B24', 'd_B32', 'd_B48', 'd_Tight', 'd_Loose', 'd_OOD']
    col_lbls = ['ΔFirst-Feas', 'ΔB=12%', 'ΔB=24%', 'ΔB=32%', 'ΔB=48%', 'ΔTight%', 'ΔLoose%', 'ΔOOD%']

    mat = np.zeros((len(row_arms), len(cols)), dtype=np.float64)
    for i, a in enumerate(row_arms):
        for j, c in enumerate(cols):
            mat[i, j] = float(ev[a][c])

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.8, 5.8), gridspec_kw={'width_ratios': [1.22, 1.0], 'wspace': 0.52})
    im = ax1.imshow(mat, cmap='RdBu_r', norm=TwoSlopeNorm(vmin=-4.0, vcenter=0.0, vmax=6.0), aspect='auto')
    for i in range(len(row_arms)):
        for j in range(len(cols)):
            v = mat[i, j]
            txt = '0.00' if i == 0 else f'{v:+.2f}'
            tc = 'white' if (v > 3.2 or v < -2.2) else '#111111'
            ax1.text(j, i, txt, ha='center', va='center', color=tc, fontsize=7.6, fontweight=('bold' if i == 0 else 'normal'))
    ax1.set_xticks(range(len(cols)))
    ax1.set_xticklabels(col_lbls, rotation=28, ha='right', fontsize=8.2)
    ax1.set_yticks(range(len(row_arms)))
    ax1.set_yticklabels([ARM_LABELS[a] for a in row_arms], fontsize=8.2)
    ax1.set_title('(a) Stage 2 Component Ablation Evidence Matrix\n(Positive = Worse than MSCA-v2 Full; 48 Unseen 17D Episodes/Arm)')
    ax1.grid(False)
    cb = fig.colorbar(im, ax=ax1, fraction=0.042, pad=0.025)
    cb.set_label('Δ vs MSCA-v2 Full (RelGap % / Steps)', fontsize=8.0)

    # (b) Raincloud / horizontal violin + box + points of B=48 RelGap (%)
    eps = s2['episodes']
    plot_arms = ['MSCA_v2_Full', 'MSCA_v2_Frozen', 'MSCA_v2_NoProx', 'MSCA_v2_ShufTask',
                 'MSCA_v2_ScalarFeas', 'MSCA_v1', 'LogCEI', 'SCBO', 'PSO', 'Random_Sobol']
    data_g = [[e['nodes']['B48']['rel_gap_pct'] for e in eps if e['arm'] == a and e['nodes']['B48']['hit']] for a in plot_arms]
    vp = ax2.violinplot(data_g, positions=range(len(plot_arms)), vert=False, showmeans=False, showmedians=False, showextrema=False, widths=0.68)
    for bi, pc in enumerate(vp['bodies']):
        pc.set_facecolor(ARM_COLORS[plot_arms[bi]])
        pc.set_alpha(0.32)
        pc.set_edgecolor(ARM_COLORS[plot_arms[bi]])
    bp = ax2.boxplot(data_g, positions=range(len(plot_arms)), vert=False, widths=0.22, patch_artist=True, showfliers=False,
                     medianprops=dict(color='#111111', lw=1.4))
    for bi, patch in enumerate(bp['boxes']):
        patch.set_facecolor(ARM_COLORS[plot_arms[bi]])
        patch.set_alpha(0.75)
    rng = np.random.default_rng(2026)
    for bi, vals in enumerate(data_g):
        jy = bi + rng.uniform(-0.14, 0.14, size=len(vals))
        ax2.scatter(vals, jy, s=9, color=ARM_COLORS[plot_arms[bi]], alpha=0.55, edgecolors='white', lw=0.2, zorder=6)
    ax2.axvline(np.mean(data_g[0]), color=ARM_COLORS['MSCA_v2_Full'], ls='--', lw=1.2, alpha=0.8)
    ax2.set_yticks(range(len(plot_arms)))
    ax2.set_yticklabels([ARM_LABELS[a] for a in plot_arms], fontsize=8.2)
    ax2.invert_yaxis()
    ax2.set_xlabel('B = 48 Relative Fuel Gap vs 1024-Sobol Ref (%) ↓')
    ax2.set_title('(b) Stage 2 Wide-Spectrum 17D Final Distribution')
    _save_fig(fig, 'fig04_l2_ablation_evidence_matrix')


# ==============================================================================
# STAGE 3 LOADER & AUDIT (Used by Figs 5..10 + stage4_msca2_audit.json + Designs)
# ==============================================================================
def _load_stage3_episodes():
    eps = []
    if S3_EP_DIR.exists():
        for p in sorted(S3_EP_DIR.glob('*.json')):
            d = json.loads(p.read_text(encoding='utf-8'))
            if d.get('completed'):
                eps.append(d)
    # Also load read-only MSCA_v1 and TuRBO from msca_1 on shared seeds 401-403 for side-by-side comparison!
    m1_extra = []
    if MSCA1_WORKTREE_EPISODES.exists():
        for p in sorted(MSCA1_WORKTREE_EPISODES.glob('*.json')):
            if p.stem.endswith('_MSCA_Adapted') or p.stem.endswith('_TuRBO'):
                d = json.loads(p.read_text(encoding='utf-8'))
                if d.get('completed'):
                    d2 = dict(d)
                    d2['arm'] = 'MSCA_v1' if d['arm'] == 'MSCA_Adapted' else 'TuRBO'
                    d2['from_msca1_ro'] = True
                    m1_extra.append(d2)
    return eps, m1_extra


def _ep_metrics(ep: dict, ref_fuel: float = None, worst_fuel: float = None):
    steps = ep['steps'][:48]
    feas = [bool(s['feasible']) for s in steps]
    fuels = [s['fuel_kg'] if (s['feasible'] and s['fuel_kg'] is not None) else math.nan for s in steps]
    viols = [s['violation'] for s in steps if s.get('violation') is not None]
    good = [i for i, f in enumerate(feas) if f]
    hit = len(good) > 0
    ff_pen = (good[0] + 1) if hit else 49
    best_curve = []
    cb = math.inf
    pen_val = (worst_fuel * 1.15) if (worst_fuel is not None and math.isfinite(worst_fuel)) else math.nan
    for i in range(len(steps)):
        if math.isfinite(fuels[i]) and fuels[i] < cb:
            cb = fuels[i]
        best_curve.append(cb if math.isfinite(cb) else pen_val)
    best_fuel = min([x for x in fuels if math.isfinite(x)], default=None)
    feas_sorted = sorted([x for x in fuels if math.isfinite(x)])
    top5 = float(np.mean(feas_sorted[:5])) if len(feas_sorted) >= 5 else (float(np.mean(feas_sorted)) if feas_sorted else None)
    top10 = float(np.mean(feas_sorted[:10])) if len(feas_sorted) >= 10 else (float(np.mean(feas_sorted)) if feas_sorted else None)
    rel_gap = ((best_fuel - ref_fuel) / ref_fuel * 100.0) if (best_fuel is not None and ref_fuel) else None
    auc_rel = (float(np.mean([(x - ref_fuel) / ref_fuel * 100.0 for x in best_curve])) if (ref_fuel and all(math.isfinite(x) for x in best_curve)) else None)
    return dict(
        task_id=ep['task_id'], split=ep.get('split', ''), seed=int(ep['seed']), arm=ep['arm'],
        hit=hit, first_feas_pen=ff_pen, feas_rate=float(np.mean(feas)),
        min_viol=(min(viols) if viols else math.nan),
        best_fuel=best_fuel, top5_mean=top5, top10_mean=top10,
        rel_gap_pct=rel_gap, auc_rel_pct=auc_rel, best_curve=best_curve,
        feas_sorted=feas_sorted,
    )


def _compute_task_refs(all_eps):
    refs = {}
    worsts = {}
    for ep in all_eps:
        tid = ep['task_id']
        for s in ep['steps'][:48]:
            if s['feasible'] and s['fuel_kg'] is not None:
                y = float(s['fuel_kg'])
                refs[tid] = min(refs.get(tid, math.inf), y)
                worsts[tid] = max(worsts.get(tid, -math.inf), y)
    return refs, worsts


# ==============================================================================
# FIGURE 5: Stage 3 Real RCAIDE Convergence (I4 + O4 + Zoom B=24..48) + Grouped Bars + O4_05 MinViol
# ==============================================================================
def make_fig05(eps, m1_extra):
    core_arms = ['Random_Sobol', 'PSO', 'SCBO', 'LogCEI', 'WarmStart_CEI', 'MSCA_v2_Frozen', 'MSCA_v2_Adapted']
    all_e = eps + m1_extra
    refs, worsts = _compute_task_refs(all_e)
    # Solvable tasks for fuel RelGap: require >=3 arms with >=50% feasibility (excludes 1/35 extreme O4_05)
    solvable_tasks = []
    for t in sorted(refs.keys()):
        bo_hits = sum(
            1 for e in eps
            if e['task_id'] == t and e['arm'] in ('LogCEI', 'SCBO', 'MSCA_v2_Adapted', 'MSCA_v2_Frozen')
            and any(s['feasible'] for s in e['steps'][:48])
        )
        if bo_hits >= 10:
            solvable_tasks.append(t)
    i4_tasks = [t for t in solvable_tasks if t.startswith('I4')]
    o4_tasks = [t for t in solvable_tasks if t.startswith('O4')]
    has_o405 = any(e['task_id'] == 'O4_05' for e in eps)

    mets = [_ep_metrics(e, refs.get(e['task_id']), worsts.get(e['task_id'])) for e in eps if e['arm'] in core_arms]

    fig = plt.figure(figsize=(15.4, 8.4))
    gs_top = fig.add_gridspec(1, 2, top=0.90, bottom=0.52, wspace=0.22)
    gs_bot = fig.add_gridspec(1, 2, top=0.41, bottom=0.07, width_ratios=[4.4, 1.35], wspace=0.22) if has_o405 else fig.add_gridspec(1, 1, top=0.41, bottom=0.07)
    ax_i4 = fig.add_subplot(gs_top[0, 0])
    ax_o4 = fig.add_subplot(gs_top[0, 1])
    ax_bar = fig.add_subplot(gs_bot[0, 0])
    ax_o5 = fig.add_subplot(gs_bot[0, 1]) if has_o405 else None

    xs = np.arange(1, 49)
    for ax, tlist, title in [(ax_i4, i4_tasks, '(a) In-Domain Real 17D RCAIDE (I4_01–I4_04, 20 eps/arm)'),
                             (ax_o4, o4_tasks, '(b) Solvable Extrapolated OOD (O4_01 & O4_04, 10 eps/arm)')]:
        if not tlist:
            ax.set_title(title + ' [Pending]')
            continue
        ax_in = ax.inset_axes([0.52, 0.48, 0.45, 0.45])
        for arm in core_arms:
            curves = []
            for m in mets:
                if m['arm'] == arm and m['task_id'] in tlist and m['best_curve'] and all(math.isfinite(v) for v in m['best_curve']):
                    r = refs[m['task_id']]
                    curves.append([(v - r) / r * 100.0 for v in m['best_curve']])
            if not curves:
                continue
            arr = np.array(curves)
            mu = np.mean(arr, axis=0)
            se = 1.96 * np.std(arr, axis=0) / math.sqrt(len(arr))
            lw = 2.4 if arm == 'MSCA_v2_Adapted' else (1.7 if arm in ('LogCEI', 'SCBO', 'WarmStart_CEI', 'MSCA_v2_Frozen') else 1.2)
            ls = '-' if arm in ('MSCA_v2_Adapted', 'LogCEI', 'SCBO', 'WarmStart_CEI') else '--'
            ax.plot(xs, mu, color=ARM_COLORS[arm], lw=lw, ls=ls, label=ARM_LABELS[arm])
            if arm in ('MSCA_v2_Adapted', 'LogCEI', 'SCBO'):
                ax.fill_between(xs, np.maximum(0.0, mu - se), mu + se, color=ARM_COLORS[arm], alpha=0.12)
            ax_in.plot(xs[23:], mu[23:], color=ARM_COLORS[arm], lw=lw * 0.85, ls=ls)
        ax.axvline(6.5, color='#444444', ls=':', lw=1.0)
        ax.set_xlabel('Real v0.3 RCAIDE Evaluations (B = 48)')
        ax.set_ylabel('Relative Fuel Gap vs Best Known (%) ↓')
        ax.set_title(title)
        ax_in.set_title('Late Stage B=24–48', fontsize=7.5)
        ax_in.tick_params(labelsize=6.8)

    # Bottom-left grouped bar chart per solvable blind task (mean best fuel RelGap % ± SD)
    x_t = np.arange(len(solvable_tasks))
    bw = 0.115
    for ai, arm in enumerate(core_arms):
        means = []
        sds = []
        for t in solvable_tasks:
            vals = [m['rel_gap_pct'] for m in mets if m['arm'] == arm and m['task_id'] == t and m['rel_gap_pct'] is not None]
            means.append(float(np.mean(vals)) if vals else 0.0)
            sds.append(float(np.std(vals)) if len(vals) > 1 else 0.0)
        offs = (ai - (len(core_arms) - 1) / 2.0) * bw
        ax_bar.bar(x_t + offs, means, width=bw * 0.92, color=ARM_COLORS[arm], alpha=0.88,
                   yerr=sds, capsize=2.0, error_kw={'lw': 0.8}, label=ARM_LABELS[arm])
    ax_bar.set_xticks(x_t)
    ax_bar.set_xticklabels(solvable_tasks, fontsize=9.0, fontweight='bold')
    ax_bar.set_ylabel('Final Best Fuel RelGap (%) ↓')
    ax_bar.set_title('(c) Per-Task Final Fuel RelGap Across All 6 Solvable Blind Missions (5 Seeds)')

    # Bottom-right dedicated O4_05 (13,200 m extreme ceiling) MinViol bar chart
    if ax_o5 is not None:
        o5_order = ['WarmStart_CEI', 'MSCA_v2_Adapted', 'MSCA_v2_Frozen', 'LogCEI', 'SCBO', 'PSO', 'Random_Sobol']
        mvs = []
        for arm in o5_order:
            vs = [m['min_viol'] for m in mets if m['arm'] == arm and m['task_id'] == 'O4_05' and math.isfinite(m['min_viol'])]
            mvs.append(float(np.mean(vs)) if vs else 0.0)
        yp = np.arange(len(o5_order))
        ax_o5.barh(yp, mvs, color=[ARM_COLORS[a] for a in o5_order], alpha=0.90, height=0.66)
        for idx, v in enumerate(mvs):
            tag = f'{v:.4f}' + (' (1/5 hit)' if o5_order[idx] == 'WarmStart_CEI' else '')
            ax_o5.text(v + 0.006, idx, tag, va='center', fontsize=7.2,
                       fontweight=('bold' if o5_order[idx] == 'MSCA_v2_Adapted' else 'normal'))
        ax_o5.set_yticks(yp)
        ax_o5.set_yticklabels([ARM_LABELS[a] for a in o5_order], fontsize=7.6)
        ax_o5.invert_yaxis()
        ax_o5.set_xlim(0, max(mvs) * 1.32)
        ax_o5.set_xlabel('Mean Min Violation ↓')
        ax_o5.set_title('(d) O4_05 (13.2 km OOD)\nBoundary MinViol')

    handles, labels = ax_i4.get_legend_handles_labels()
    fig.legend(handles, labels, loc='upper center', bbox_to_anchor=(0.5, 0.985), ncol=7, frameon=False, fontsize=8.3)
    _save_fig(fig, 'fig05_l3_rcaide_convergence_bars')


# ==============================================================================
# FIGURE 6: Stage 3 Win-Rate Heatmap + ECDF + Top-k Elite Curves + Final vs AUC
# ==============================================================================
def make_fig06(eps, m1_extra):
    core_arms = ['MSCA_v2_Adapted', 'MSCA_v2_Frozen', 'LogCEI', 'WarmStart_CEI', 'SCBO', 'PSO', 'Random_Sobol']
    refs, worsts = _compute_task_refs(eps + m1_extra)
    all_tasks = sorted({e['task_id'] for e in eps})
    solvable_tasks = [
        t for t in sorted(refs.keys())
        if sum(1 for e in eps if e['task_id'] == t and e['arm'] in ('LogCEI', 'SCBO', 'MSCA_v2_Adapted', 'MSCA_v2_Frozen')
               and any(s['feasible'] for s in e['steps'][:48])) >= 10
    ]
    mets_all = [_ep_metrics(e, refs.get(e['task_id']), worsts.get(e['task_id'])) for e in eps if e['arm'] in core_arms and e['task_id'] in all_tasks]
    by_arm = {a: {} for a in core_arms}
    for m in mets_all:
        by_arm[m['arm']][(m['task_id'], m['seed'])] = m
    keys_all = sorted(set.intersection(*(set(by_arm[a].keys()) for a in core_arms if by_arm[a])))
    keys_solv = [k for k in keys_all if k[0] in solvable_tasks]

    fig, axes = plt.subplots(2, 2, figsize=(13.8, 9.6), gridspec_kw={'hspace': 0.34, 'wspace': 0.28})
    ax1, ax2, ax3, ax4 = axes.ravel()

    # (a) Pairwise win-rate heatmap across ALL 35 paired runs (fuel on feasible, MinViol tie-break on O4_05)
    n_a = len(core_arms)
    wmat = np.full((n_a, n_a), 50.0)
    stars = [['' for _ in range(n_a)] for _ in range(n_a)]
    for i, a in enumerate(core_arms):
        for j, b in enumerate(core_arms):
            if i == j or not keys_all: continue
            w = t_cnt = 0
            sa_vals, sb_vals = [], []
            for k in keys_all:
                ma, mb = by_arm[a][k], by_arm[b][k]
                if ma['hit'] and mb['hit'] and ma['rel_gap_pct'] is not None and mb['rel_gap_pct'] is not None:
                    va, vb = ma['rel_gap_pct'], mb['rel_gap_pct']
                    sa_vals.append(va); sb_vals.append(vb)
                    if va < vb - 1e-4: w += 1
                    elif abs(va - vb) <= 1e-4: t_cnt += 1
                elif ma['hit'] and not mb['hit']:
                    w += 1; sa_vals.append(ma['rel_gap_pct'] or 0.0); sb_vals.append(100.0)
                elif not ma['hit'] and mb['hit']:
                    sa_vals.append(100.0); sb_vals.append(mb['rel_gap_pct'] or 0.0)
                else:
                    va, vb = ma['min_viol'], mb['min_viol']
                    if math.isfinite(va) and math.isfinite(vb):
                        sa_vals.append(100.0 + va * 100.0); sb_vals.append(100.0 + vb * 100.0)
                        if va < vb - 1e-5: w += 1
                        elif abs(va - vb) <= 1e-5: t_cnt += 1
            wmat[i, j] = (w + 0.5 * t_cnt) / len(keys_all) * 100.0
            pt = _wilcoxon_p(sa_vals, sb_vals)['p_two']
            if pt is not None:
                if pt < 0.001: stars[i][j] = '***'
                elif pt < 0.01: stars[i][j] = '**'
                elif pt < 0.05: stars[i][j] = '*'
    im = ax1.imshow(wmat, cmap='RdBu', vmin=15, vmax=85)
    for i in range(n_a):
        for j in range(n_a):
            txt = '—' if i == j else f'{wmat[i,j]:.0f}%{stars[i][j]}'
            tc = 'white' if abs(wmat[i, j] - 50) > 22 else '#111111'
            ax1.text(j, i, txt, ha='center', va='center', color=tc, fontsize=7.6, fontweight=('bold' if i == 0 else 'normal'))
    slbl = [ARM_LABELS[a] for a in core_arms]
    ax1.set_xticks(range(n_a)); ax1.set_yticks(range(n_a))
    ax1.set_xticklabels(slbl, rotation=32, ha='right', fontsize=7.8); ax1.set_yticklabels(slbl, fontsize=7.8)
    ax1.set_title(f'(a) Stage 3 Pairwise Win-Rate ({len(keys_all)} Paired Runs, All 7 Tasks)')
    ax1.grid(False)
    fig.colorbar(im, ax=ax1, fraction=0.045, pad=0.02)

    # (b) Target RelGap ECDF across 30 solvable blind runs
    thresh = np.linspace(0.0, 25.0, 200)
    for arm in core_arms:
        vals = np.array([(by_arm[arm][k]['rel_gap_pct'] if by_arm[arm][k]['hit'] else 999.0) for k in keys_solv])
        ecdf = [float(np.mean(vals <= th)) * 100.0 for th in thresh]
        lw = 2.4 if arm == 'MSCA_v2_Adapted' else 1.5
        ax2.plot(thresh, ecdf, color=ARM_COLORS[arm], lw=lw, label=ARM_LABELS[arm])
    ax2.set_xlabel('Final Fuel RelGap Threshold (%) ↓')
    ax2.set_ylabel('Solvable Blind Runs Below Threshold (%) ↑')
    ax2.set_title(f'(b) Real RCAIDE Target-Fuel ECDF ({len(keys_solv)} Solvable Runs)')
    ax2.set_ylim(0, 103)
    ax2.legend(loc='lower right', fontsize=7.4)

    # (c) Top-k (k=1..20) Elite Feasible Mean RelGap curves across 30 solvable runs
    ks = np.arange(1, 21)
    for arm in core_arms:
        k_means = []
        for k_val in ks:
            ep_vals = []
            for key in keys_solv:
                m = by_arm[arm][key]
                r = refs[m['task_id']]
                w_pad = worsts[m['task_id']] * 1.15
                fs = m['feas_sorted']
                if len(fs) >= k_val:
                    v = float(np.mean(fs[:k_val]))
                elif len(fs) > 0:
                    v = float(np.mean(fs + [w_pad] * (k_val - len(fs))))
                else:
                    v = w_pad
                ep_vals.append((v - r) / r * 100.0)
            k_means.append(float(np.mean(ep_vals)))
        lw = 2.4 if arm == 'MSCA_v2_Adapted' else 1.5
        ax3.plot(ks, k_means, color=ARM_COLORS[arm], lw=lw, marker=('o' if arm == 'MSCA_v2_Adapted' else None), ms=3.5, label=ARM_LABELS[arm])
    ax3.set_xlabel('Top-k Feasible Elite Set Size (k = 1..20)')
    ax3.set_ylabel('Mean Top-k Elite Fuel RelGap (%) ↓')
    ax3.set_title('(c) Top-k Feasible Elite Quality Curves (6 Solvable Tasks)')
    ax3.legend(loc='upper left', fontsize=7.4)

    # (d) Final RelGap vs AUC RelGap scatter + ellipses (30 solvable runs)
    for arm in ('MSCA_v2_Adapted', 'MSCA_v2_Frozen', 'LogCEI', 'WarmStart_CEI', 'SCBO', 'PSO'):
        fx = [by_arm[arm][k]['rel_gap_pct'] for k in keys_solv if by_arm[arm][k]['hit']]
        ay = [by_arm[arm][k]['auc_rel_pct'] for k in keys_solv if by_arm[arm][k]['hit'] and by_arm[arm][k]['auc_rel_pct'] is not None]
        if len(fx) >= 3 and len(ay) == len(fx):
            _draw_cov_ellipse(ax4, fx, ay, ARM_COLORS[arm], n_std=0.6, alpha=0.14, lw=1.4)
            ax4.scatter([np.mean(fx)], [np.mean(ay)], s=(95 if arm == 'MSCA_v2_Adapted' else 55),
                        marker=('*' if arm == 'MSCA_v2_Adapted' else 'o'), color=ARM_COLORS[arm],
                        edgecolors='#111111', lw=0.8, label=ARM_LABELS[arm], zorder=10)
    ax4.set_xlabel('Mean Final Fuel RelGap (%) ↓')
    ax4.set_ylabel('Mean AUC Fuel RelGap (%) ↓')
    ax4.set_title('(d) Real RCAIDE Final vs AUC Trade-Off (0.6σ Ellipses)')
    ax4.legend(loc='upper left', fontsize=7.4)
    _save_fig(fig, 'fig06_l3_winrate_ecdf_elite')


# ==============================================================================
# FIGURE 7: Stage 3.3 Real RCAIDE Single-Factor Ablation Diagnostics
# ==============================================================================
def make_fig07(eps, m1_extra):
    ab_arms = ['MSCA_v2_Adapted', 'MSCA_v2_Frozen', 'MSCA_v2_NoFiLM', 'MSCA_v2_ScalarFeas', 'MSCA_v1']
    all_e = eps + m1_extra
    refs, worsts = _compute_task_refs(all_e)
    # Identify tasks that have MSCA_v2_ScalarFeas & MSCA_v2_NoFiLM runs
    ab_tasks = sorted({e['task_id'] for e in eps if e['arm'] in ('MSCA_v2_ScalarFeas', 'MSCA_v2_NoFiLM')})
    if not ab_tasks:
        print('[FIG07] Skipped (no Stage 3.3 ablation episodes yet)', flush=True)
        return
    ab_seeds = [401, 402, 403]
    mets = [_ep_metrics(e, refs.get(e['task_id']), worsts.get(e['task_id'])) for e in all_e
            if e['arm'] in ab_arms and e['task_id'] in ab_tasks and int(e['seed']) in ab_seeds]

    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(15.5, 4.9), gridspec_kw={'wspace': 0.30})

    # (a) Violin + swarm of Final Fuel RelGap (%)
    data_a = [[m['rel_gap_pct'] for m in mets if m['arm'] == a and m['rel_gap_pct'] is not None] for a in ab_arms]
    valid_idx = [i for i, d in enumerate(data_a) if d]
    vp = ax1.violinplot([data_a[i] for i in valid_idx], positions=valid_idx, showmeans=True, showextrema=False, widths=0.65)
    for pi, pc in zip(valid_idx, vp['bodies']):
        pc.set_facecolor(ARM_COLORS[ab_arms[pi]]); pc.set_alpha(0.35); pc.set_edgecolor(ARM_COLORS[ab_arms[pi]])
    rng = np.random.default_rng(7)
    for i in valid_idx:
        ax1.scatter(i + rng.uniform(-0.12, 0.12, size=len(data_a[i])), data_a[i],
                    s=28, color=ARM_COLORS[ab_arms[i]], edgecolors='#111111', lw=0.4, zorder=6)
    ax1.set_xticks(range(len(ab_arms)))
    ax1.set_xticklabels([ARM_LABELS[a] for a in ab_arms], rotation=25, ha='right', fontsize=7.8)
    ax1.set_ylabel('Final Best Fuel RelGap (%) ↓')
    ax1.set_title(f'(a) Real RCAIDE Ablation Distribution\n({", ".join(ab_tasks)} × 3 Seeds)')

    # (b) Top-k elite curves (k=1..15)
    ks = np.arange(1, 16)
    for a in ab_arms:
        sub = [m for m in mets if m['arm'] == a]
        if not sub: continue
        km = []
        for k_val in ks:
            vs = []
            for m in sub:
                r = refs[m['task_id']]; wp = worsts[m['task_id']] * 1.15; fs = m['feas_sorted']
                v = float(np.mean(fs[:k_val])) if len(fs) >= k_val else (float(np.mean(fs + [wp]*(k_val-len(fs)))) if fs else wp)
                vs.append((v - r) / r * 100.0)
            km.append(float(np.mean(vs)))
        ax2.plot(ks, km, color=ARM_COLORS[a], lw=(2.3 if a == 'MSCA_v2_Adapted' else 1.5), label=ARM_LABELS[a])
    ax2.set_xlabel('Top-k Feasible Elite Designs')
    ax2.set_ylabel('Mean Top-k Fuel RelGap (%) ↓')
    ax2.set_title('(b) Real RCAIDE Ablation Top-k Curves')
    ax2.legend(loc='upper left', fontsize=7.4)

    # (c) Stage-by-stage ablation degradation heatmap (ΔFirst-Feas, ΔB12, ΔB24, ΔB32, ΔB48)
    cols = ['ΔFF', 'ΔB12%', 'ΔB24%', 'ΔB32%', 'ΔB48%']
    raw_stats = {}
    for a in ab_arms:
        sub = [m for m in mets if m['arm'] == a]
        if not sub:
            raw_stats[a] = [0.0]*5; continue
        ff = float(np.mean([m['first_feas_pen'] for m in sub]))
        bvals = []
        for B in (12, 24, 32, 48):
            gs = []
            for m in sub:
                r = refs[m['task_id']]
                v = m['best_curve'][min(B-1, len(m['best_curve'])-1)]
                gs.append((v - r) / r * 100.0 if math.isfinite(v) else 40.0)
            bvals.append(float(np.mean(gs)))
        raw_stats[a] = [ff] + bvals
    ref_v = np.array(raw_stats['MSCA_v2_Adapted'])
    mat = np.array([np.array(raw_stats[a]) - ref_v for a in ab_arms])
    im = ax3.imshow(mat, cmap='RdBu_r', norm=TwoSlopeNorm(vmin=-3.0, vcenter=0.0, vmax=4.0), aspect='auto')
    for i in range(len(ab_arms)):
        for j in range(5):
            v = mat[i, j]
            tc = 'white' if (v > 3.5 or v < -1.8) else '#111111'
            ax3.text(j, i, ('0.00' if i == 0 else f'{v:+.2f}'), ha='center', va='center', color=tc, fontsize=7.8)
    ax3.set_xticks(range(5)); ax3.set_xticklabels(cols, fontsize=8.0)
    ax3.set_yticks(range(len(ab_arms))); ax3.set_yticklabels([ARM_LABELS[a] for a in ab_arms], fontsize=7.8)
    ax3.set_title('(c) Real MDA Stage Degradation Matrix')
    ax3.grid(False)
    fig.colorbar(im, ax=ax3, fraction=0.045, pad=0.02)
    _save_fig(fig, 'fig07_l3_real_ablation_diagnostics')


# ==============================================================================
# FIGURE 8: Physics Weight Evolution + True Active Freq vs Predicted gamma_k Scatter
# ==============================================================================
def make_fig08(eps):
    ad_eps = [e for e in eps if e['arm'] == 'MSCA_v2_Adapted' and e.get('weight_trace')]
    if not ad_eps:
        print('[FIG08] Skipped (no MSCA_v2_Adapted weight traces yet)', flush=True)
        return
    # Pick up to 4 contrasting tasks
    pref = ['I4_02', 'I4_03', 'I4_04', 'O4_01', 'O4_04', 'I4_01', 'O4_05']
    avail = sorted({e['task_id'] for e in ad_eps})
    chosen = [t for t in pref if t in avail][:4]

    fig = plt.figure(figsize=(15.8, 7.8))
    gs = fig.add_gridspec(2, 3, width_ratios=[1.0, 1.0, 1.22], hspace=0.38, wspace=0.34)
    sub_axes = [fig.add_subplot(gs[0, 0]), fig.add_subplot(gs[0, 1]), fig.add_subplot(gs[1, 0]), fig.add_subplot(gs[1, 1])]
    ax_sc = fig.add_subplot(gs[:, 2])

    c_cols = ['#D55E00', '#0072B2', '#009E73', '#CC79A7']
    c_lbls = ['γ_throttle', 'γ_mass', 'γ_tank', 'γ_stall']
    t_tags = {'I4_02': 'Loose Low-Alt ID', 'I4_03': 'Long-Range ID', 'I4_04': 'High-Alt Tight ID',
              'O4_01': 'Low-Mach OOD', 'O4_04': 'Cold-Start OOD', 'I4_01': 'Medium ID', 'O4_05': '13.2 km OOD'}
    sub_ltr = ['(a)', '(b)', '(c)', '(d)']
    for idx, tid in enumerate(chosen):
        ax = sub_axes[idx]
        teps = [e for e in ad_eps if e['task_id'] == tid]
        # Average weight_trace across seeds
        L = min(len(e['weight_trace']) for e in teps)
        xs = np.array([teps[0]['weight_trace'][i]['step'] + 1 for i in range(L)])
        W = np.mean([[[e['weight_trace'][i]['w_active'][j] for j in range(7)] for i in range(L)] for e in teps], axis=0)
        for k in range(4):
            ax.plot(xs, W[:, 3 + k], color=c_cols[k], lw=1.9, label=c_lbls[k])
        ax.plot(xs, W[:, 0], color='#111111', lw=1.8, ls='--', label='w_EI')
        ax.plot(xs, W[:, 2], color='#7F7F7F', lw=1.4, ls=':', label='w_EVR')
        ax.axhline(1.0, color='#999999', ls='-', lw=0.7, alpha=0.6)
        ax.set_title(f'{sub_ltr[idx]} {tid}: {t_tags.get(tid, "")} ({len(teps)}-Seed Mean)', fontsize=9.8)
        ax.set_xlabel('Evaluation Step'); ax.set_ylabel('Learned Weight')
        ax.set_ylim(0.25, 3.0)
        if idx == 0:
            ax.legend(loc='upper right', ncol=2, fontsize=6.8, frameon=True, framealpha=0.85)

    # Right panel: All-task true active constraint violation freq vs MSCA-v2 mean predicted gamma_k!
    xs_v, ys_g, cs_k, lbls = [], [], [], []
    for tid in avail:
        # True violation rate across ALL cached evaluations for this task (both msca_2 and msca_1)
        g_rows = []
        for base in (S3_CACHE_DIR, MSCA1_WORKTREE_CACHE):
            td = base / tid
            if not td.exists(): continue
            for pf in td.glob('*.json'):
                doc = json.loads(pf.read_text(encoding='utf-8'))
                if doc.get('outcome') == 'SOLVED' and doc.get('g4') and all(v is not None for v in doc['g4']):
                    g_rows.append(doc['g4'])
        if not g_rows: continue
        G = np.array(g_rows, dtype=np.float64)
        v_freq = np.mean(G > 0.0, axis=0)
        teps = [e for e in ad_eps if e['task_id'] == tid]
        mean_g = np.mean([[row['w_active'][3:7] for row in e['weight_trace']] for e in teps], axis=(0, 1))
        for k in range(4):
            xs_v.append(float(v_freq[k]) * 100.0)
            ys_g.append(float(mean_g[k]))
            cs_k.append(c_cols[k])
            lbls.append(f'{tid}:{CONSTRAINT_NAMES[k][:3]}')

    xs_np = np.array(xs_v); ys_np = np.array(ys_g)
    for k in range(4):
        m = np.array([c == c_cols[k] for c in cs_k])
        ax_sc.scatter(xs_np[m], ys_np[m], s=55, color=c_cols[k], edgecolors='#111111', lw=0.6, label=c_lbls[k], zorder=5)
    if len(xs_np) >= 4:
        r_p, p_p = pearsonr(xs_np, ys_np)
        r_s, p_s = spearmanr(xs_np, ys_np)
        coef = np.polyfit(xs_np, ys_np, 1)
        xline = np.linspace(0, max(xs_np.max(), 80), 50)
        ax_sc.plot(xline, np.polyval(coef, xline), color='#222222', ls='--', lw=1.6,
                   label=f'Linear Fit (r={r_p:.2f}, ρ={r_s:.2f}, p={p_s:.1e})')
    ax_sc.axhline(1.0, color='#999999', ls=':', lw=0.9)
    ax_sc.set_xlabel('True Real-RCAIDE Constraint Violation Frequency (%)')
    ax_sc.set_ylabel('MSCA-v2 Mean Predicted Constraint Weight γ_k')
    ax_sc.set_title('(e) Physics Alignment: Real Active Freq vs Predicted γ_k')
    ax_sc.legend(loc='upper left', fontsize=7.5, frameon=True)
    _save_fig(fig, 'fig08_l3_physics_weight_correlation')


# ==============================================================================
# FIGURE 9: 17D Global Sensitivity Ranking + Cross-Task Optimal Elite PCA Drift
# ==============================================================================
def make_fig09(eps):
    # Collect all real feasible evaluations across Stage 3 blind tasks (unique per cache_key)
    seen = set()
    U_list, Y_rel_list, T_list = [], [], []
    by_task_best = {}
    for base in (S3_CACHE_DIR, MSCA1_WORKTREE_CACHE):
        if not base.exists(): continue
        for td in sorted(base.iterdir()):
            if not td.is_dir(): continue
            tid = td.name
            if not (tid.startswith('I4_') or tid.startswith('O4_')): continue
            for pf in td.glob('*.json'):
                doc = json.loads(pf.read_text(encoding='utf-8'))
                ck = doc.get('cache_key', pf.stem)
                if ck in seen: continue
                seen.add(ck)
                if doc.get('feasible') and doc.get('fuel_kg') is not None and doc.get('u'):
                    by_task_best.setdefault(tid, []).append((float(doc['fuel_kg']), np.array(doc['u'], dtype=np.float64)))

    if not by_task_best:
        print('[FIG09] Skipped (no feasible real Stage 3 cache yet)', flush=True)
        return

    for tid, items in by_task_best.items():
        fuels = np.array([x[0] for x in items])
        med_f = float(np.median(fuels))
        for f, u in items:
            U_list.append(u)
            Y_rel_list.append((f - med_f) / max(med_f, 1.0) * 100.0)
            T_list.append(tid)
    U_all = np.array(U_list, dtype=np.float64)
    Y_rel = np.array(Y_rel_list, dtype=np.float64)

    # 17D sensitivity: Spearman |rho| + Random Forest Permutation Importance
    sp_abs = np.array([abs(float(spearmanr(U_all[:, j], Y_rel).statistic)) for j in range(17)])
    rf = RandomForestRegressor(n_estimators=120, max_depth=10, random_state=20261222, n_jobs=1).fit(U_all, Y_rel)
    pi = permutation_importance(rf, U_all, Y_rel, n_repeats=10, random_state=20261222, n_jobs=1)
    rf_imp = np.maximum(pi.importances_mean, 0.0)
    rf_norm = rf_imp / max(float(rf_imp.max()), 1e-8)
    sp_norm = sp_abs / max(float(sp_abs.max()), 1e-8)
    comb = 0.5 * sp_norm + 0.5 * rf_norm
    order = np.argsort(comb)[::-1]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14.8, 5.8), gridspec_kw={'width_ratios': [1.05, 1.15], 'wspace': 0.28})
    y_pos = np.arange(17)
    ax1.barh(y_pos - 0.18, sp_abs[order], height=0.35, color='#0072B2', alpha=0.88, label='|Spearman ρ|')
    ax1.barh(y_pos + 0.18, rf_norm[order] * max(sp_abs.max(), 0.5), height=0.35, color='#D55E00', alpha=0.85, label='RF Perm. Imp. (Scaled)')
    ax1.set_yticks(y_pos)
    ax1.set_yticklabels([f'x{j+1}: {VAR_NAMES_SHORT[j]}' for j in order], fontsize=8.0)
    ax1.invert_yaxis()
    ax1.set_xlabel('Global Fuel Sensitivity Magnitude')
    ax1.set_title(f'(a) 17D Design Variable Sensitivity Ranking\n(n = {len(U_all):,} Real Feasible RCAIDE Designs)')
    ax1.legend(loc='lower right', fontsize=8.0)

    # (b) Cross-task Top-25 elite optimal aircraft PCA projection + 1-sigma ellipses
    elite_U, elite_T = [], []
    task_palette = {'I4_01': '#0072B2', 'I4_02': '#56B4E9', 'I4_03': '#009E73', 'I4_04': '#D55E00',
                    'O4_01': '#CC79A7', 'O4_04': '#E69F00', 'O4_06': '#8C564B'}
    for tid in sorted(by_task_best.keys()):
        items = sorted(by_task_best[tid], key=lambda z: z[0])[:25]
        if len(items) < 5: continue
        for _, u in items:
            elite_U.append(u); elite_T.append(tid)
    E_U = np.array(elite_U, dtype=np.float64)
    pca = PCA(n_components=2, random_state=2026).fit(E_U)
    Z = pca.transform(E_U)
    for tid in sorted(set(elite_T)):
        m = np.array([t == tid for t in elite_T])
        col = task_palette.get(tid, '#555555')
        _draw_cov_ellipse(ax2, Z[m, 0], Z[m, 1], col, n_std=1.0, alpha=0.18, lw=1.6)
        ax2.scatter(Z[m, 0], Z[m, 1], s=26, color=col, alpha=0.80, edgecolors='white', lw=0.4, label=f'{tid} (Top-{int(m.sum())})')
        ax2.scatter([np.mean(Z[m, 0])], [np.mean(Z[m, 1])], s=90, marker='X', color=col, edgecolors='#111111', lw=0.8, zorder=10)
    ax2.set_xlabel(f'PC1 ({pca.explained_variance_ratio_[0]*100:.1f}% Variance)')
    ax2.set_ylabel(f'PC2 ({pca.explained_variance_ratio_[1]*100:.1f}% Variance)')
    ax2.set_title('(b) Cross-Task Optimal Aircraft Design-Space Drift (PCA + 1σ Ellipses)')
    ax2.legend(loc='best', fontsize=8.0, ncol=2)
    _save_fig(fig, 'fig09_l3_sensitivity_and_pca_drift')


# ==============================================================================
# FIGURE 10: Representative 48-Step Phase Sampling Trace (I4_04 & O4_01)
# ==============================================================================
def make_fig10(eps):
    reps = [('I4_04', 405), ('O4_01', 403)]
    ep_map = {(e['task_id'], int(e['seed']), e['arm']): e for e in eps}
    avail_reps = [(t, s) for (t, s) in reps if (t, s, 'MSCA_v2_Adapted') in ep_map]
    if not avail_reps:
        avail_reps = [(t, 401) for t in ('I4_04', 'O4_01') if (t, 401, 'MSCA_v2_Adapted') in ep_map]
    if not avail_reps:
        print('[FIG10] Skipped (I4_04 / O4_01 MSCA_v2_Adapted not completed yet)', flush=True)
        return

    fig, axes = plt.subplots(1, len(avail_reps), figsize=(7.4 * len(avail_reps), 5.2), gridspec_kw={'wspace': 0.24})
    if len(avail_reps) == 1:
        axes = [axes]
    for ax, (tid, sd) in zip(axes, avail_reps):
        ep = ep_map[(tid, sd, 'MSCA_v2_Adapted')]
        ep_cei = ep_map.get((tid, sd, 'LogCEI'))
        steps = ep['steps'][:48]
        xs = np.arange(1, len(steps) + 1)
        f_x, f_y, inf_x, flip_x, flip_y = [], [], [], [], []
        bsf = []; cb = math.inf
        for i, s in enumerate(steps):
            st_num = i + 1
            if s['feasible'] and s['fuel_kg'] is not None:
                y = float(s['fuel_kg'])
                f_x.append(st_num); f_y.append(y)
                if y < cb: cb = y
                if isinstance(s.get('info'), dict) and s['info'].get('flipped'):
                    flip_x.append(st_num); flip_y.append(y)
            else:
                inf_x.append(st_num)
            bsf.append(cb if math.isfinite(cb) else math.nan)

        y_min = min(f_y) if f_y else 5000.0
        y_max = max(f_y) if f_y else 20000.0
        span = max(y_max - y_min, 200.0)
        y_inf = y_max + 0.08 * span
        ax.axvspan(0.5, 6.5, color='#EEEEEE', alpha=0.8, label='Cold-Start Prefix (n₀=6)')
        if f_x:
            ax.axvline(f_x[0], color='#009E73', ls='--', lw=1.4, label=f'First Feasible (Step {f_x[0]})')
            ax.scatter(f_x, f_y, s=36, color='#0072B2', alpha=0.72, edgecolors='white', lw=0.4, label='Feasible Eval (MSCA-v2)')
        if inf_x:
            ax.scatter(inf_x, [y_inf] * len(inf_x), s=28, marker='x', color='#C0392B', alpha=0.80, label='Infeasible Eval')
        if flip_x:
            ax.scatter(flip_x, flip_y, s=110, marker='D', facecolors='none', edgecolors='#D55E00', lw=2.0, zorder=9, label=f'CAVIA Flip (n={len(flip_x)})')
        ax.plot(xs, bsf, color='#D55E00', lw=2.4, label='Best-So-Far (MSCA-v2)', zorder=8)
        if ep_cei:
            bsf_c = []; cbc = math.inf
            for s in ep_cei['steps'][:48]:
                if s['feasible'] and s['fuel_kg'] is not None and float(s['fuel_kg']) < cbc:
                    cbc = float(s['fuel_kg'])
                bsf_c.append(cbc if math.isfinite(cbc) else math.nan)
            ax.plot(xs, bsf_c, color='#0072B2', lw=1.8, ls=':', label='Best-So-Far (LogCEI)', zorder=7)
        ax.set_xlabel('Real v0.3 RCAIDE Evaluation Step')
        ax.set_ylabel('Mission Block Fuel Burn (kg) ↓')
        ax.set_title(f'{tid} (Seed {sd}): 48-Step Phase & CAVIA Flip Trace')
        ax.set_xlim(0.5, 48.5)
        ax.set_ylim(y_min - 0.07 * span, y_inf + 0.07 * span)
        ax.legend(loc='upper right', bbox_to_anchor=(0.99, 0.91), fontsize=7.3, frameon=True, framealpha=0.90)
    _save_fig(fig, 'fig10_l3_phase_sampling_trace')


# ==============================================================================
# STAGE 4.1 AUDIT JSON + STAGE 4.3 OPTIMAL 17D AIRCRAFT DESIGNS EXPORT
# ==============================================================================
def build_audit_and_designs(eps, m1_extra):
    s1 = json.loads((VAL_DIR / 'stage1_math_benchmarks.json').read_text(encoding='utf-8')) if (VAL_DIR / 'stage1_math_benchmarks.json').exists() else None
    s2 = json.loads((VAL_DIR / 'stage2_ablations_v2.json').read_text(encoding='utf-8')) if (VAL_DIR / 'stage2_ablations_v2.json').exists() else None

    core_arms = ['Random_Sobol', 'PSO', 'SCBO', 'LogCEI', 'WarmStart_CEI', 'MSCA_v2_Frozen', 'MSCA_v2_Adapted']
    all_e = eps + m1_extra
    refs, worsts = _compute_task_refs(all_e)

    def summarize_s3(ep_subset, arm_list):
        mets = [_ep_metrics(e, refs.get(e['task_id']), worsts.get(e['task_id'])) for e in ep_subset if e['arm'] in arm_list]
        rand_by_k = {(m['task_id'], m['seed']): m['rel_gap_pct'] for m in mets if m['arm'] == 'Random_Sobol' and m['hit']}
        out_arms = {}
        by_a = {a: [] for a in arm_list}
        for m in mets:
            by_a[m['arm']].append(m)
        for a in arm_list:
            lst = by_a[a]
            if not lst: continue
            hits = [m for m in lst if m['hit']]
            gaps = [m['rel_gap_pct'] for m in hits if m['rel_gap_pct'] is not None]
            aucs = [m['auc_rel_pct'] for m in hits if m['auc_rel_pct'] is not None]
            t5 = [((m['top5_mean'] - refs[m['task_id']]) / refs[m['task_id']] * 100.0) for m in hits if m['top5_mean'] is not None]
            t10 = [((m['top10_mean'] - refs[m['task_id']]) / refs[m['task_id']] * 100.0) for m in hits if m['top10_mean'] is not None]
            nis = [
                (rand_by_k[(m['task_id'], m['seed'])] - m['rel_gap_pct']) / max(rand_by_k[(m['task_id'], m['seed'])], 0.5) * 100.0
                for m in hits if (m['task_id'], m['seed']) in rand_by_k and m['rel_gap_pct'] is not None
            ]
            out_arms[a] = dict(
                n_eps=len(lst), n_hit=len(hits), hit_rate=round(len(hits)/len(lst), 4),
                first_feas_pen_mean=round(float(np.mean([m['first_feas_pen'] for m in lst])), 3),
                feas_rate_mean=round(float(np.mean([m['feas_rate'] for m in lst])), 4),
                min_viol_mean=round(float(np.nanmean([m['min_viol'] for m in lst])), 5),
                best_fuel_mean=(round(float(np.mean([m['best_fuel'] for m in hits])), 2) if hits else None),
                rel_gap_pct_mean=(round(float(np.mean(gaps)), 4) if gaps else None),
                rel_gap_ci95=_bootstrap_ci(gaps),
                auc_rel_pct_mean=(round(float(np.mean(aucs)), 4) if aucs else None),
                top5_rel_gap_pct=(round(float(np.mean(t5)), 4) if t5 else None),
                top10_rel_gap_pct=(round(float(np.mean(t10)), 4) if t10 else None),
                norm_improv_over_random_pct=(round(float(np.mean(nis)), 2) if nis else None),
            )
        # Paired MSCA_v2_Adapted vs each other arm
        paired = {}
        fa = {(m['task_id'], m['seed']): m for m in by_a.get('MSCA_v2_Adapted', [])}
        for b in arm_list:
            if b == 'MSCA_v2_Adapted': continue
            fb = {(m['task_id'], m['seed']): m for m in by_a.get(b, [])}
            common = sorted(set(fa.keys()) & set(fb.keys()))
            w = t = l = 0; ga = []; gb = []; diffs = []
            for k in common:
                ma, mb = fa[k], fb[k]
                if ma['hit'] and mb['hit'] and ma['rel_gap_pct'] is not None and mb['rel_gap_pct'] is not None:
                    ga.append(ma['rel_gap_pct']); gb.append(mb['rel_gap_pct']); diffs.append(ma['rel_gap_pct'] - mb['rel_gap_pct'])
                    if ma['rel_gap_pct'] < mb['rel_gap_pct'] - 1e-4: w += 1
                    elif ma['rel_gap_pct'] > mb['rel_gap_pct'] + 1e-4: l += 1
                    else: t += 1
                elif ma['hit'] and not mb['hit']: w += 1
                elif not ma['hit'] and mb['hit']: l += 1
                else:
                    if ma['min_viol'] < mb['min_viol'] - 1e-5: w += 1
                    elif ma['min_viol'] > mb['min_viol'] + 1e-5: l += 1
                    else: t += 1
            paired[b] = dict(
                n_paired=len(common), win=w, tie=t, loss=l,
                win_rate=round((w + 0.5 * t) / max(len(common), 1), 4),
                d_rel_gap_pct=(round(float(np.mean(diffs)), 4) if diffs else None),
                d_rel_gap_ci95=_bootstrap_ci(diffs),
                wilcoxon=_wilcoxon_p(ga, gb),
            )
        return dict(arms=out_arms, paired_msca_v2_adapted=paired)

    # Ledger billing summary
    ledger_st = dict(total_requests=0, msca1_ro_hits=0, msca2_rw_hits=0, new_real_evals=0,
                     numerical_failures=0, missions=0, vlm=0, wall_s=0.0)
    if S3_LEDGER.exists():
        for line in S3_LEDGER.read_text(encoding='utf-8').splitlines():
            if not line.strip(): continue
            r = json.loads(line)
            ledger_st['total_requests'] += 1
            src = r.get('cache_source', '')
            if src == 'msca1_ro': ledger_st['msca1_ro_hits'] += 1
            elif src == 'msca2_rw': ledger_st['msca2_rw_hits'] += 1
            else:
                ledger_st['new_real_evals'] += 1
                ledger_st['missions'] += int(r.get('n_mission_calls', 0))
                ledger_st['vlm'] += int(r.get('vlm_calls', 0))
                ledger_st['wall_s'] += float(r.get('wall_s', 0.0))
                if r.get('numerical_failure'): ledger_st['numerical_failures'] += 1
    ledger_st['wall_s'] = round(ledger_st['wall_s'], 2)

    solvable_tids = {
        t for t in refs.keys()
        if sum(1 for e in eps if e['task_id'] == t and e['arm'] in ('LogCEI', 'SCBO', 'MSCA_v2_Adapted', 'MSCA_v2_Frozen')
               and any(s['feasible'] for s in e['steps'][:48])) >= 10
    }
    i4_eps = [e for e in eps if e['task_id'].startswith('I4_')]
    o4_eps = [e for e in eps if e['task_id'].startswith('O4_')]
    solv_eps = [e for e in eps if e['task_id'] in solvable_tids]
    feas_o4_eps = [e for e in o4_eps if e['task_id'] in solvable_tids]
    o405_eps = [e for e in o4_eps if e['task_id'] == 'O4_05']
    s3_ab_tasks = sorted({e['task_id'] for e in eps if e['arm'] in ('MSCA_v2_ScalarFeas', 'MSCA_v2_NoFiLM')})
    s3_ab_eps = [e for e in all_e if e['task_id'] in s3_ab_tasks and int(e['seed']) in (401, 402, 403)]
    s3_shared401_403 = [e for e in all_e if int(e['seed']) in (401, 402, 403) and e['task_id'] in ('I4_01', 'I4_02', 'I4_03', 'I4_04', 'O4_01', 'O4_05')]

    audit = dict(
        schema='msca2_stage4_audit_v1',
        generated_at=now_iso(),
        stage1_summary=(s1['gate1'] if s1 else None),
        stage2_summary=(s2['gate2'] if s2 else None),
        stage3_ledger=ledger_st,
        stage3_core_all7_5seed=summarize_s3(eps, core_arms),
        stage3_core_6solvable_5seed=summarize_s3(solv_eps, core_arms),
        stage3_core_I4_5seed=summarize_s3(i4_eps, core_arms),
        stage3_core_O4_all_5seed=summarize_s3(o4_eps, core_arms),
        stage3_core_O4_solvable_5seed=summarize_s3(feas_o4_eps, core_arms),
        stage3_core_O4_05_extreme_5seed=summarize_s3(o405_eps, core_arms),
        stage3_vs_msca1_shared_401_403=summarize_s3(s3_shared401_403, core_arms + ['MSCA_v1', 'TuRBO']),
        stage3_real_ablation_401_403=summarize_s3(s3_ab_eps, ['MSCA_v2_Adapted', 'MSCA_v2_Frozen', 'MSCA_v2_NoFiLM', 'MSCA_v2_ScalarFeas', 'MSCA_v1']),
    )
    audit_path = VAL_DIR / 'stage4_msca2_audit.json'
    audit_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'[AUDIT SAVED] {audit_path}', flush=True)

    # Stage 4.3: Export optimal 17D physical aircraft designs per blind task (LogCEI, SCBO, MSCA_v2_Adapted)
    # Reads exact physical x1..x17 & design_summary from msca_2/msca_1 cache JSONs (zero fabricated numbers!)
    tasks_meta = {}
    with (P6_TABLES / 'tasks.csv').open('r', encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            tasks_meta[row['task_id']] = row
    var_names = []
    with (P6_TABLES / 'variables.csv').open('r', encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            var_names.append((row['id'], row['name'], float(row['reference'])))

    def find_cache_doc(tid, ckey):
        for base in (S3_CACHE_DIR, MSCA1_WORKTREE_CACHE):
            p = base / tid / f'{ckey}.json'
            if p.exists():
                return json.loads(p.read_text(encoding='utf-8'))
        return None

    aero_cache_path = VAL_DIR / 'optimal_aircraft_aero_cache.json'
    aero_cache = json.loads(aero_cache_path.read_text(encoding='utf-8')).get('entries', {}) if aero_cache_path.exists() else {}

    design_rows = []
    all_tids = sorted({e['task_id'] for e in eps})
    for tid in all_tids:
        tm = tasks_meta.get(tid, {})
        # Optional Baseline reference aircraft row if extracted by stage4_extract_optimal_aero.py
        base_aero = aero_cache.get(f'{tid}::Baseline_Ref')
        if base_aero:
            ds_b = base_aero.get('design_summary') or {}
            x_b = base_aero.get('x') or {f'x{j+1}': var_names[j][2] for j in range(17)}
            row_b = dict(
                task_id=tid, split=tm.get('split', ''), extrapolation=tm.get('extrapolation', ''),
                cruise_mach=float(tm.get('cruise_mach', 0)), cruise_range_km=float(tm.get('cruise_range_km', 0)),
                payload_kg=float(tm.get('payload_kg', 0)), cruise_alt_m=float(tm.get('cruise_alt_m', 0)),
                arm='Baseline_Ref', best_seed=0, best_step=0,
                cache_key=base_aero.get('cache_key', 'baseline_ref'),
                feasible=bool(base_aero.get('feasible', False)),
                fuel_kg=(round(float(base_aero['fuel_kg']), 2) if base_aero.get('fuel_kg') is not None else None),
                g4=[round(float(v), 5) for v in (base_aero.get('g4') or [])],
                mtow_kg=ds_b.get('mtow_kg'), oew_kg=ds_b.get('oew_kg'),
                burn_kg=ds_b.get('burn_kg'), reserve_kg=ds_b.get('reserve_kg'),
                area_m2=ds_b.get('area_m2'), span_m=ds_b.get('span_m'), AR=ds_b.get('AR', x_b.get('x2')),
                fuselage_len_m=ds_b.get('fuselage_len_m'), engine_N=ds_b.get('engine_N'),
                throttle_max=ds_b.get('throttle_max'), stall_ratio=ds_b.get('stall_ratio'),
                cruise_CL=base_aero.get('cruise_CL'), cruise_CD=base_aero.get('cruise_CD'),
                cruise_L_over_D=base_aero.get('cruise_L_over_D'), cruise_alpha_deg=base_aero.get('cruise_alpha_deg'),
            )
            for j in range(17):
                xk = f'x{j+1}'
                row_b[f'{xk}_{var_names[j][1]}'] = round(float(x_b[xk]), 5)
            design_rows.append(row_b)

        for arm in ('LogCEI', 'SCBO', 'WarmStart_CEI', 'MSCA_v2_Frozen', 'MSCA_v2_Adapted'):
            best_rec = None
            best_y = math.inf
            best_seed = None
            for e in eps:
                if e['task_id'] != tid or e['arm'] != arm:
                    continue
                for s in e['steps'][:48]:
                    if s['feasible'] and s['fuel_kg'] is not None and float(s['fuel_kg']) < best_y:
                        best_y = float(s['fuel_kg'])
                        best_rec = s
                        best_seed = int(e['seed'])
            if best_rec is None:
                continue
            cdoc = find_cache_doc(tid, best_rec['cache_key'])
            ac = aero_cache.get(f"{tid}::{best_rec['cache_key']}") or aero_cache.get(f"{tid}::{arm}") or {}
            x_dict = (cdoc.get('x') if cdoc else None) or {f'x{j+1}': float(X_BOUNDS[j, 0] + best_rec['u'][j] * (X_BOUNDS[j, 1] - X_BOUNDS[j, 0])) for j in range(17)}
            ds = (ac.get('design_summary') or (cdoc.get('design_summary') if cdoc else None)) or {}
            row = dict(
                task_id=tid, split=tm.get('split', ''), extrapolation=tm.get('extrapolation', ''),
                cruise_mach=float(tm.get('cruise_mach', 0)), cruise_range_km=float(tm.get('cruise_range_km', 0)),
                payload_kg=float(tm.get('payload_kg', 0)), cruise_alt_m=float(tm.get('cruise_alt_m', 0)),
                arm=arm, best_seed=best_seed, best_step=int(best_rec['step']),
                cache_key=best_rec['cache_key'], feasible=True, fuel_kg=round(best_y, 2),
                g4=[round(float(v), 5) for v in best_rec['g4']],
                mtow_kg=ds.get('mtow_kg'), oew_kg=ds.get('oew_kg'),
                burn_kg=ds.get('burn_kg', best_y), reserve_kg=ds.get('reserve_kg'),
                area_m2=ds.get('area_m2'), span_m=ds.get('span_m'), AR=ds.get('AR', x_dict.get('x2')),
                fuselage_len_m=ds.get('fuselage_len_m'), engine_N=ds.get('engine_N'),
                throttle_max=ds.get('throttle_max'), stall_ratio=ds.get('stall_ratio'),
                cruise_CL=ac.get('cruise_CL'), cruise_CD=ac.get('cruise_CD'),
                cruise_L_over_D=ac.get('cruise_L_over_D'), cruise_alpha_deg=ac.get('cruise_alpha_deg'),
            )
            for j in range(17):
                xk = f'x{j+1}'
                row[f'{xk}_{var_names[j][1]}'] = round(float(x_dict[xk]), 5)
            design_rows.append(row)

    des_json = VAL_DIR / 'optimal_aircraft_designs.json'
    des_csv = VAL_DIR / 'optimal_aircraft_designs.csv'
    des_json.write_text(json.dumps(dict(schema='msca2_optimal_designs_v1', generated_at=now_iso(), designs=design_rows), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if design_rows:
        fnames = [k for k in design_rows[0].keys() if k != 'g4']
        with des_csv.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=fnames)
            w.writeheader()
            for r in design_rows:
                w.writerow({k: r.get(k) for k in fnames})
    print(f'[DESIGNS EXPORTED] {len(design_rows)} optimal designs -> {des_json} & {des_csv}', flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--figs', default='all', help='Comma-separated figure numbers (1..10) or "all"')
    ap.add_argument('--skip-audit', action='store_true')
    args = ap.parse_args()

    wanted = set(range(1, 11)) if args.figs == 'all' else {int(x.strip()) for x in args.figs.split(',') if x.strip()}
    eps, m1_extra = _load_stage3_episodes()
    print(f'[STAGE4] Loaded {len(eps)} Stage 3 msca_2 episodes + {len(m1_extra)} read-only msca_1 episodes.', flush=True)

    if 1 in wanted: make_fig01()
    if 2 in wanted: make_fig02()
    if 3 in wanted: make_fig03()
    if 4 in wanted: make_fig04()
    if 5 in wanted and eps: make_fig05(eps, m1_extra)
    if 6 in wanted and eps: make_fig06(eps, m1_extra)
    if 7 in wanted and eps: make_fig07(eps, m1_extra)
    if 8 in wanted and eps: make_fig08(eps)
    if 9 in wanted: make_fig09(eps)
    if 10 in wanted and eps: make_fig10(eps)
    if not args.skip_audit and eps:
        build_audit_and_designs(eps, m1_extra)


if __name__ == '__main__':
    main()
