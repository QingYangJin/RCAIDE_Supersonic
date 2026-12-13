# -*- coding: utf-8 -*-
"""重算 x0 基准（下降率冻结 6.0/6.0/4.0 后），写入 results/x0_reference.json。

D01/D02/F01 三个任务各跑一次，作为后续所有报告的基准引用，
避免在报告脚本中硬编码基准值。
"""
import os, sys, io, json
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
sys.path.insert(0, HERE)
import g2_evaluator as G
os.chdir(G.WORK)

LOG = io.open(r'D:/RCAIDE/_x0ref.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()

log('MODEL_VERSION = %s' % G.MODEL_VERSION)
log('descent_rates = %s' % (G.FROZEN['descent_rates'],))
log('enable_native_cg = %s' % G.FROZEN.get('enable_native_cg'))
log('')

ref = {}
detail = {}
for name in ('D01', 'D02', 'F01'):
    r = G.evaluate_aircraft(G.X0, G.TASK_MATRIX[name], use_cache=True, verbose=True)
    s = r.get('summary') or {}
    ref[name] = r.get('objective_fuel_kg')
    detail[name] = {
        'objective_fuel_kg': r.get('objective_fuel_kg'),
        'diagnostic_fuel_kg': r.get('diagnostic_fuel_kg'),
        'feasible': r.get('feasible'),
        'failure_codes': r.get('failure_codes'),
        'cruise_range_km': s.get('cruise_range_km'),
        'total_air_range_km': s.get('total_air_range_km'),
        'OEW': (s.get('structural') or {}).get('OEW'),
        'max_fuel_kg': (s.get('tank') or {}).get('max_fuel_kg'),
        'cg_travel': s.get('cg_travel'),
        'descent_thrust_min': [z['thrust_min'] for z in s.get('segments', [])
                               if z['tag'].startswith('descent')],
        'descent_throttle_min': [z['throttle_min'] for z in s.get('segments', [])
                                 if z['tag'].startswith('descent')],
    }
    log('%-4s obj=%s feasible=%s codes=%s' % (
        name, r.get('objective_fuel_kg'), r.get('feasible'),
        r.get('failure_codes') or '无'))
    log('     descent Tmin=%s' % detail[name]['descent_thrust_min'])
    log('     descent thr_min=%s' % detail[name]['descent_throttle_min'])

out = {'model_version': G.MODEL_VERSION,
       'descent_rates': list(G.FROZEN['descent_rates']),
       'x0_reference': ref,
       'detail': detail}
p = os.path.join(RES, 'x0_reference.json')
io.open(p, 'w', encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1, default=str))
log('')
log('[OK] %s' % p)
log('x0_reference = %s' % json.dumps(ref, ensure_ascii=False))
LOG.close(); print('done')
