# -*- coding: utf-8 -*-
"""官网版 737 结果全量提取 + 总账核算（对应 B0/B1 验收项）。"""
import pickle, json, os
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
res = pickle.load(open(os.path.join(HERE, 'official_results.pkl'), 'rb'))

def arr(x):
    try:
        return np.asarray(x, dtype=float).ravel().tolist()
    except Exception:
        return None

segs_out = []
tot = dict(fuel_kg=0.0, range_km=0.0, time_s=0.0)
for i, seg in enumerate(res.segments):
    c = seg.conditions
    ws = c['weights']['vehicle']
    fs = c['freestream']
    ine = c['frames']['inertial']
    en = c['energy']
    unk = seg.state.unknowns
    mass = arr(ws['mass'])
    mrate = arr(ws['mass_rate'])
    tvec = arr(ine['time'])
    rng = arr(ine['aircraft_range'])
    alt = arr(fs['altitude'])
    vt = arr(fs['velocity'])
    mach = arr(fs['mach_number'])
    fc = arr(en['fuel_consumption'])
    cfc = arr(en['cumulative_fuel_consumption'])
    thrust = arr(en['thrust_force_vector'])
    # fuel burn this segment
    fuel_seg = (mass[0] - mass[-1]) if mass else 0.0
    rng_seg = (rng[-1] - rng[0]) / 1000.0 if rng else 0.0
    t_seg = (tvec[-1] - tvec[0]) if tvec else 0.0
    tot['fuel_kg'] += fuel_seg
    tot['range_km'] += rng_seg
    tot['time_s'] += t_seg
    segs_out.append(dict(
        index=i, tag=str(seg.tag),
        n=len(mass) if mass else 0,
        mass=mass, mass_rate=mrate,
        time=tvec, range_km=[x/1000.0 for x in rng] if rng else None,
        altitude=alt, true_airspeed=vt, mach=mach,
        fuel_consumption=fc, cum_fuel=cfc,
        thrust=thrust,
        elapsed_time=arr(unk.get('elapsed_time')),
        ground_velocity=arr(unk.get('ground_velocity')),
        fuel_seg_kg=fuel_seg, range_seg_km=rng_seg, time_seg_s=t_seg,
    ))

out = dict(
    source='RCAIDE-LEADS 1.5.0 wheel, official docs notebook 737 tutorial, verbatim run',
    env=dict(python='3.11.15', rcaide='1.5.0',
             path='D:/RCAIDE/research/boeing737_official/env_off/Lib/site-packages/RCAIDE/__init__.py'),
    wall_s=678.955,
    n_segments=len(segs_out),
    totals=dict(
        fuel_burn_kg=tot['fuel_kg'],
        range_km=tot['range_km'],
        time_s=tot['time_s'],
        mass_start_kg=segs_out[0]['mass'][0] if segs_out[0]['mass'] else None,
        mass_end_kg=segs_out[-1]['mass'][-1] if segs_out[-1]['mass'] else None,
    ),
    segments=segs_out,
)
json.dump(out, open(os.path.join(HERE, 'official_segments.json'), 'w'), indent=1, ensure_ascii=False)
print('n_seg', len(segs_out))
print('totals', json.dumps(out['totals'], indent=1))
print()
print('%-12s %8s %10s %10s %10s %10s' % ('tag', 'n', 'fuel_kg', 'range_km', 'time_s', 'mass_end'))
for r in segs_out:
    print('%-12s %8d %10.2f %10.2f %10.1f %10.2f' % (r['tag'], r['n'], r['fuel_seg_kg'], r['range_seg_km'], r['time_seg_s'], r['mass'][-1]))
