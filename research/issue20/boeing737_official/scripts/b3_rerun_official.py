# -*- coding: utf-8 -*-
"""官方版第二次独立复跑：验证 bit-identical / 容差内一致。产物 official_results_run2.pkl。"""
import io, os, pickle, time
import matplotlib; matplotlib.use('Agg')
HERE = r'D:/RCAIDE/research/boeing737_official'
SRC = os.path.join(HERE, 'Boeing_737_800_official.py')
src = io.open(SRC, encoding='utf-8').read()
prefix = src[:src.index('# BLOCK 19')]
ns = {'__file__': SRC, '__name__': '__main__', '__builtins__': __builtins__}
exec(compile(prefix, SRC, 'exec'), ns)
t0 = time.time()
vehicle = ns['vehicle_setup'](); configs = ns['configs_setup'](vehicle)
analyses = ns['analyses_setup'](configs); mission = ns['mission_setup'](analyses)
missions = ns['missions_setup'](mission)
res = missions.base_mission.evaluate()
wall = time.time() - t0
print('RUN2 WALL %.3f' % wall, flush=True)
pickle.dump(res, open(os.path.join(HERE, 'official_results_run2.pkl'), 'wb'))
print('RUN2 PICKLED', flush=True)
