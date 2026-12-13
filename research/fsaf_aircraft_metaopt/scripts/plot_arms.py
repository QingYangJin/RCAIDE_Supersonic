# -*- coding: utf-8 -*-
"""六臂结果图表生成（Issue #24 §4）。

每任务输出：
  figures/arms_<task>_B<B>_s<seed>_convergence.png / .pdf   六臂收敛曲线
  figures/arms_<task>_B<B>_s<seed>_bars.png / .pdf          最佳值与计费对比
  results/arms/<task>_B<B>_s<seed>_table.csv                完整数值表
"""
import os, io, sys, json, csv, argparse
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
FIG = os.path.join(ROOT, 'figures')
ADIR = os.path.join(RES, 'arms')
sys.path.insert(0, HERE)
from arms_core import ARMS

COLORS = {
    'M01': '#1f77b4', 'M02': '#d62728', 'M03': '#2ca02c',
    'M04': '#9467bd', 'M05': '#ff7f0e', 'M06': '#8c564b',
}
STYLES = {'M01': '-', 'M02': '--', 'M03': '-.', 'M04': ':', 'M05': '-', 'M06': '--'}

plt.rcParams.update({
    'font.size': 9, 'axes.labelsize': 10, 'axes.titlesize': 11,
    'legend.fontsize': 8, 'xtick.labelsize': 8, 'ytick.labelsize': 8,
    'figure.dpi': 150, 'savefig.dpi': 300, 'savefig.bbox': 'tight',
    'axes.grid': True, 'grid.alpha': 0.3, 'grid.linewidth': 0.5,
})


def load(task, B, seed):
    out = {}
    for arm in sorted(ARMS):
        p = os.path.join(ADIR, '%s_%s_B%d_s%d.json' % (task, arm, B, seed))
        if os.path.exists(p):
            out[arm] = json.load(io.open(p, encoding='utf-8'))
    return out


def plot_convergence(task, B, seed, data, x0ref):
    fig, ax = plt.subplots(figsize=(6.4, 4.0))
    for arm, s in data.items():
        conv = s.get('convergence') or []
        xs = [c['i'] for c in conv]
        ys = [c['best'] if c['best'] is not None else np.nan for c in conv]
        ax.plot(xs, ys, color=COLORS[arm], linestyle=STYLES[arm], linewidth=1.5,
                label='%s %s' % (arm, s.get('arm_name', ARMS[arm]['name'])))
    if x0ref:
        ax.axhline(x0ref, color='#555555', linestyle=':', linewidth=1.2,
                   label='x0 = %.1f kg' % x0ref)
    ax.set_xlabel('累计付费评价次数')
    ax.set_ylabel('最佳可行油耗 (kg)')
    ax.set_title('%s 六臂收敛（B=%d, seed=%d）' % (task, B, seed))
    ax.legend(loc='upper right', framealpha=0.9)
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(os.path.join(FIG, 'arms_%s_B%d_s%d_convergence.%s' % (task, B, seed, ext)))
    plt.close(fig)


def plot_bars(task, B, seed, data, x0ref):
    arms = sorted(data)
    names = ['%s\n%s' % (a, data[a].get('arm_name', ARMS[a]['name'])) for a in arms]
    best = [data[a].get('best_objective') or np.nan for a in arms]
    newpt = [data[a].get('new_points') or 0 for a in arms]
    feas = [data[a].get('n_feasible') or 0 for a in arms]

    fig, axes = plt.subplots(1, 3, figsize=(11, 3.6))
    x = np.arange(len(arms))
    cols = [COLORS[a] for a in arms]

    ax = axes[0]
    ax.bar(x, best, color=cols, alpha=0.85)
    if x0ref:
        ax.axhline(x0ref, color='#555555', linestyle=':', linewidth=1.2, label='x0')
    ax.set_xticks(x); ax.set_xticklabels(names, fontsize=7)
    ax.set_ylabel('最佳可行油耗 (kg)')
    ax.set_title('最佳目标值')
    if x0ref:
        ax.legend(fontsize=7)

    ax = axes[1]
    ax.bar(x, feas, color=cols, alpha=0.85)
    ax.set_xticks(x); ax.set_xticklabels(names, fontsize=7)
    ax.set_ylabel('可行点数')
    ax.set_title('可行评价数 / 计费 %d' % B)

    ax = axes[2]
    ax.bar(x, newpt, color=cols, alpha=0.85)
    ax.set_xticks(x); ax.set_xticklabels(names, fontsize=7)
    ax.set_ylabel('真实新点数')
    ax.set_title('真实物理新点（去缓存）')

    fig.suptitle('%s 六臂对比（B=%d, seed=%d）' % (task, B, seed), fontsize=12)
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(os.path.join(FIG, 'arms_%s_B%d_s%d_bars.%s' % (task, B, seed, ext)))
    plt.close(fig)


def write_csv(task, B, seed, data, x0ref):
    p = os.path.join(ADIR, '%s_B%d_s%d_table.csv' % (task, B, seed))
    with io.open(p, 'w', encoding='utf-8-sig', newline='') as f:
        wr = csv.writer(f)
        wr.writerow(['arm', 'name', 'charged', 'new_points', 'cache_hits',
                     'internal_mission_calls', 'n_feasible', 'feasible_rate',
                     'best_objective_kg', 'x0_kg', 'saving_pct', 'wall_s',
                     'adapt_update_norm'])
        for arm in sorted(data):
            s = data[arm]
            best = s.get('best_objective')
            save = (100.0 * (x0ref - best) / x0ref) if (best and x0ref) else ''
            al = s.get('adapt_log') or []
            norm = al[0].get('update_norm') if al else ''
            wr.writerow([arm, s.get('arm_name', ARMS[arm]['name']),
                         s.get('charged'), s.get('new_points'), s.get('cache_hits'),
                         s.get('internal_mission_calls'), s.get('n_feasible'),
                         round(s.get('feasible_rate') or 0, 4),
                         best if best is not None else '', x0ref or '',
                         round(save, 4) if save != '' else '', s.get('wall_s'), norm])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--task', required=True)
    ap.add_argument('--B', type=int, default=64)
    ap.add_argument('--seed', type=int, default=20261213)
    args = ap.parse_args()
    os.makedirs(FIG, exist_ok=True)

    data = load(args.task, args.B, args.seed)
    if not data:
        print('无数据'); return
    x0ref = None
    xr = os.path.join(RES, 'x0_reference.json')
    if os.path.exists(xr):
        x0ref = json.load(io.open(xr, encoding='utf-8')).get('x0_reference', {}).get(args.task)

    plot_convergence(args.task, args.B, args.seed, data, x0ref)
    plot_bars(args.task, args.B, args.seed, data, x0ref)
    write_csv(args.task, args.B, args.seed, data, x0ref)
    print('[OK] %s B=%d s=%d  %d 臂  x0=%s' % (args.task, args.B, args.seed, len(data), x0ref))


if __name__ == '__main__':
    main()
