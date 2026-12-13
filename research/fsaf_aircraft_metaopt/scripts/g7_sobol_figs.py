# -*- coding: utf-8 -*-
"""G7 Sobol 可行域与目标分布图（Issue #23 第 8 节要求「可行域图」）。"""
import os, sys, io, json
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
FIG = os.path.join(ROOT, 'figures')
sys.path.insert(0, HERE)
from g2_evaluator import VARS, X0, LO, HI, NAMES

plt.rcParams['axes.unicode_minus'] = False
plt.rcParams['font.size'] = 9
plt.rcParams['figure.dpi'] = 130


def main():
    os.makedirs(FIG, exist_ok=True)
    d = json.load(io.open(os.path.join(RES, 'g7_sobol.json'), encoding='utf-8'))
    rs = d['results']
    tasks = sorted(set(r['task'] for r in rs))
    units = {v[0]: v[1] for v in VARS}

    # ---- 图 1：各任务目标分布 + 可行/不可行标记 ----
    fig, axes = plt.subplots(1, len(tasks), figsize=(5.2 * len(tasks), 4.0), squeeze=False)
    for ti, tk in enumerate(tasks):
        ax = axes[0][ti]
        sub = [r for r in rs if r['task'] == tk]
        feas = [r for r in sub if r.get('feasible')]
        infeas = [r for r in sub if r.get('feasible') is False]
        fo = sorted(r['objective'] for r in feas if r.get('objective'))
        if fo:
            ax.hist(fo, bins=12, color='#2E7D32', alpha=0.75, edgecolor='black', linewidth=0.5, label='feasible n=%d' % len(fo))
        if infeas:
            ax.hist([r['diagnostic'] for r in infeas if r.get('diagnostic')], bins=6,
                    color='#C62828', alpha=0.75, edgecolor='black', linewidth=0.5,
                    label='infeasible (diagnostic) n=%d' % len(infeas))
        ax.axvline(3651.682 if tk == 'D01' else 4966.937 if tk == 'D02' else 4235.789,
                   color='#1565C0', linestyle='--', linewidth=1.4, label='x0 baseline')
        ax.set_xlabel('objective fuel [kg]')
        ax.set_ylabel('count')
        ax.set_title('%s  (feasible %d/%d)' % (tk, len(feas), len(sub)))
        ax.legend(fontsize=7)
        ax.grid(alpha=0.3)
    fig.suptitle('G7 Sobol: objective distribution by task', fontsize=11)
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(os.path.join(FIG, 'G7_sobol_objective.' + ext), bbox_inches='tight')
    plt.close(fig)

    # ---- 图 2：14D 变量分布，可行 vs 不可行 ----
    fig, axes = plt.subplots(3, 5, figsize=(16, 9))
    axf = axes.ravel()
    for i, k in enumerate(NAMES):
        ax = axf[i]
        fv = [r['x'][k] for r in rs if r.get('feasible') and k in (r.get('x') or {})]
        iv = [r['x'][k] for r in rs if r.get('feasible') is False and k in (r.get('x') or {})]
        if fv:
            ax.hist(fv, bins=14, color='#2E7D32', alpha=0.7, edgecolor='black', linewidth=0.4, label='feasible')
        if iv:
            ax.hist(iv, bins=8, color='#C62828', alpha=0.8, edgecolor='black', linewidth=0.4, label='infeasible')
        ax.axvline(X0[k], color='#1565C0', linestyle='--', linewidth=1.2)
        ax.set_title('%s  %s' % (k, units[k]), fontsize=8)
        ax.set_xlim(LO[k], HI[k])
        ax.tick_params(labelsize=7)
        ax.grid(alpha=0.3)
        if i == 0:
            ax.legend(fontsize=6)
    for j in range(len(NAMES), len(axf)):
        axf[j].axis('off')
    fig.suptitle('G7 Sobol: 14D sample distribution (blue dashed = x0)', fontsize=11)
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(os.path.join(FIG, 'G7_sobol_14d.' + ext), bbox_inches='tight')
    plt.close(fig)

    # ---- 图 3：可行域投影（两两变量散点）----
    pairs = [('x5', 'x9'), ('x5', 'x13'), ('x9', 'x10'), ('x13', 'x14'),
             ('x5', 'x8'), ('x1', 'x2')]
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))
    for i, (ka, kb) in enumerate(pairs):
        ax = axes.ravel()[i]
        fa = [(r['x'][ka], r['x'][kb]) for r in rs if r.get('feasible')]
        ia = [(r['x'][ka], r['x'][kb]) for r in rs if r.get('feasible') is False]
        if fa:
            ax.scatter([p[0] for p in fa], [p[1] for p in fa], s=22, c='#2E7D32',
                       edgecolors='black', linewidths=0.3, label='feasible')
        if ia:
            ax.scatter([p[0] for p in ia], [p[1] for p in ia], s=42, c='#C62828', marker='X',
                       edgecolors='black', linewidths=0.4, label='infeasible')
        ax.scatter([X0[ka]], [X0[kb]], s=90, c='#1565C0', marker='*', zorder=5, label='x0')
        ax.set_xlabel('%s %s' % (ka, units[ka]), fontsize=8)
        ax.set_ylabel('%s %s' % (kb, units[kb]), fontsize=8)
        ax.set_xlim(LO[ka], HI[ka]); ax.set_ylim(LO[kb], HI[kb])
        ax.grid(alpha=0.3)
        ax.tick_params(labelsize=7)
        if i == 0:
            ax.legend(fontsize=7)
    fig.suptitle('G7 Sobol: feasible-region projections', fontsize=11)
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(os.path.join(FIG, 'G7_sobol_feasible_region.' + ext), bbox_inches='tight')
    plt.close(fig)

    # ---- 图 4：结构/燃油链 vs 目标 ----
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2))
    feas = [r for r in rs if r.get('feasible') and r.get('summary')]
    if feas:
        ax = axes[0]
        ax.scatter([r['summary']['structural']['delta_W_wing'] for r in feas],
                   [r['objective'] for r in feas], s=22, c='#2E7D32', edgecolors='black', linewidths=0.3)
        ax.set_xlabel('delta W_wing [kg]'); ax.set_ylabel('objective fuel [kg]')
        ax.set_title('structure weight vs objective'); ax.grid(alpha=0.3)
        ax = axes[1]
        ax.scatter([r['summary']['tank']['max_fuel_kg'] for r in feas],
                   [r['objective'] for r in feas], s=22, c='#2E7D32', edgecolors='black', linewidths=0.3)
        ax.axvline(15000.0, color='#C62828', linestyle='--', linewidth=1.3, label='required 15000 kg')
        ax.set_xlabel('max_fuel [kg]'); ax.set_ylabel('objective fuel [kg]')
        ax.set_title('fuel capacity vs objective'); ax.legend(fontsize=7); ax.grid(alpha=0.3)
        ax = axes[2]
        ax.scatter([r['summary']['geom']['AR'] for r in feas],
                   [r['objective'] for r in feas], s=22, c='#2E7D32', edgecolors='black', linewidths=0.3)
        ax.axvline(9.2336, color='#1565C0', linestyle='--', linewidth=1.2, label='x0 AR')
        ax.set_xlabel('aspect ratio'); ax.set_ylabel('objective fuel [kg]')
        ax.set_title('AR vs objective'); ax.legend(fontsize=7); ax.grid(alpha=0.3)
    fig.suptitle('G7 Sobol: physical chain vs objective (feasible points only)', fontsize=11)
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(os.path.join(FIG, 'G7_sobol_chain.' + ext), bbox_inches='tight')
    plt.close(fig)

    print('[OK] figures written to', FIG)
    for f in sorted(os.listdir(FIG)):
        print('   ', f, os.path.getsize(os.path.join(FIG, f)), 'B')


if __name__ == '__main__':
    main()