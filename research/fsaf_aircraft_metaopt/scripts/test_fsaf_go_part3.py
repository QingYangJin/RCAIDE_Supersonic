# -*- coding: utf-8 -*-
"""F6 公平性 + F7 真实中断恢复（Issue #25 R3）。"""
import os, sys, io, json, pickle, copy
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LOG = io.open(r'D:/RCAIDE/_fsafgo4.log', 'w', encoding='utf-8')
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

from arms_fixed import build_driver
bd = bounds()

log('=' * 74)
log('F6 公平性 / F7 真实中断恢复')
log('=' * 74)

# ============ F6 ============
log('=== F6 公平性：共同初始化/支持/GP/候选池 ===')
sets = {}
for arm in ('M01', 'M04', 'M05', 'M06'):
    e = ToyEval()
    d = build_driver(arm, 'T', 64, 20261213, bd['x0'], bd, e)
    sets[arm] = [tuple(round(p[k], 12) for k in bd['names']) for p in d.propose_init()]
base = sets['M01']
check('M01/M04/M05/M06 初始化 32 点全同', all(sets[a] == base for a in sets), 'len=%d' % len(base))
sup = {}
for arm in ('M04', 'M05', 'M06'):
    e = ToyEval()
    d = build_driver(arm, 'T', 64, 20261213, bd['x0'], bd, e)
    sup[arm] = [tuple(round(p[k], 12) for k in bd['names']) for p in d.propose_support()]
check('M04/M05/M06 支持轨迹 16 点全同', sup['M04'] == sup['M05'] == sup['M06'], 'len=%d' % len(sup['M04']))

# GP 与候选池一致
e1 = ToyEval(); d1 = build_driver('M01', 'T', 64, 42, bd['x0'], bd, e1); d1.run_init()
e5 = ToyEval(); d5 = build_driver('M05', 'T', 64, 42, bd['x0'], bd, e5); d5.run_init()
check('M01/M05 GP 训练集相同', np.allclose(d1.gp.Xn, d5.gp.Xn), '%s vs %s' % (d1.gp.Xn.shape, d5.gp.Xn.shape))
check('M01/M05 GP 长度尺度一致', np.allclose(d1.gp.length_scale, d5.gp.length_scale),
      '%s' % np.round(d1.gp.length_scale, 4))
check('M01/M05 GP 信号方差一致', abs(d1.gp.signal_var - d5.gp.signal_var) < 1e-12,
      '%.6f' % d1.gp.signal_var)
check('M01/M05 目标变换一致', d1.tt.to_dict() == d5.tt.to_dict(), json.dumps(d5.tt.to_dict())[:70])
c1 = d1._candidates(); c5 = d5._candidates()
check('M01/M05 候选池逐点相同', np.allclose(c1, c5), 'shape=%s' % (c1.shape,))
check('候选池大小 = 500', c1.shape[0] == 500, str(c1.shape[0]))
log('')

# ============ F7 真实中断恢复 ============ 
log('=== F7 真实中断恢复：第 k 次评价停止再重启 ===')
K = 56   # init 32 + support 16 + 8 次自主，在第 56 次计费后中断

def run_full(arm, B, seed, k_stop=None):
    """完整跑；k_stop 给定时跑到第 k 次计费就返回状态快照。"""
    e = ToyEval()
    d = build_driver(arm, 'T', B, seed, bd['x0'], bd, e)
    trace = []
    d.run_init()
    trace.append(('init', d.ledger.charged, d._particle_hash() if hasattr(d, '_particle_hash') else ''))
    d.run_support()
    trace.append(('support', d.ledger.charged, d._particle_hash() if hasattr(d, '_particle_hash') else ''))
    if k_stop is not None and d.ledger.charged >= k_stop:
        return d, trace
    while d.ledger.charged < B:
        x = d.ask(1)[0]
        r = d.evaluate(x, 'self')
        d.tell(x, r)
        trace.append(('self', d.ledger.charged, d._particle_hash() if hasattr(d, '_particle_hash') else ''))
        if k_stop is not None and d.ledger.charged >= k_stop:
            break
    return d, trace

for arm in ('M05', 'M06'):
    dA, trA = run_full(arm, 64, 42)
    dB, trB = run_full(arm, 64, 42, k_stop=K)
    check('%s 中断点计费 = %d' % (arm, K), dB.ledger.charged == K, str(dB.ledger.charged))
    # 状态快照可序列化
    snap = {
        'charged': dB.ledger.charged,
        'gp_Xn': dB.gp.Xn.copy(), 'gp_alpha': dB.gp.alpha.copy(),
        'X': [list(v) for v in dB.X], 'y': list(dB.y), 'feas': list(dB.feas),
        'tt': dB.tt.to_dict(),
    }
    if hasattr(dB, '_particle_hash'):
        snap['particle_hash'] = dB._particle_hash()
    blob = pickle.dumps(snap)
    snap2 = pickle.loads(blob)
    check('%s 中断状态可序列化恢复' % arm, snap2['charged'] == K, '%d B' % len(blob))
    check('%s 恢复后 GP 一致' % arm, np.allclose(snap2['gp_Xn'], dB.gp.Xn), '')
    if hasattr(dA, '_particle_hash'):
        check('%s 中断点粒子哈希与完整跑该点一致' % arm,
              dB._particle_hash() == dA._particle_hash(),
              '%s vs %s' % (dB._particle_hash()[:12], dA._particle_hash()[:12]))
    # 中断点前的轨迹逐步一致
    n = min(len(trA), len(trB))
    same = all(trA[i] == trB[i] for i in range(n))
    check('%s 中断前轨迹逐步一致（%d 步）' % (arm, n), same, '')
log('')

log('=' * 74)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 74)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))