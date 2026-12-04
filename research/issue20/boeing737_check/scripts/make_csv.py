# -*- coding: utf-8 -*-
"""把 baseline_segments.json 展开成扁平 CSV：逐点全量表 + 逐段摘要表。"""
import json, os, csv
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
d = json.load(open(os.path.join(OUT, 'baseline_segments.json'), encoding='utf-8'))
segs = d['segments']

cols = ['tag','i','t_s','altitude_m','true_airspeed_mps','mach','range_m','mass_kg',
        'cum_fuel_kg','pitch_deg','throttle','aero_drag_N','aero_lift_N','thrust_N']
with open(os.path.join(OUT, 'report_segments_points.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f); w.writerow(cols)
    for s in segs:
        n = len(s['t'])
        for i in range(n):
            def g(k):
                v = s.get(k)
                if v is None: return ''
                try:
                    return v[i]
                except Exception:
                    return ''
            w.writerow([s['tag'], i, g('t'), g('altitude'), g('true_airspeed'), g('mach'),
                        g('range'), g('mass'), g('cum_fuel'), g('pitch'), g('throttle'),
                        g('aero_drag'), g('aero_lift'), g('thrust')])
print('points csv rows =', sum(len(s['t']) for s in segs))

m = json.load(open(os.path.join(OUT, 'report_metrics.json'), encoding='utf-8'))
scols = ['tag','npts','t0','t1','dt','alt0','alt1','v0','v1','m0','m1','dMass',
         'r0','r1','dRange','cumfuel0','cumfuel1','fuel_share','range_share']
with open(os.path.join(OUT, 'report_segments_summary.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f); w.writerow(scols)
    for s in m['segments']:
        w.writerow([s.get(k,'') for k in scols])
print('summary csv rows =', len(m['segments']))

# 总账 + 连续性 + 重量 + 设定 单独一张长表
lines = []
for k, v in m['totals'].items(): lines.append(['totals', k, v, ''])
for k, v in m['design_spec'].items(): lines.append(['design_spec', k, v, ''])
for k, v in m['weight_breakdown_actual'].items(): lines.append(['weight_breakdown_actual', k, v, ''])
for k, v in m['weight_breakdown_set'].items(): lines.append(['weight_breakdown_set', k, v, ''])
for k, v in m['weight_breakdown_dev'].items(): lines.append(['weight_breakdown_dev', k, v, ''])
for k, v in m['units_note'].items(): lines.append(['units_note', k, v, ''])
for c in m['continuity']: lines.append(['continuity', c['boundary'], c['dM'], c['dR']])
with open(os.path.join(OUT, 'report_totals_long.csv'), 'w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f); w.writerow(['group','key','value','extra']); w.writerows(lines)
print('totals csv rows =', len(lines))
