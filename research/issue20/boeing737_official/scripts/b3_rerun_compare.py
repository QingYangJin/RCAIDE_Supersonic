# -*- coding: utf-8 -*-
"""B3: 官方版两次独立整跑一致性对比。"""
import io, pickle, json
import numpy as np
HERE = r'D:/RCAIDE/research/boeing737_official'
def load(p):
    return pickle.load(open(p,'rb'))
r1 = load(HERE + '/official_results.pkl')
r2 = load(HERE + '/official_results_run2.pkl')
def get(seg, path):
    c = seg.state.conditions
    return c
out = {'n1': len(list(r1.segments.items())), 'n2': len(list(r2.segments.items())), 'per_seg': [], 'max_abs': {}}
keys = {'mass':'weights.vehicle.mass', 'time':'frames.inertial.time', 'range':'frames.inertial.aircraft_range',
        'alt':'freestream.altitude', 'vel':'freestream.velocity', 'mach':'freestream.mach_number',
        'mass_rate':'weights.vehicle.mass_rate', 'fuel_cons':'energy.fuel_consumption',
        'cum_fuel':'energy.cumulative_fuel_consumption'}
def navigate(c, dotted):
    cur = c
    for part in dotted.split('.'):
        cur = cur[part]
    return cur
s1 = list(r1.segments.items()); s2 = list(r2.segments.items())
worst = 0.0
for (t1, a), (t2, b) in zip(s1, s2):
    row = {'tag': t1, 'same_tag': t1 == t2}
    for name, path in keys.items():
        try:
            v1 = np.asarray(navigate(a.state.conditions, path), dtype=float).ravel()
            v2 = np.asarray(navigate(b.state.conditions, path), dtype=float).ravel()
            if v1.shape != v2.shape:
                row[name] = 'SHAPE %s vs %s' % (v1.shape, v2.shape); continue
            d = float(np.max(np.abs(v1 - v2))) if v1.size else 0.0
            rel = d / max(1e-30, float(np.max(np.abs(v1)))) if v1.size else 0.0
            row[name] = {'abs': d, 'rel': rel}
            worst = max(worst, rel)
        except Exception as e:
            row[name] = 'ERR %s' % e
    out['per_seg'].append(row)
out['max_rel_all'] = worst
json.dump(out, io.open(HERE + '/b3_rerun_compare.json','w',encoding='utf-8'), ensure_ascii=False, indent=1)
print('worst rel =', worst)
for row in out['per_seg']:
    print(row['tag'], {k: (v['rel'] if isinstance(v,dict) else v) for k,v in row.items() if k not in ('tag','same_tag')})
