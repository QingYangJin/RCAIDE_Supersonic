# -*- coding: utf-8 -*-
"""B1 定位：Weights 分析的覆盖开关 + 预处理前后质量对比。
按官方文档所述 update_takeoff_weight / overwrite_operating_empty_weight / update_fuel_mass 三个开关逐项验证。"""
import os, sys, json
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)

vehicle = ns['vehicle_setup']()
configs = ns['configs_setup'](vehicle)
analyses = ns['analyses_setup'](configs)
base = analyses['base']

print('base analysis attrs:', [a for a in dir(base) if not a.startswith('_')][:40])
for k in ('weights','weights_analysis','analyses'):
    if hasattr(base, k):
        v = getattr(base, k)
        print('  base.%s =' % k, type(v).__name__, (list(v.keys()) if isinstance(v, dict) else ''))
print()
# Weights 对象设置
wt = None
for attr in ('weights','weights_analysis'):
    if hasattr(base, attr) and getattr(base, attr) is not None:
        wt = getattr(base, attr); break
if wt is None and hasattr(base, 'analyses'):
    for x in base.analyses:
        if 'Weight' in type(x).__name__:
            wt = x; break
print('Weights analysis:', type(wt).__name__ if wt else 'NOT FOUND')
if wt is not None:
    print('  settings:', json.dumps({k: str(v) for k, v in vars(wt).items() if not isinstance(v, (dict, list))}, indent=1)[:1500])
    print('  dir:', [a for a in dir(wt) if not a.startswith('_')])
