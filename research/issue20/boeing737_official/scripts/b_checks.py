# -*- coding: utf-8 -*-
"""B1/B2 程序化核验：对 ①仓库版(本地RCAIDE 1.5.0) ②官网版(独立env官方wheel) 两套结果做同一组断言与病态诊断。
输出 b_checks.json + 控制台表格。所有结论均来自数据，不预设立场。"""
import json, os, math
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, '..', 'boeing737_check', 'out', 'baseline_segments.json')
OFFI = os.path.join(HERE, 'official_segments.json')

def load_repo():
    d = json.load(open(REPO, encoding='utf-8'))
    segs = []
    for s in d['segments']:
        segs.append(dict(tag=s['tag'],
                         t=np.array(s['t'], float), alt=np.array(s['altitude'], float),
                         vt=np.array(s['true_airspeed'], float), mach=np.array(s['mach'], float),
                         rng=np.array(s['range'], float) / 1000.0, mass=np.array(s['mass'], float),
                         fc=np.array(s['fuel_consumption'], float),
                         cum=np.array(s['cum_fuel'], float),
                         thrust=np.array(s['thrust'], float) if s.get('thrust') else None))
    return dict(name='repo', wall_s=d['summary'].get('wall_s'), segments=segs)

def load_official():
    d = json.load(open(OFFI, encoding='utf-8'))
    segs = []
    for s in d['segments']:
        segs.append(dict(tag=s['tag'],
                         t=np.array(s['time'], float), alt=np.array(s['altitude'], float),
                         vt=np.array(s['true_airspeed'], float), mach=np.array(s['mach'], float),
                         rng=np.array(s['range_km'], float), mass=np.array(s['mass'], float),
                         fc=np.array(s['fuel_consumption'], float) if s.get('fuel_consumption') else None,
                         cum=np.array(s['cum_fuel'], float) if s.get('cum_fuel') else None,
                         thrust=None,
                         gv=np.array(s['ground_velocity'], float) if s.get('ground_velocity') else None))
    return dict(name='official', wall_s=d.get('wall_s'), segments=segs)

def analyse(ds):
    segs = ds['segments']
    out = dict(name=ds['name'], wall_s=ds['wall_s'], n_segments=len(segs), checks={}, per_seg=[])
    m0 = float(segs[0]['mass'][0]); mN = float(segs[-1]['mass'][-1])
    fuel = sum(float(s['mass'][0] - s['mass'][-1]) for s in segs)
    rng = sum(float(s['rng'][-1] - s['rng'][0]) for s in segs)
    tsum = sum(float(s['t'][-1] - s['t'][0]) for s in segs)
    out['totals'] = dict(mass_start=m0, mass_end=mN, fuel_burn=fuel, range=rng, time=tsum,
                        mass_drop=m0 - mN)
    # 质量守恒：起末差 vs 逐段累加
    out['checks']['mass_chain_closure_kg'] = (m0 - mN) - fuel
    # 燃油独立积分：fc 积分 vs 质量差
    int_err = []
    for s in segs:
        if s.get('fc') is None:
            int_err.append(None); continue
        t = s['t']; fc = s['fc']
        if len(t) != len(fc):
            int_err.append(None); continue
        I = float(np.trapezoid(fc, t)) if hasattr(np, 'trapezoid') else float(np.trapz(fc, t))
        dm = float(s['mass'][0] - s['mass'][-1])
        int_err.append(dict(tag=s['tag'], integral=I, mass_drop=dm, rel=(I - dm) / dm if dm else None))
    out['fuel_integral_check'] = int_err
    # 逐段
    for s in segs:
        rec = dict(tag=s['tag'], n=len(s['mass']),
                   t0=float(s['t'][0]), t1=float(s['t'][-1]),
                   dt=float(s['t'][-1] - s['t'][0]),
                   alt0=float(s['alt'][0]), alt1=float(s['alt'][-1]),
                   vt0=float(s['vt'][0]), vt1=float(s['vt'][-1]),
                   rng=float(s['rng'][-1] - s['rng'][0]),
                   fuel=float(s['mass'][0] - s['mass'][-1]),
                   mass0=float(s['mass'][0]), mass1=float(s['mass'][-1]))
        rec['bad_t'] = bool(np.any(~np.isfinite(s['t'])))
        rec['bad_mass'] = bool(np.any(~np.isfinite(s['mass'])))
        rec['dt_negative'] = bool(rec['dt'] < 0)
        out['per_seg'].append(rec)
    # Landing 病态诊断
    land = [s for s in segs if s['tag'].lower().startswith('landing')]
    if land:
        L = land[0]
        v = L['gv'] if L.get('gv') is not None else L['vt']
        dv = np.diff(v)
        sign_changes = int(np.sum(np.sign(dv[:-1]) * np.sign(dv[1:]) < 0))
        out['landing'] = dict(
            tag=L['tag'], dt=float(L['t'][-1] - L['t'][0]),
            dist=float(L['rng'][-1] - L['rng'][0]), fuel=float(L['mass'][0] - L['mass'][-1]),
            v0=float(v[0]), v1=float(v[-1]),
            v_min=float(np.min(v)), v_max=float(np.max(v)),
            n_reversals=sign_changes,
            ideal_decel_s=(float(v[0]) / (0.4 * 9.80665)) if v[0] > 0 else None,
            ideal_roll_m=(float(v[0]) ** 2 / (2 * 0.4 * 9.80665)) if v[0] > 0 else None,
        )
    # 段间连续性
    cont = []
    for a, b in zip(segs, segs[1:]):
        cont.append(dict(pair='%s->%s' % (a['tag'], b['tag']),
                         dm=float(b['mass'][0] - a['mass'][-1]),
                         dalt=float(b['alt'][0] - a['alt'][-1]),
                         dvt=float(b['vt'][0] - a['vt'][-1]),
                         dt=float(b['t'][0] - a['t'][-1])))
    out['continuity'] = cont
    return out

res = dict(repo=analyse(load_repo()), official=analyse(load_official()))
json.dump(res, open(os.path.join(HERE, 'b_checks.json'), 'w'), indent=1, ensure_ascii=False, default=float)

for k in ('repo', 'official'):
    r = res[k]
    print('=' * 70)
    print(k.upper(), 'wall_s=', r['wall_s'], 'n_segments=', r['n_segments'])
    print('totals:', json.dumps(r['totals'], indent=1, default=float))
    print('mass_chain_closure_kg =', r['checks']['mass_chain_closure_kg'])
    print('%-14s %6s %9s %9s %9s %9s' % ('tag', 'n', 'dt_s', 'dist_km', 'fuel_kg', 'mass_end'))
    for s in r['per_seg']:
        print('%-14s %6d %9.1f %9.2f %9.1f %9.1f' % (s['tag'], s['n'], s['dt'], s['rng'], s['fuel'], s['mass1']))
    if 'landing' in r:
        print('LANDING:', json.dumps(r['landing'], indent=1, default=float))
    print('continuity:')
    for c in r['continuity']:
        print('  %-32s dm=%9.3f dalt=%8.2f dvt=%8.3f dt=%9.2f' % (c['pair'], c['dm'], c['dalt'], c['dvt'], c['dt']))
