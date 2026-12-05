# -*- coding: utf-8 -*-
"""B3-0b: 用 baseline_full.json（含 mass_rate）做 repo 侧真实燃油独立积分。
fuel_consumption 字段 = 累积油耗（与 cum_fuel 全等），不是瞬时流量；
必须用 weights.vehicle.mass_rate (kg/s) 对时间积分。"""
import json, os
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
trapz = getattr(np, 'trapezoid', None) or np.trapz

def load_repo():
    d = json.load(open(os.path.join(HERE, '..', 'boeing737_check', 'out', 'baseline_full.json'), encoding='utf-8'))
    out = []
    for s in d['segments']:
        out.append(dict(tag=s['tag'],
                        t=np.array(s['t'], float),
                        mass=np.array(s['mass'], float),
                        fc=np.array(s['fuel_consumption'], float).ravel(),
                        cum=np.array(s['cum_fuel'], float).ravel(),
                        mr=np.array(s['mass_rate'], float).ravel() if s.get('mass_rate') is not None else None))
    return out

def load_offi():
    d = json.load(open(os.path.join(HERE, 'official_segments.json'), encoding='utf-8'))
    out = []
    for s in d['segments']:
        out.append(dict(tag=s['tag'],
                        t=np.array(s['time'], float),
                        mass=np.array(s['mass'], float),
                        fc=np.array(s['fuel_consumption'], float).ravel(),
                        cum=np.array(s['cum_fuel'], float).ravel(),
                        mr=np.array(s['mass_rate'], float).ravel() if s.get('mass_rate') is not None else None))
    return out

def check(segs, name):
    print('=' * 84)
    print(name)
    print(f"{'tag':22s} {'dmass':>11s} {'int_mr':>11s} {'rel_err':>11s} {'fc==cum':>8s} {'mr_mean':>10s}")
    tot_dm = tot_I = 0.0
    rows = []
    for s in segs:
        dm = float(s['mass'][0] - s['mass'][-1])
        mr, t = s['mr'], s['t']
        if mr is not None and len(mr) == len(t):
            I = float(trapz(mr, t))
        else:
            I = float('nan')
        fc_is_cum = bool(np.allclose(s['fc'], s['cum'])) if len(s['fc']) == len(s['cum']) else False
        rel = (I - dm) / dm if dm else float('nan')
        tot_dm += dm
        tot_I += I
        rows.append(dict(tag=s['tag'], dmass=dm, integral_mass_rate=I,
                         rel=rel, fc_equals_cum=fc_is_cum, mr_mean=float(np.mean(mr)) if mr is not None else None))
        print(f"{s['tag']:22s} {dm:11.4f} {I:11.4f} {rel:11.3e} {str(fc_is_cum):>8s} {np.mean(mr) if mr is not None else float('nan'):10.5f}")
    tot_rel = (tot_I - tot_dm) / tot_dm if tot_dm else float('nan')
    print(f"{'TOTAL':22s} {tot_dm:11.4f} {tot_I:11.4f} {tot_rel:11.3e}")
    return dict(rows=rows, total_dmass=tot_dm, total_integral=tot_I, total_rel=tot_rel)

rr = check(load_repo(), 'repo (D:/Anaconda/envs/RCAIDE, RCAIDE 1.5.0)')
oo = check(load_offi(), 'official (env_off + rcaide-leads 1.5.0 wheel)')
json.dump(dict(repo=rr, official=oo),
          open(os.path.join(HERE, 'b3_fuel_integral2.json'), 'w'), indent=1, ensure_ascii=False)
print('\nwritten b3_fuel_integral2.json')
