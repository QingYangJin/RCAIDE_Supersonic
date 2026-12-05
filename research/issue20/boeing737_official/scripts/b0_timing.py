# -*- coding: utf-8 -*-
"""B0-timing: 分段计时，弄清 official 版 678.955 s 花在哪，以及和 notebook 显示的 4 s 是什么关系。
cwd 必须是 run/VnV/Vehicles（翼型相对路径）。"""
import io, os, sys, time, json, pickle
import matplotlib
matplotlib.use('Agg')

HERE = r'D:/RCAIDE/research/boeing737_official'
SRC = os.path.join(HERE, 'Boeing_737_800_official.py')
src = io.open(SRC, encoding='utf-8').read()
prefix = src[:src.index('# BLOCK 19')]
ns = {'__file__': SRC, '__name__': '__main__', '__builtins__': __builtins__}
exec(compile(prefix, SRC, 'exec'), ns)

T = {}
t0 = time.time()

t = time.time(); vehicle = ns['vehicle_setup'](); T['vehicle_setup'] = time.time() - t
t = time.time(); configs = ns['configs_setup'](vehicle); T['configs_setup'] = time.time() - t
t = time.time(); analyses = ns['analyses_setup'](configs); T['analyses_setup'] = time.time() - t
t = time.time(); mission = ns['mission_setup'](analyses); T['mission_setup'] = time.time() - t
t = time.time(); missions = ns['missions_setup'](mission); T['missions_setup'] = time.time() - t

bm = missions.base_mission
print('segments:', len(list(bm.segments)))
t = time.time(); results = bm.evaluate(); T['evaluate_total'] = time.time() - t
T['total'] = time.time() - t0

print(json.dumps(T, indent=1))
json.dump(T, open(os.path.join(HERE, 'b0_timing.json'), 'w'), indent=1)
print('OK')
