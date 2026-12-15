# -*- coding: utf-8 -*-
"""若 run_parallel_arms 因 pause 提前 return 3 未写 parallel_summary，从六臂 JSON 重建同一摘要。"""
import os, io, json, sys
SD = r'D:/RCAIDE/research/fsaf_aircraft_metaopt/scripts'
ROOT = r'D:/RCAIDE/research/fsaf_aircraft_metaopt'
RES = os.path.join(ROOT, 'results'); ADIR = os.path.join(RES, 'arms_fsaf_v4')
sys.path.insert(0, SD)
from arms_core import ARMS
task, B, seed = sys.argv[1], int(sys.argv[2]), 20261213
sp = os.path.join(ADIR, '%s_B%d_s%d_parallel_summary.json' % (task, B, seed))
x0ref = None
xr = os.path.join(RES, 'x0_reference.json')
if os.path.exists(xr): x0ref = json.load(io.open(xr, encoding='utf-8')).get('x0_reference', {}).get(task)
summary = {'task': task, 'B': B, 'seed': seed, 'x0_reference_kg': x0ref, 'parallel': True, 'arms': {}}
for arm in sorted(ARMS):
    p = os.path.join(ADIR, '%s_%s_B%d_s%d.json' % (task, arm, B, seed))
    if not os.path.exists(p): summary['arms'][arm] = {'missing': True}; continue
    s = json.load(io.open(p, encoding='utf-8')); best = s.get('best_objective')
    summary['arms'][arm] = {'name': ARMS[arm]['name'], 'charged': s.get('charged'), 'new_points': s.get('new_points'), 'cache_hits': s.get('cache_hits'), 'internal_mission_calls': s.get('internal_mission_calls'), 'n_feasible': s.get('n_feasible'), 'feasible_rate': s.get('feasible_rate'), 'best_objective': best, 'saving_vs_x0_pct': (100.0*(x0ref-best)/x0ref) if (best and x0ref) else None, 'wall_s': s.get('wall_s'), 'adapt_log': s.get('adapt_log')}
io.open(sp, 'w', encoding='utf-8').write(json.dumps(summary, ensure_ascii=False, indent=1, default=str))
print('wrote', sp, 'arms', sum(1 for a in ARMS if not summary['arms'][a].get('missing')))