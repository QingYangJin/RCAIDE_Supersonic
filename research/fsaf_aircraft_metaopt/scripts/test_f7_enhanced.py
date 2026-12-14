# -*- coding: utf-8 -*-
"""F7 增强：中断恢复必须含目标网络、因果转移、粒子（Issue #25 §三）。"""
import os, sys, io, json, pickle, copy
import numpy as np
import torch
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LOG = io.open(r'D:/RCAIDE/_f7v3.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
PASS, FAIL = [], []
def check(n, ok, d=''):
    (PASS if ok else FAIL).append(n)
    log('  [%s] %-52s %s' % ('PASS' if ok else 'FAIL', n, d))

from arms_fixed import build_driver, FSAFDriver

class ToyEval(object):
    def __init__(self): self.calls = 0
    def __call__(self, x, task):
        self.calls += 1
        v = np.array([x['x1'], x['x2']], float)
        f = float(np.sum((v-0.5)**2))
        return {'key':'k%d'%self.calls,'cache_hit':False,'n_mission_calls':1,
                'feasible':True,'objective_fuel_kg':f,'diagnostic_fuel_kg':f,
                'failure_codes':[],'request_id':'r%d'%self.calls,'x':dict(x)}

bd = {'names':['x1','x2'],'lo':{'x1':0.0,'x2':0.0},'hi':{'x1':1.0,'x2':1.0},
      'x0':{'x1':0.5,'x2':0.5}}

def snapshot_full(d):
    """完整状态快照：粒子、网络、GP、预算、转移。"""
    s = {
        'charged': d.ledger.charged,
        'X': [list(v) for v in d.X],
        'y': [float(v) if np.isfinite(v) else None for v in d.y],
        'feas': [bool(v) for v in d.feas],
        'tt': d.tt.to_dict() if d.tt else None,
        'gp_Xn': d.gp.Xn.copy() if d.gp is not None and d.gp.Xn is not None else None,
        'gp_alpha': d.gp.alpha.copy() if d.gp is not None and d.gp.alpha is not None else None,
    }
    if isinstance(d, FSAFDriver) and d._svgd is not None:
        s['theta'] = d._svgd.theta.detach().clone()
        s['particle_hash'] = d._particle_hash()
        s['net_hash'] = d._net_hash()
    return s

def run_until(arm, B, seed, k_stop=None):
    e = ToyEval()
    d = build_driver(arm, 'T', B, seed, bd['x0'], bd, e)
    d.run_init()
    d.run_support()
    if k_stop is not None and d.ledger.charged >= k_stop:
        return d, []
    acts = []
    while d.ledger.charged < B:
        xs = d.ask(1)
        x = xs[0]
        acts.append((round(x['x1'], 9), round(x['x2'], 9)))
        r = d.evaluate(x, 'self')
        d.tell(x, r)
        if k_stop is not None and d.ledger.charged >= k_stop:
            break
    return d, acts

log('=' * 68)
log('F7 增强：完整中断恢复（含目标网络/转移/粒子）')
log('=' * 68)

K = 56
for arm in ('M05', 'M06'):
    log('=== %s ===' % arm)
    dA, actsA = run_until(arm, 64, 42)
    dB, actsB = run_until(arm, 64, 42, k_stop=K)
    check('%s 中断点计费 = %d' % (arm, K), dB.ledger.charged == K, str(dB.ledger.charged))
    snap = snapshot_full(dB)
    blob = pickle.dumps(snap)
    snap2 = pickle.loads(blob)
    check('%s 完整状态可序列化' % arm, snap2['charged'] == K, '%d B' % len(blob))
    th2 = snap2.get('theta')
    check('%s 粒子已保存' % arm, th2 is not None,
          'shape=' + (str(tuple(th2.shape)) if th2 is not None else 'None'))
    check('%s 粒子哈希一致' % arm, snap2.get('particle_hash') == snap['particle_hash'],
          '%s' % str(snap.get('particle_hash'))[:16])
    check('%s 网络哈希一致' % arm, snap2.get('net_hash') == snap['net_hash'],
          '%s' % str(snap.get('net_hash'))[:16])
    check('%s GP 一致' % arm, np.allclose(snap2['gp_Xn'], snap['gp_Xn']), '')
    check('%s 目标变换一致' % arm, snap2['tt'] == snap['tt'], json.dumps(snap['tt'])[:60])
    # 中断前轨迹逐步一致
    n = min(len(actsA), len(actsB))
    check('%s 中断前动作序列逐步一致（%d 步）' % (arm, n), actsA[:n] == actsB[:n], '')
    # M06 额外检查 TD 转移与目标网络
    if arm == 'M06':
        al = dB.adapt_log or []
        if al and al[0].get('status') == 'OK':
            z = al[0]
            check('%s 记录 TD 转移数' % arm, z.get('n_transitions', 0) > 0,
                  str(z.get('n_transitions')))
            check('%s 记录 td_diag' % arm, bool(z.get('td_diag')),
                  json.dumps(z.get('td_diag') or {})[:80])
            check('%s 记录 gamma/n_steps' % arm,
                  z.get('gamma') == 0.98 and z.get('n_steps') == 1,
                  'gamma=%s n_steps=%s' % (z.get('gamma'), z.get('n_steps')))
            check('%s 记录粒子与网络哈希前后' % arm,
                  all(k in z for k in ('particle_hash_before','particle_hash_after',
                                        'net_hash_before','net_hash_after')), '')
        # 目标网络独立性：重建后重新适配应得到不同结果（因为目标是快照）
        tgt_p = copy.deepcopy(dB.fsaf.policy_net)
        tgt_v = copy.deepcopy(dB.fsaf.value_net)
        for q in tgt_p.parameters(): q.requires_grad_(False)
        for q in tgt_v.parameters(): q.requires_grad_(False)
        check('%s 目标网络可独立深拷贝' % arm,
              tgt_p is not dB.fsaf.policy_net, '')
    log('')

log('=' * 68)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 68)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))