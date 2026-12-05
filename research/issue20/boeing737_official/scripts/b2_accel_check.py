# -*- coding: utf-8 -*-
"""B2: 检查各段 dv/dt 与记录的惯性系加速度 ax 是否自洽（Chebyshev 非均匀网格用二阶差分）。"""
import os, json
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
d = json.load(open(os.path.join(HERE, 'b2_allseg_diag.json')))
rows = []
for S in d['segments']:
    t = np.array(S['time'], float)
    vx = np.array(S['vx'], float)
    ax = np.array(S['ax'], float) if S['ax'] is not None else None
    if ax is None or len(ax) != len(t):
        rows.append({'tag': S['tag'], 'note': 'no ax'}); continue
    # np.gradient with non-uniform spacing (2nd order interior)
    dvdt = np.gradient(vx, t)
    # relative mismatch on interior points
    denom = np.maximum(np.abs(ax), 1e-3)
    rel = np.abs(dvdt - ax) / denom
    rows.append({
        'tag': S['tag'],
        'n': len(t),
        'dt_total': float(t[-1] - t[0]),
        'v_first': float(vx[0]), 'v_last': float(vx[-1]),
        'dv_total': float(vx[-1] - vx[0]),
        'mean_accel_from_dvdt': float((vx[-1] - vx[0]) / (t[-1] - t[0])) if t[-1] != t[0] else None,
        'ax_first': float(ax[0]), 'ax_last': float(ax[-1]),
        'ax_mean': float(np.mean(ax)),
        'dvdt_interior': [float(x) for x in dvdt[1:-1]],
        'ax_interior': [float(x) for x in ax[1:-1]],
        'max_rel_mismatch': float(np.nanmax(rel[1:-1])),
        'median_rel_mismatch': float(np.nanmedian(rel[1:-1])),
        'n_reversals': int(np.sum(np.sign(np.diff(vx)[1:]) != np.sign(np.diff(vx)[:-1]))),
    })
json.dump(rows, open(os.path.join(HERE, 'b2_accel_check.json'), 'w'), indent=1)
print('%-14s %8s %9s %9s %10s %10s %10s' % ('tag','dt','v0','v1','mean_dvdt','ax_mean','max_rel'))
for r in rows:
    if 'note' in r:
        print(r['tag'], r['note']); continue
    print('%-14s %8.2f %9.3f %9.3f %10.4f %10.4f %10.3g' % (
        r['tag'], r['dt_total'], r['v_first'], r['v_last'],
        r['mean_accel_from_dvdt'] or 0, r['ax_mean'], r['max_rel_mismatch']))
print()
L = rows[-1]
print('Landing dvdt_interior', [round(x,3) for x in L['dvdt_interior']])
print('Landing ax_interior  ', [round(x,3) for x in L['ax_interior']])
