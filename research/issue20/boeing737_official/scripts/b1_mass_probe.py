# -*- coding: utf-8 -*-
"""B1 质量账探测：分时点打印质量，定位 Weights 分析对 OEW/Fuel 的覆盖。"""
import os, sys, json, inspect
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)
print('[ok] setup functions loaded')

def mp(v, tag):
    m = v.mass_properties
    def g(a, d=np.nan):
        try:
            x = getattr(m, a)
            return float(x) if x is not None else d
        except Exception:
            return d
    out = dict(tag=tag, max_takeoff=g('max_takeoff'), takeoff=g('takeoff'),
               operating_empty=g('operating_empty'), max_fuel=g('max_fuel'),
               max_zero_fuel=g('max_zero_fuel'), fuel=g('fuel'), payload=g('payload'),
               cargo=g('cargo'))
    print('  %-24s MTOW=%9.2f TO=%9.2f OEW=%9.2f Fuel=%9.2f Payload=%9.2f ZFW=%9.2f maxFuel=%9.2f cargo=%9.2f'
          % (tag, out['max_takeoff'], out['takeoff'], out['operating_empty'], out['fuel'],
             out['payload'], out['max_zero_fuel'], out['max_fuel'], out['cargo']))
    return out

def tanks(v):
    out = []
    try:
        for bname, bus in v.networks.fuel.busses.items():
            for fl in (getattr(bus, 'fuel_lines', None) or []):
                for t in (getattr(fl, 'fuel_tanks', None) or []):
                    out.append((bname, getattr(t, 'tag', '?'), float(t.fuel.mass_properties.mass),
                                float(getattr(t, 'internal_volume', np.nan))))
    except Exception as e:
        print('  [tank probe error]', repr(e))
    return out

print('=' * 118)
print('阶段 A: vehicle_setup() 返回后')
print('=' * 118)
vehicle = ns['vehicle_setup']()
A = mp(vehicle, 'after vehicle_setup')
tA = tanks(vehicle); print('  tanks:', [(a,b,round(c,2),round(d,2)) for a,b,c,d in tA])

print()
print('=' * 118)
print('阶段 B: configs_setup + analyses_setup 后')
print('=' * 118)
configs = ns['configs_setup'](vehicle)
analyses = ns['analyses_setup'](configs)
B = mp(vehicle, 'after analyses_setup')
print('  configs:', list(configs.keys()))
print('  analyses type:', type(analyses).__name__, 'keys:', list(analyses.keys()))

# 探查单个 config 的 base analysis 链
an0 = analyses['base'] if 'base' in analyses else analyses[list(analyses.keys())[0]]
print('  base analysis object:', type(an0).__name__)
if hasattr(an0, 'analyses'):
    print('  chain:', [type(x).__name__ for x in an0.analyses])

print()
print('=' * 118)
print('阶段 C: 直接调用 Weights 分析 evaluate()')
print('=' * 118)
wt = None
if hasattr(an0, 'analyses'):
    for x in an0.analyses:
        if 'Weight' in type(x).__name__:
            wt = x; break
print('  weights analysis:', type(wt).__name__ if wt else None)
if wt is not None:
    print('  wt attrs:', [a for a in dir(wt) if not a.startswith('_')][:30])
    for meth in ('evaluate', '__call__', 'run'):
        if hasattr(wt, meth):
            print('  has', meth)
    try:
        r = wt.evaluate(vehicle) if hasattr(wt, 'evaluate') else wt(vehicle)
        print('  evaluate returned:', type(r))
    except Exception as e:
        print('  evaluate failed:', repr(e))
        try:
            r = wt(vehicle)
            print('  __call__ returned:', type(r))
        except Exception as e2:
            print('  __call__ failed:', repr(e2))
    C = mp(vehicle, 'after Weights.evaluate')
    tC = tanks(vehicle); print('  tanks:', [(a,b,round(c,2)) for a,b,c,d in tC])
json.dump(dict(A=A, B=B), open(os.path.join(HERE, 'b1_stage.json'), 'w'), indent=1, default=float)
