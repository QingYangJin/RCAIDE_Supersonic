# -*- coding: utf-8 -*-
"""探测官方 mission 结构，为 Landing 修复对照实验做准备。"""
import os, sys, io, json
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(os.path.join(HERE, 'run', 'VnV', 'Vehicles'))

import matplotlib
matplotlib.use('Agg')

# 阻断官方脚本主流程：只 exec 到 BLOCK 19 之前
src = io.open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
prefix = src[:cut]
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'offmod', '__builtins__': __builtins__}
exec(compile(prefix, 'offprefix', 'exec'), ns)
print('exec prefix ok; funcs:', [k for k in ('vehicle_setup','configs_setup','analyses_setup','mission_setup','missions_setup') if k in ns])

vehicle = ns['vehicle_setup']()
configs = ns['configs_setup'](vehicle)
analyses = ns['analyses_setup'](configs)
mission = ns['mission_setup'](analyses)
missions = ns['missions_setup'](mission)
bm = missions.base_mission
print('mission type', type(bm))
print('has segments?', hasattr(bm, 'segments'), type(getattr(bm, 'segments', None)))
segs = list(bm.segments)
print('n segs', len(segs), [s.tag for s in segs])
infoseg = segs[-1]
print('last seg type', type(infoseg))
print('attrs with append/insert/pop:', [a for a in dir(bm) if 'seg' in a.lower() or a in ('append_segment','insert_segment')])
# Process 对象是否可迭代/可调用
p = bm.segments
print('segments class', type(p), 'mro', [c.__name__ for c in type(p).__mro__][:5])
print('has __len__', hasattr(p,'__len__'), 'has append', hasattr(p,'append'), 'has delitem', hasattr(p,'__delitem__'))
