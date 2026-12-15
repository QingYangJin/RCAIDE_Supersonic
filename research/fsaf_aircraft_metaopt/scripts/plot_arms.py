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
from arms_fixed import ALGO_VERSION, RESULT_NAMESPACE
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
FIG = os.path.join(ROOT, 'figures')
ADIR = os.path.join(RES, 'arms_%s' % RESULT_NAMESPACE)
sys.path.insert(0, HERE)
from arms_core import ARMS
import g2_evaluator as G

COLORS = {
    'M01': '#1f77b4', 'M02': '#d62728', 'M03': '#2ca02c',
    'M04': '#9467bd', 'M05': '#ff7f0e', 'M06': '#8c564b',
}
STYLES = {'M01': '-', 'M02': '--', 'M03': '-.', 'M04': ':', 'M05': '-', 'M06': '--'}

# 中文字体：Windows 自带 SimHei / Microsoft YaHei
from matplotlib import font_manager as _fm
_CJK = None
for _name in ('Microsoft YaHei', 'SimHei', 'SimSun', 'Noto Sans CJK SC'):
    try:
        _p = _fm.findfont(_fm.FontProperties(family=_name), fallback_to_default=False)
        if _p and 'dejavu' not in _p.lower():
            _CJK = _name
            break
    except Exception:
        pass
if _CJK:
    plt.rcParams['font.sans-serif'] = [_CJK] + plt.rcParams['font.sans-serif']
plt.rcParams['axes.unicode_minus'] = False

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
        fig.savefig(os.path.join(FIG, 'arms_%s_B%d_s%d_%s_convergence.%s' % (task, B, seed, G.MODEL_TAG, ext)))
    plt.close(fig)


def plot_bars(task, B, seed, data, x0ref):
    arms = sorted(data)
    short = {'M01': 'M01\nGP-EI', 'M02': 'M02\nDE', 'M03': 'M03\nPSO',
             'M04': 'M04\nGP-Sup', 'M05': 'M05\nFSAF-Frz', 'M06': 'M06\nFSAF-Ada'}
    names = [short.get(a, a) for a in arms]
    best = [data[a].get('best_objective') or np.nan for a in arms]
    newpt = [data[a].get('new_points') or 0 for a in arms]
    feas = [data[a].get('n_feasible') or 0 for a in arms]

    fig, axes = plt.subplots(1, 3, figsize=(13, 4.0))
    x = np.arange(len(arms))
    cols = [COLORS[a] for a in arms]

    ax = axes[0]
    ax.bar(x, best, color=cols, alpha=0.85, width=0.65)
    if x0ref:
        ax.axhline(x0ref, color='#555555', linestyle=':', linewidth=1.4, label='x0 = %.1f kg' % x0ref)
    # y 轴不强制从 0 开始，否则差异不可见
    vmin, vmax = min(best + ([x0ref] if x0ref else [])), max(best + ([x0ref] if x0ref else []))
    pad = max((vmax - vmin) * 0.6, 5.0)
    ax.set_ylim(vmin - pad * 0.5, vmax + pad)
    ax.set_xticks(x); ax.set_xticklabels(names, fontsize=8)
    ax.set_ylabel('最佳可行油耗 (kg)')
    ax.set_title('最佳目标值（y 轴非零起点）')
    for i, v in enumerate(best):
        if np.isfinite(v):
            ax.text(i, v, '%.1f' % v, ha='center', va='bottom', fontsize=7, rotation=90)
    if x0ref:
        ax.legend(fontsize=7, loc='lower right')

    ax = axes[1]
    ax.bar(x, feas, color=cols, alpha=0.85, width=0.65)
    ax.set_xticks(x); ax.set_xticklabels(names, fontsize=8)
    ax.set_ylabel('可行点数')
    ax.set_title('可行评价数 / 计费 %d' % B)
    for i, v in enumerate(feas):
        ax.text(i, v, str(v), ha='center', va='bottom', fontsize=7)

    ax = axes[2]
    ax.bar(x, newpt, color=cols, alpha=0.85, width=0.65)
    ax.set_xticks(x); ax.set_xticklabels(names, fontsize=8)
    ax.set_ylabel('真实新点数')
    ax.set_title('真实物理新点（去缓存）')
    for i, v in enumerate(newpt):
        ax.text(i, v, str(v), ha='center', va='bottom', fontsize=7)

    fig.suptitle('%s 六臂对比（B=%d, seed=%d）' % (task, B, seed), fontsize=12)
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(os.path.join(FIG, 'arms_%s_B%d_s%d_%s_bars.%s' % (task, B, seed, G.MODEL_TAG, ext)))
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