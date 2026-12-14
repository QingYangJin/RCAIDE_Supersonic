# -*- coding: utf-8 -*-
"""FSAF-GO v3 门禁：五粒子 ensemble + TD 适配（Issue #25 §二）。"""
import os, sys, io, json, copy
import numpy as np
import torch
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LOG = io.open(r'D:/RCAIDE/_go_v3.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
PASS, FAIL = [], []
def check(n, ok, d=''):
    (PASS if ok else FAIL).append(n)
    log('  [%s] %-54s %s' % ('PASS' if ok else 'FAIL', n, d))

log('=' * 72)
log('FSAF-GO v3 门禁（ensemble + TD）')
log('=' * 72)

# ===== V1 五粒子 ensemble vs 参数平均 ===== 
log('=== V1 五粒子 ensemble 与参数平均不等价 ===')
from fsaf_policy import FSAFPolicy
from fsaf_svgd import param_layout
from fsaf_ensemble import ParticleEnsemble, compare_ensemble_vs_average
fp = FSAFPolicy()
names, shapes, total = param_layout(fp.policy_net, fp.value_net)
th = torch.load(r'D:/RCAIDE/research/fsaf_reproduction/checkpoints/iter_0710/theta_710',
                map_location='cpu', weights_only=False)
rng = np.random.default_rng(0)
N = 64
st = np.stack([rng.normal(0,1.5,N), np.abs(rng.normal(1,0.4,N)),
               np.full(N,0.8), np.full(N,0.35)], axis=1).astype(np.float32)
cmp = compare_ensemble_vs_average(fp, th, names, shapes, st)
check('ensemble 与参数平均不等价（差值 > 1）', cmp['max_abs_diff'] > 1.0,
      'max|d|=%.4f' % cmp['max_abs_diff'])
ens = ParticleEnsemble(fp, names, shapes)
A_, V_, maf, mv = ens.score_particles(th, st)
check('5 粒子各有独立评分', A_.shape[0] == 5, 'shape=%s' % (A_.shape,))
check('5 粒子评分不全相同', np.std([A_[i].max() for i in range(5)]) > 1e-6,
      'af_max=%s' % [round(float(A_[i].max()),2) for i in range(5)])
check('5 粒子 value 不全相同', np.std(V_) > 1e-6, 'V=%s' % [round(float(v),2) for v in V_])
check('聚合 = 逐粒子平均', np.allclose(maf, A_.mean(axis=0)), '')
log('')

# ===== V2 TD 损失 ===== 
log('=== V2 TD 损失（含目标网络与 Double DQN）===')
import fsaf_td as TD
tgt_p = copy.deepcopy(fp.policy_net); tgt_v = copy.deepcopy(fp.value_net)
for q in tgt_p.parameters(): q.requires_grad_(False)
for q in tgt_v.parameters(): q.requires_grad_(False)
batch = []
for i in range(8):
    s = np.stack([rng.normal(0,1.5,N), np.abs(rng.normal(1,0.4,N)),
                  np.full(N,0.8), np.full(N,0.35)], axis=1).astype(np.float32)
    batch.append({'state': s, 'action': int(rng.integers(0,N)),
                  'reward': float(rng.normal(0,0.1)), 'next_state': s.copy(),
                  'done': 0.0 if i < 7 else 1.0})
loss, tdiag = TD.td_loss(fp.policy_net, fp.value_net, tgt_p, tgt_v, batch)
check('TD loss 有限', np.isfinite(float(loss)), 'loss=%.4f' % float(loss))
check('td_error_mean > 0', tdiag['td_error_mean'] > 0, '%.4f' % tdiag['td_error_mean'])
check('huber 项存在', tdiag['huber'] > 0, '%.4f' % tdiag['huber'])
check('demo 项存在', abs(tdiag['demo_loss']) > 0, '%.4f' % tdiag['demo_loss'])
check('转移数正确', tdiag['n_transitions'] == 8, str(tdiag['n_transitions']))
loss.backward()
gn = sum(float(p.grad.norm()) for p in fp.policy_net.parameters() if p.grad is not None)
check('policy 有真实梯度', gn > 0, '%.4f' % gn)
gv = sum(float(p.grad.norm()) for p in fp.value_net.parameters() if p.grad is not None)
check('value 有真实梯度', gv > 0, '%.4f' % gv)
log('')

# ===== V3 因果转移 ===== 
log('=== V3 因果转移：每步 state 只用当时 GP ===')
from target_transform import TargetTransform
tt = TargetTransform(3992.146, 60.0)
from gp_core import GPModel, candidate_pool
Xs = [rng.random(14) for _ in range(16)]
ys = [4000.0 - i * 3.0 for i in range(16)]
fs = [True] * 16
lo = {('x%d' % (i+1)): 0.0 for i in range(14)}
hi = {('x%d' % (i+1)): 1.0 for i in range(14)}
dims = list(lo.keys())
def gp_f(k):
    if k + 1 < 2: return None
    return GPModel(lo, hi, dims).fit(np.array(Xs[:k+1]), np.array(ys[:k+1]))
def cand_f(k):
    r = np.random.default_rng(1000 + k)
    return candidate_pool(lo, hi, dims, 50, r)
trans = TD.build_causal_transitions(Xs, ys, fs, gp_f, tt, cand_f, None)
# 16 个点 -> 15 对相邻，但第 0 步无前驱，故实际 14 条转移
check('转移数 = 14（16 点 - 1 首点 - 1 末点无后继配对）', len(trans) == 14, str(len(trans)))
check('最后一条 done=1', trans[-1]['done'] == 1.0, str(trans[-1]['done']))
check('其余 done=0', all(z['done'] == 0.0 for z in trans[:-1]), '')
rew = [z['reward'] for z in trans]
check('reward 有非零项', any(abs(r) > 1e-9 for r in rew), 'first5=%s' % [round(r,4) for r in rew[:5]])
# 验证因果性：第 k 步 state 不能包含第 k 步之后的数据
gp_k = gp_f(3)
check('gp_f(3) 只用前 4 个点', gp_k.Xn.shape[0] == 4, '%s' % (gp_k.Xn.shape,))
log('')

# ===== V4 M05/M06 身份 ===== 
log('=== V4 M05/M06 驱动身份 ===')
from arms_fixed import build_driver, FSAFDriver, GPEIDriver, ALGO_VERSION
check('ALGO_VERSION 已定义', ALGO_VERSION.startswith('fsaf_v'), ALGO_VERSION)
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
for arm in ('M05','M06'):
    d = build_driver(arm, 'T', 64, 42, bd['x0'], bd, ToyEval())
    check('%s 是 FSAFDriver' % arm, isinstance(d, FSAFDriver), type(d).__name__)
    check('%s 不是 GPEIDriver' % arm, not isinstance(d, GPEIDriver), '')
    d.run_init()
    check('%s 有 ensemble' % arm, d._ens is not None, '')
    xs = d.ask(1)
    dl = d.decision_log[-1]
    check('%s 决策用 ENSEMBLE' % arm, dl.get('method') == 'FSAF-Q-NET-ENSEMBLE', dl.get('method'))
    check('%s 记录 per_particle_af_max' % arm, len(dl.get('per_particle_af_max') or []) == 5,
          str([round(v,2) for v in (dl.get('per_particle_af_max') or [])]))
    check('%s 记录 centered_advantage' % arm, 'centered_advantage_max' in dl,
          '%.4f' % dl.get('centered_advantage_max', 0))
log('')

log('=' * 72)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 72)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))