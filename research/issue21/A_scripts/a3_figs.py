# -*- coding: utf-8 -*-
'''A3 补充图：油门/推力包线越界图（18 算例横向条形）。
用法：python a3_figs.py''',
import os, json, glob
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import rcParams
rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
rcParams['axes.unicode_minus'] = False

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
RES = os.path.join(OUT, 'a3')
FIG = os.path.join(OUT, 'fig')

ORDER = ['payload_10000', 'payload_13500', 'base', 'payload_20000',
         'fuel_8000', 'fuel_11000', 'fuel_19000',
         'range_500', 'range_700', 'range_1200', 'range_1500',
         'alt_9144', 'alt_11887',
         'mach_740', 'mach_760', 'mach_800',
         'climbf_075', 'climbf_125']


def load():
    chk = {}
    p = os.path.join(OUT, 'a3_check.json')
    if os.path.exists(p):
        d = json.load(open(p, encoding='utf-8'))
        for c in d['cases']:
            chk[c['case']] = c
    out = {}
    for tag in ORDER:
        pj = os.path.join(RES, tag + '.json')
        if not os.path.exists(pj):
            continue
        out[tag] = json.load(open(pj, encoding='utf-8'))
    return out, chk


def main():
    data, chk = load()
    tags = [t for t in ORDER if t in data]
    thr_max = np.array([max(s['throttle_max'] for s in data[t]['summary']['segments']) for t in tags])
    thr_min = np.array([min(s['throttle_min'] for s in data[t]['summary']['segments']) for t in tags])
    tr_min = np.array([min(s['thrust_min'] for s in data[t]['summary']['segments']) for t in tags])
    fails = set()
    for t in tags:
        c = chk.get(t)
        if c and c['verdict'] != 'OK':
            fails.add(t)

    fig, axes = plt.subplots(1, 3, figsize=(16.0, 7.2))
    y = np.arange(len(tags))[::-1]
    cols = ['#d62728' if t in fails else '#1f77b4' for t in tags]

    ax = axes[0]
    ax.barh(y, thr_max, color=cols, height=0.62)
    ax.axvline(1.0, color='k', ls='--', lw=1.1, label='throttle upper limit = 1')
    ax.set_yticks(y); ax.set_yticklabels(tags, fontsize=8)
    ax.set_xlabel('max throttle [-]'); ax.set_title('(a) 油门上限')
    ax.legend(fontsize=8, loc='lower right'); ax.grid(alpha=0.3, axis='x')
    for yi, v in zip(y, thr_max):
        ax.text(v + 0.01, yi, '%.3f' % v, va='center', fontsize=7)

    ax = axes[1]
    ax.barh(y, thr_min, color=cols, height=0.62)
    ax.axvline(0.0, color='k', ls='--', lw=1.1, label='throttle lower limit = 0')
    ax.set_yticks(y); ax.set_yticklabels([])
    ax.set_xlabel('min throttle [-]'); ax.set_title('(b) 油门下限')
    ax.legend(fontsize=8, loc='lower left'); ax.grid(alpha=0.3, axis='x')
    for yi, v in zip(y, thr_min):
        ax.text(v - 0.005, yi, '%.4f' % v, va='center', ha='right', fontsize=7)

    ax = axes[2]
    ax.barh(y, tr_min / 1e3, color=cols, height=0.62)
    ax.axvline(0.0, color='k', ls='--', lw=1.1, label='thrust floor = 0 kN')
    ax.set_yticks(y); ax.set_yticklabels([])
    ax.set_xlabel('min thrust [kN]'); ax.set_title('(c) 最小推力')
    ax.legend(fontsize=8, loc='lower left'); ax.grid(alpha=0.3, axis='x')
    for yi, v in zip(y, tr_min / 1e3):
        ax.text(v - 0.15, yi, '%.2f' % v, va='center', ha='right', fontsize=7)

    from matplotlib.patches import Patch
    fig.legend(handles=[Patch(color='#d62728', label='验收 FAIL（%d 例）' % len(fails)),
                        Patch(color='#1f77b4', label='验收 OK（%d 例）' % (len(tags) - len(fails)))],
               loc='lower center', ncol=2, fontsize=9, frameon=False)
    fig.suptitle('A3 扰动矩阵：油门/推力包线越界（红=物理不可行档位）', fontsize=12)
    fig.tight_layout(rect=(0, 0.05, 1, 0.95))
    os.makedirs(FIG, exist_ok=True)
    for ext in ('png', 'pdf'):
        p = os.path.join(FIG, 'A3_throttle.' + ext)
        fig.savefig(p, dpi=170, bbox_inches='tight')
        print('[A3-FIG] wrote %s' % p)
    plt.close(fig)

    # CSV: 每算例的包线极值
    import csv
    p = os.path.join(OUT, 'csv', 'A3_throttle_limits.csv')
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['case', 'throttle_max', 'throttle_min', 'thrust_min_kN', 'verdict', 'failures'])
        for i, t in enumerate(tags):
            c = chk.get(t, {})
            w.writerow([t, '%.6f' % thr_max[i], '%.6f' % thr_min[i], '%.4f' % (tr_min[i] / 1e3),
                        c.get('verdict', 'n/a'), ';'.join(c.get('failures', []))])
    print('[A3-FIG] wrote %s' % p)


if __name__ == '__main__':
    main()