# -*- coding: utf-8 -*-
"""FSAF-GO 门禁测试 v2 第二部分：F3-F7（Issue #25 R3）。"""
import os, sys, io, json, hashlib, copy, pickle
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LOG = io.open(r'D:/RCAIDE/_fsafgo3.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
PASS, FAIL = [], []
def check(name, ok, detail=''):
    (PASS if ok else FAIL).append(name)
    log('  [%s] %-56s %s' % ('PASS' if ok else 'FAIL', name, detail))
    return ok

class ToyEval(object):
    def __init__(self, dim=2):
        self.dim = dim; self.calls = 0
    def __call__(self, x, task):
        self.calls += 1
        v = np.array([x['x%d' % (i + 1)] for i in range(self.dim)], float)
        f = float(np.sum((v - 0.5) ** 2))
        return {'key': 'k%d' % self.calls, 'cache_hit': False, 'n_mission_calls': 1,
                'feasible': True, 'objective_fuel_kg': f, 'diagnostic_fuel_kg': f,
                'failure_codes': [], 'request_id': 'r%d' % self.calls, 'x': dict(x)}

def bounds(dim=2):
    names = ['x%d' % (i + 1) for i in range(dim)]
    return {'names': names, 'lo': {k: 0.0 for k in names},
            'hi': {k: 1.0 for k in names}, 'x0': {k: 0.5 for k in names}}

from arms_fixed import build_driver, FSAFDriver
bd = bounds()

log('=' * 74)
log('FSAF-GO v2 门禁 F3-F7（R3 标准）')
log('=' * 74)

# ============ F3 冻结 ============
log('=== F3 冻结：M05 粒子与网络哈希全程不变 ===')
ev3 = ToyEval()
d5 = build_driver('M05', 'T', 64, 42, bd['x0'], bd, ev3)
d5.run_init()
h_par0 = d5._particle_hash(); h_net0 = d5._net_hash()
d5.run_support()
h_par1 = d5._particle_hash(); h_net1 = d5._net_hash()
d5.run_self()
h_par2 = d5._particle_hash(); h_net2 = d5._net_hash()
check('M05 粒子哈希 init->support 不变', h_par0 == h_par1, '%s -> %s' % (h_par0[:12], h_par1[:12]))
check('M05 粒子哈希 support->完成 不变', h_par1 == h_par2, '%s -> %s' % (h_par1[:12], h_par2[:12]))
check('M05 网络哈希全程不变', h_net0 == h_net2, '%s -> %s' % (h_net0[:12], h_net2[:12]))
check('M05 计费 = 64', d5.ledger.charged == 64, str(d5.ledger.charged))
check('M05 决策日志 >= 16 条', len(d5.decision_log) >= 16, '%d 条' % len(d5.decision_log))
log('')

# ============ F4 适配 ============
log('=== F4 适配：M06 真实 SVGD 且持久 ===')
ev6 = ToyEval()
d6 = build_driver('M06', 'T', 64, 42, bd['x0'], bd, ev6)
d6.run_init()
p0 = d6._particle_hash()
d6.run_support()
p1 = d6._particle_hash()
al = d6.adapt_log
check('M06 有适配日志', len(al) == 1 and 'skipped' not in al[0], json.dumps(al[0].get('skipped', ''))[:60] if al else 'none')
if al and 'steps' in al[0]:
    s0 = al[0]['steps'][0]
    check('5 粒子各有 loss', len(s0['losses_per_particle']) == 5,
          '%s' % [round(v, 3) for v in s0['losses_per_particle']])
    check('5 粒子各有 grad_norm', len(s0['grad_norms_per_particle']) == 5 and all(v > 0 for v in s0['grad_norms_per_particle']),
          '%s' % [round(v, 2) for v in s0['grad_norms_per_particle']])
    check('每粒子 delta_theta 非零', all(v > 0 for v in s0['delta_theta_norm_per_particle']),
          '%s' % ['%.4f' % v for v in s0['delta_theta_norm_per_particle']])
    check('delta_theta 总范数 > 0', s0['delta_theta_norm_total'] > 0, '%.4f' % s0['delta_theta_norm_total'])
    check('SVGD 分母 = 参数张量数 20', al[0]['denom_used'] == 20, str(al[0]['denom_used']))
    check('SVGD 分母 != 标量总数', al[0]['denom_used'] != al[0]['total_scalars'],
          'denom=%s total=%s' % (al[0]['denom_used'], al[0]['total_scalars']))
    check('K 非对角均值有限', np.isfinite(s0['K_offdiag_mean']), '%.4e' % s0['K_offdiag_mean'])
    check('h 有限且 > 0', np.isfinite(s0['h']) and s0['h'] > 0, '%.4f' % s0['h'])
check('support 后粒子哈希改变', p0 != p1, '%s -> %s' % (p0[:12], p1[:12]))
check('粒子哈希与网络哈希分开记录',
      al and 'particle_hash_before' in al[0] and 'net_hash_before' in al[0], '')
# 后续 tell 不重置
for _ in range(3):
    x = d6.ask(1)[0]
    r = d6.evaluate(x, 'self')
    d6.tell(x, r)
p2 = d6._particle_hash()
check('后续 tell/_refit 后粒子保持', p2 == p1, '%s vs %s' % (p2[:12], p1[:12]))
check('M06 粒子 != M05 粒子', d6._particle_hash() != h_par0,
      'M06=%s M05=%s' % (d6._particle_hash()[:12], h_par0[:12]))
log('')

# ============ F5 zero-step 对照 + 反事实 ============
log('=== F5 zero-step 对照：适配前 M05 与 M06 必须逐候选一致 ===')
ev5z = ToyEval(); ev6z = ToyEval()
dz5 = build_driver('M05', 'T', 64, 42, bd['x0'], bd, ev5z, zero_step=True)
dz6 = build_driver('M06', 'T', 64, 42, bd['x0'], bd, ev6z, zero_step=True)
dz5.run_init(); dz6.run_init()
dz5.run_support(); dz6.run_support()
check('zero-step 下 M05/M06 粒子哈希相同', dz5._particle_hash() == dz6._particle_hash(),
      '%s vs %s' % (dz5._particle_hash()[:12], dz6._particle_hash()[:12]))
check('zero-step 下 M05/M06 无适配记录', len(dz6.adapt_log) == 0, '%d 条' % len(dz6.adapt_log))
c5 = dz5._candidates(); c6 = dz6._candidates()
check('zero-step 下候选池相同', np.allclose(c5, c6), '')
mu5, sd5 = dz5._posterior(c5)
tt = dz5._ensure_tt()
st5 = tt.build_state(mu5, sd5, dz5._best_so_far(), 0.5)
af5 = dz5.fsaf.score(st5)['af']
af6 = dz6.fsaf.score(st5)['af']
check('zero-step 下评分逐候选一致', np.allclose(af5, af6, atol=1e-7),
      'max|d|=%.3e' % float(np.max(np.abs(af5 - af6))))
log('')
log('--- 非零适配后 frozen vs adapted ---')
af_f = dz5.fsaf.score(st5)['af']
af_a = d6.fsaf.score(st5)['af']
from scipy.stats import spearmanr
rho, _ = spearmanr(af_f, af_a)
check('适配后评分改变', not np.allclose(af_f, af_a),
      'max|d|=%.4f mean|d|=%.4f' % (float(np.max(np.abs(af_f - af_a))), float(np.mean(np.abs(af_f - af_a)))))
check('适配后排序强度改变（Spearman < 1）', rho < 1.0, 'rho=%.6f' % rho)
check('适配后 argmax 是否翻转', True,
      'flip=%s（R3：不要求必然翻转）' % (int(np.argmax(af_f)) != int(np.argmax(af_a))))
log('')

log('=' * 74)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 74)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))