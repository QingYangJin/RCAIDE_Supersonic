# -*- coding: utf-8 -*-
"""B3: 官方版物理有效小扰动实验（distance / cargo / max_takeoff）。"""
import io, os, json, time
import matplotlib; matplotlib.use('Agg')
import numpy as np
HERE = r'D:/RCAIDE/research/boeing737_official'
SRC = os.path.join(HERE, 'Boeing_737_800_official.py')
src = io.open(SRC, encoding='utf-8').read()
ns = {'__file__': SRC, '__name__': '__main__', '__builtins__': __builtins__}
exec(compile(src[:src.index('# BLOCK 19')], SRC, 'exec'), ns)
import RCAIDE

def build():
    v = ns['vehicle_setup'](); c = ns['configs_setup'](v)
    a = ns['analyses_setup'](c); m = ns['mission_setup'](a)
    return v, c, a, m

def totals(res):
    segs = list(res.segments.items())
    c0 = segs[0][1].state.conditions
    cN = segs[-1][1].state.conditions
    m0 = float(np.asarray(c0.weights.vehicle.mass)[0,0])
    mN = float(np.asarray(cN.weights.vehicle.mass)[-1,0])
    tN = float(np.asarray(cN.frames.inertial.time)[-1,0])
    rN = float(np.asarray(cN.frames.inertial.aircraft_range)[-1,0])
    per = []
    for tag, s in segs:
        c = s.state.conditions
        mm = np.asarray(c.weights.vehicle.mass).ravel()
        tt = np.asarray(c.frames.inertial.time).ravel()
        rr = np.asarray(c.frames.inertial.aircraft_range).ravel()
        per.append({'tag': tag, 'dt': float(tt[-1]-tt[0]), 'dist_km': float(rr[-1]-rr[0])/1000.0,
                    'fuel_kg': float(mm[0]-mm[-1]), 'mass_end': float(mm[-1])})
    return {'mass_start': m0, 'mass_end': mN, 'fuel_burn': m0-mN,
            'range_km': rN/1000.0, 'time_s': tN, 'per_seg': per}

cases = [
    ('base', {}),
    ('distance_900nmi', {'cruise_distance_nmi': 900.0}),
    ('cargo_11000kg', {'cargo': 11000.0}),
    ('mtow_minus_1pct', {'max_takeoff_kg': 78225.642}),
]
rows = []
done = []
op = os.path.join(HERE, 'b3_perturb_official.jsonl')
if os.path.exists(op):
    for line in io.open(op, encoding='utf-8'):
        line = line.strip()
        if line:
            done.append(json.loads(line)['case'])
print('already done:', done, flush=True)
for name, mods in cases:
    if name in done:
        continue
    t0 = time.time()
    v, c, a, m = build()
    if 'cruise_distance_nmi' in mods:
        m.segments['cruise'].distance = mods['cruise_distance_nmi'] * RCAIDE.Framework.Core.Units.nmi
    if 'cargo' in mods:
        v.mass_properties.cargo = mods['cargo'] * RCAIDE.Framework.Core.Units.kilogram
    if 'max_takeoff_kg' in mods:
        v.mass_properties.max_takeoff = mods['max_takeoff_kg'] * RCAIDE.Framework.Core.Units.kilogram
        v.mass_properties.takeoff = mods['max_takeoff_kg'] * RCAIDE.Framework.Core.Units.kilogram
    missions = ns['missions_setup'](m)
    res = missions.base_mission.evaluate()
    T = totals(res)
    T['case'] = name; T['mods'] = mods; T['wall_s'] = time.time()-t0
    with io.open(op, 'a', encoding='utf-8') as f:
        f.write(json.dumps(T, ensure_ascii=False) + '\n')
    print('CASE %s wall=%.1f mass %.3f->%.3f fuel %.3f range %.3f time %.1f' % (
        name, T['wall_s'], T['mass_start'], T['mass_end'], T['fuel_burn'], T['range_km'], T['time_s']), flush=True)
print('ALL DONE', flush=True)
