# -*- coding: utf-8 -*-
"""A3 汇总：扰动矩阵 -> 敏感性表 + 图 + 可用性裁决。读 out/a3/*.json，不重跑。"""
import os, sys, json, glob, math
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
RES = os.path.join(OUT, 'a3')
FIG = os.path.join(OUT, 'fig')
CSV = os.path.join(OUT, 'csv')

GROUPS = [
    ('payload', 'payload_kg', '载荷 kg', ['payload_10000', 'payload_13500', 'base', 'payload_20000']),
    ('fuel', 'fuel_start_kg', '初始燃油 kg', ['fuel_8000', 'fuel_11000', 'base', 'fuel_19000']),
    ('range', 'range_km', '航程 km', ['range_500', 'range_700', 'base', 'range_1200', 'range_1500']),
    ('alt', 'cruise_alt_m', '巡航高度 m', ['alt_9144', 'base', 'alt_11887']),
    ('mach', 'cruise_mach', '巡航 Mach', ['mach_740', 'mach_760', 'base', 'mach_800']),
    ('climbf', 'climb_factor', '爬升率系数', ['climbf_075', 'base', 'climbf_125']),
]


def load():
    d = {}
    for p in sorted(glob.glob(os.path.join(RES, '*.json'))):
        b = os.path.basename(p)[:-5]
        if b.startswith('_'):
            continue
        try:
            d[b] = json.load(open(p, encoding='utf-8'))
        except Exception:
            pass
    return d


def main():
    os.makedirs(FIG, exist_ok=True); os.makedirs(CSV, exist_ok=True)
    D = load()
    print('[A3-SUM] loaded', len(D), 'cases:', sorted(D.keys()))
    rows = []
    for name in sorted(D):
        s = D[name]['summary']
        rows.append(dict(case=name, payload=s['cfg']['payload_kg'], fuel_start=s['cfg']['fuel_start_kg'],
                         range_km=s['cfg']['range_km'], alt=s['cfg']['cruise_alt_m'], mach=s['cfg']['cruise_mach'],
                         climb_factor=s['cfg']['climb_factor'], m_start=s['m_start'], m_end=s['m_end'],
                         fuel_burn=s['fuel_total_kg'], t_total=s['time_total_s'], range_actual=s['range_km'],
                         converged=s['converged_all'], wall_s=s['wall_s']))
    # CSV
    keys = ['case', 'payload', 'fuel_start', 'range_km', 'alt', 'mach', 'climb_factor',
            'm_start', 'm_end', 'fuel_burn', 't_total', 'range_actual', 'converged', 'wall_s']
    with open(os.path.join(CSV, 'a3_matrix.csv'), 'w', encoding='utf-8-sig') as f:
        f.write(','.join(keys) + '\n')
        for r in rows:
            f.write(','.join(str(r[k]) for k in keys) + '\n')
    # 敏感性 md
    L = ['# A3 扰动矩阵：敏感性结果', '', '## 逐算例总表', '',
         '| 算例 | 载荷 kg | 初始燃油 kg | 航程 km | 巡航高度 m | Mach | 爬升率系数 | 起飞质量 kg | 落地质量 kg | 耗油 kg | 时长 s | 实飞航程 km | 全段收敛 | 墙钟 s |',
         '|---|---|---|---|---|---|---|---|---|---|---|---|---|---|']
    for r in rows:
        L.append('| %s | %.0f | %.0f | %.0f | %.0f | %.3f | %.2f | %.1f | %.1f | %.3f | %.1f | %.4f | %s | %.1f |' % (
            r['case'], r['payload'], r['fuel_start'], r['range_km'], r['alt'], r['mach'], r['climb_factor'],
            r['m_start'], r['m_end'], r['fuel_burn'], r['t_total'], r['range_actual'], r['converged'], r['wall_s']))
    L += ['', '## 分组敏感性（相对 base 的偏离）', '']
    base = D.get('base')
    for gname, key, lbl, order in GROUPS:
        have = [c for c in order if c in D]
        if len(have) < 2:
            continue
        L.append('### %s' % lbl)
        L.append('')
        L.append('| 算例 | %s | 耗油 kg | Δ耗油 kg | Δ耗油 %% | 时长 s | Δ时长 %% | 实飞航程 km |' % lbl)
        L.append('|---|---|---|---|---|---|---|---|')
        b0 = base['summary'] if base else None
        for c in have:
            s = D[c]['summary']
            if b0 is None:
                L.append('| %s | %s | %.3f | - | - | %.1f | - | %.4f |' % (c, s['cfg'][key], s['fuel_total_kg'], s['time_total_s'], s['range_km']))
                continue
            df = s['fuel_total_kg'] - b0['fuel_total_kg']
            dt = s['time_total_s'] - b0['time_total_s']
            L.append('| %s | %s | %.3f | %+.3f | %+.2f%% | %.1f | %+.2f%% | %.4f |' % (
                c, s['cfg'][key], s['fuel_total_kg'], df, 100.0 * df / b0['fuel_total_kg'],
                s['time_total_s'], 100.0 * dt / b0['time_total_s'], s['range_km']))
        L.append('')
    open(os.path.join(OUT, 'a3_sensitivity.md'), 'w', encoding='utf-8').write('\n'.join(L))
    print('[A3-SUM] wrote out/a3_sensitivity.md and out/csv/a3_matrix.csv')

    # 图：6 组敏感性曲线（油耗/时长 双轴归一）
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
    plt.rcParams['axes.unicode_minus'] = False
    fig, axes = plt.subplots(2, 3, figsize=(16.5, 8.6))
    for ax, (gname, key, lbl, order) in zip(axes.ravel(), GROUPS):
        have = [c for c in order if c in D]
        if len(have) < 2:
            ax.set_visible(False)
            continue
        xs = [D[c]['summary']['cfg'][key] for c in have]
        fb = [D[c]['summary']['fuel_total_kg'] for c in have]
        tt = [D[c]['summary']['time_total_s'] / 60.0 for c in have]
        ax.plot(xs, fb, 'o-', color='#d62728', lw=2.0, label='耗油 kg')
        ax.set_xlabel(lbl); ax.set_ylabel('耗油 kg', color='#d62728')
        ax.tick_params(axis='y', labelcolor='#d62728')
        ax2 = ax.twinx()
        ax2.plot(xs, tt, 's--', color='#1f77b4', lw=1.6, label='时长 min')
        ax2.set_ylabel('时长 min', color='#1f77b4')
        ax2.tick_params(axis='y', labelcolor='#1f77b4')
        ax.set_title(lbl); ax.grid(alpha=0.3)
    fig.suptitle('A3 参数敏感性：737-800 空中 500 nmi 任务（RCAIDE-LEADS 1.5.0）', fontsize=13)
    fig.tight_layout()
    for ext in ('png', 'pdf'):
        fig.savefig(os.path.join(FIG, 'A3_sensitivity.' + ext), dpi=170, bbox_inches='tight')
    plt.close(fig)
    print('[A3-SUM] wrote out/fig/A3_sensitivity.png/.pdf')


if __name__ == '__main__':
    main()