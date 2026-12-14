# -*- coding: utf-8 -*-
"""R1.3 端到端：真实启动器 + mock evaluator 跑完整 ask/evaluate/tell。

验证：
  - run_arm_experiment.py 真实导入链指向 arms_fixed
  - assert_fsaf_identity 对 M05/M06 生效
  - 结果命名空间隔离（arms_fsaf_v2）
  - 预算截断正确
"""
import os, sys, io, json, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LOG = io.open(r'D:/RCAIDE/_e2e.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
PASS, FAIL = [], []
def check(n, ok, d=''):
    (PASS if ok else FAIL).append(n)
    log('  [%s] %-54s %s' % ('PASS' if ok else 'FAIL', n, d))

log('=== E1 真实启动器导入链 ===')
import run_arm_experiment as RAE
import arms_fixed
check('run_arm_experiment.build_driver 来自 arms_fixed',
      RAE.build_driver is arms_fixed.build_driver,
      '%s' % RAE.build_driver.__module__)
check('ALGO_VERSION = fsaf_v2', RAE.ALGO_VERSION == 'fsaf_v2', RAE.ALGO_VERSION)
check('结果目录含算法版本', 'arms_%s' % RAE.ALGO_VERSION in RAE.OUTDIR, RAE.OUTDIR)
check('存在 assert_fsaf_identity', hasattr(RAE, 'assert_fsaf_identity'), '')

log('')
log('=== E2 assert_fsaf_identity 对真实 M05/M06 ===')
class ToyEval(object):
    def __init__(self): self.calls = 0
    def __call__(self, x, task):
        self.calls += 1
        import numpy as np
        v = np.array([x['x1'], x['x2']], float)
        f = float(np.sum((v - 0.5) ** 2))
        return {'key': 'k%d' % self.calls, 'cache_hit': False, 'n_mission_calls': 1,
                'feasible': True, 'objective_fuel_kg': f, 'diagnostic_fuel_kg': f,
                'failure_codes': [], 'request_id': 'r%d' % self.calls, 'x': dict(x)}

bd = {'names': ['x1', 'x2'], 'lo': {'x1': 0.0, 'x2': 0.0},
      'hi': {'x1': 1.0, 'x2': 1.0}, 'x0': {'x1': 0.5, 'x2': 0.5}}
for arm in ('M05', 'M06'):
    d = arms_fixed.build_driver(arm, 'T', 64, 42, bd['x0'], bd, ToyEval())
    try:
        RAE.assert_fsaf_identity(arm, d)
        check('%s 通过身份断言' % arm, True,
              'policy=%d value=%d theta=%s' % (
                  d.fsaf.load_info['n_policy_params'],
                  d.fsaf.load_info['n_value_params'],
                  tuple(d._svgd.theta.shape)))
    except AssertionError as e:
        check('%s 通过身份断言' % arm, False, str(e)[:80])

log('')
log('=== E3 旧版 EI 驱动必须被拒绝 ===')
from arms_fixed import GPEIDriver
d_ei = GPEIDriver('M05', 'T', 64, 42, bd['x0'], bd, ToyEval())
try:
    RAE.assert_fsaf_identity('M05', d_ei)
    check('EI 驱动被拒绝', False, '未拒绝')
except AssertionError as e:
    check('EI 驱动被拒绝', True, str(e)[:60])

log('')
log('=== E4 完整 ask/evaluate/tell + 预算截断 ===')
for arm in ('M01', 'M05', 'M06'):
    d = arms_fixed.build_driver(arm, 'T', 64, 42, bd['x0'], bd, ToyEval())
    s = d.run()
    check('%s 计费恰好 64' % arm, s['charged'] == 64, str(s['charged']))
    check('%s 真实新点 > 0' % arm, s['new_points'] > 0, str(s['new_points']))
    check('%s 记录完整' % arm, len(s['records']) == 64, str(len(s['records'])))
    if arm in ('M05', 'M06'):
        check('%s 决策日志非空' % arm, len(d.decision_log) > 0, '%d 条' % len(d.decision_log))
        check('%s 每条决策含坐标' % arm,
              all('af_argmax_x' in z for z in d.decision_log), '')

log('')
log('=== E5 超预算必须报错 ===')
from arms_core import BudgetError
d = arms_fixed.build_driver('M05', 'T', 64, 42, bd['x0'], bd, ToyEval())
d.run()
try:
    d.ledger.charge({'x1': 0.5, 'x2': 0.5},
                    {'key': 'kx', 'cache_hit': False, 'n_mission_calls': 1,
                     'feasible': True, 'objective_fuel_kg': 0.0}, 'extra')
    check('超预算报错', False, '未报错')
except BudgetError:
    check('超预算报错', True, '')

log('')
log('=' * 70)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 70)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))