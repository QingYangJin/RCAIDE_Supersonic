# -*- coding: utf-8 -*-
"""TD v4 针对性验收（Issue #25 §2）。"""
import os, sys, io, json, copy
import numpy as np
import torch
import torch.nn.functional as F
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LOG = io.open(r'D:/RCAIDE/_tdacc.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
PASS, FAIL = [], []
def check(n, ok, d=''):
    (PASS if ok else FAIL).append(n)
    log('  [%s] %-54s %s' % ('PASS' if ok else 'FAIL', n, d))

import fsaf_td as TD
from fsaf_policy import FSAFPolicy
from target_transform import TargetTransform

log('=' * 70)
log('TD v4 针对性验收')
log('=' * 70)

# ===== T1 奖励方向 ===== 
log('=== T1 奖励方向（已知改善/无改善/不可行）===')
tt = TargetTransform(3992.146, 60.0)
r_imp = float(tt.f(3930.5814) - tt.f(4032.4123))
r_same = float(tt.f(4000.0) - tt.f(4000.0))
r_worse = float(tt.f(4050.0) - tt.f(4000.0))
check('改善 -> 正奖励', r_imp > 0, 'r=%+.6f' % r_imp)
check('无改善 -> 零奖励', abs(r_same) < 1e-12, 'r=%+.6f' % r_same)
check('恶化 -> 负奖励', r_worse < 0, 'r=%+.6f' % r_worse)
check('改善幅度对应 (J_prev-J_new)/s',
      np.isclose(r_imp, (4032.4123-3930.5814)/60.0),
      '%.6f vs %.6f' % (r_imp, (4032.4123-3930.5814)/60.0))
log('')

# ===== T2 逐样本状态 ===== 
log('=== T2 逐样本状态：不同 state 必须各自生效 ===')
fp = FSAFPolicy()
tp = copy.deepcopy(fp.policy_net); tv = copy.deepcopy(fp.value_net)
for q in tp.parameters(): q.requires_grad_(False)
for q in tv.parameters(): q.requires_grad_(False)
rng = np.random.default_rng(0)
N = 16
def mk_state(seed):
    r = np.random.default_rng(seed)
    return np.stack([r.normal(0,1.5,N), np.abs(r.normal(1,0.4,N)),
                     np.full(N,0.8), np.full(N,0.35)], axis=1).astype(np.float32)
b = []
for i in range(4):
    b.append({'state': mk_state(10+i), 'action': i,
              'reward': float(0.1*i), 'next_state': mk_state(20+i), 'done': 0.0})
loss, dg = TD.td_loss_v4(fp.policy_net, fp.value_net, tp, tv, b)
check('4 条转移各用自己 state', len(dg['td_error_per_sample']) == 4, str(len(dg['td_error_per_sample'])))
te = dg['td_error_per_sample']
check('4 条 td_error 不全相同', len(set(round(v,6) for v in te)) > 1,
      str([round(v,4) for v in te]))
# 改第 2 条 state 必须影响其结果
b2 = copy.deepcopy(b)
b2[1]['state'] = mk_state(99)
loss2, dg2 = TD.td_loss_v4(fp.policy_net, fp.value_net, tp, tv, b2)
check('改第2条 state -> 第2条 td_error 变',
      not np.isclose(te[1], dg2['td_error_per_sample'][1]),
      '%.4f -> %.4f' % (te[1], dg2['td_error_per_sample'][1]))
check('改第2条 state -> 第1条 td_error 不变',
      np.isclose(te[0], dg2['td_error_per_sample'][0]),
      '%.4f vs %.4f' % (te[0], dg2['td_error_per_sample'][0]))
# 打乱顺序损失应一致
perm = [2,0,3,1]
b3 = [b[i] for i in perm]
loss3, dg3 = TD.td_loss_v4(fp.policy_net, fp.value_net, tp, tv, b3)
check('打乱 batch 顺序损失一致', np.isclose(float(loss), float(loss3), atol=1e-6),
      '%.6f vs %.6f' % (float(loss), float(loss3)))
log('')

# ===== T3 动作索引校验 =====
log('=== T3 动作索引严格校验（不 clamp）===')
bad = copy.deepcopy(b)
bad[0]['action'] = N + 5
try:
    TD.td_loss_v4(fp.policy_net, fp.value_net, tp, tv, bad)
    check('越界动作报错', False, '未报错')
except TD.InvalidActionIndex as e:
    check('越界动作报错', True, str(e)[:60])
bad2 = copy.deepcopy(b)
bad2[0]['action'] = -1
try:
    TD.td_loss_v4(fp.policy_net, fp.value_net, tp, tv, bad2)
    check('负索引报错', False, '未报错')
except TD.InvalidActionIndex as e:
    check('负索引报错', True, str(e)[:60])
log('')

# ===== T4 done mask ===== 
log('=== T4 done mask 与目标网络无梯度 ===')
bd1 = copy.deepcopy(b); bd1[0]['done'] = 1.0
_, dgd = TD.td_loss_v4(fp.policy_net, fp.value_net, tp, tv, bd1)
check('done=1 时 expected = reward',
      np.isclose(dgd['expected_per_sample'][0], dgd['reward_per_sample'][0]),
      '%.6f vs %.6f' % (dgd['expected_per_sample'][0], dgd['reward_per_sample'][0]))
check('done=0 时 expected != reward',
      not np.isclose(dg['expected_per_sample'][0], dg['reward_per_sample'][0]),
      '%.4f vs %.4f' % (dg['expected_per_sample'][0], dg['reward_per_sample'][0]))
check('目标网络无梯度', all(not q.requires_grad for q in tp.parameters()), '')
log('')

# ===== T5 手算对照 ===== 
log('=== T5 手算对照：单条转移逐步复算 ===')
s1 = mk_state(10); n1 = mk_state(20)
one = [{'state': s1, 'action': 3, 'reward': 0.5, 'next_state': n1, 'done': 0.0}]
l1, d1 = TD.td_loss_v4(fp.policy_net, fp.value_net, tp, tv, one)
# 独立复算
st = torch.from_numpy(s1).unsqueeze(0)
nx = torch.from_numpy(n1).unsqueeze(0)
with torch.no_grad():
    lg = fp.policy_net.forward(st).squeeze(2)
    tT = st[:, 0, :][:, [-2,-1]].unsqueeze(1)
    vv = fp.value_net.forward(tT).reshape(-1)
    q = lg + vv.unsqueeze(1) - lg.mean(dim=1, keepdim=True)
    lg2 = fp.policy_net.forward(nx).squeeze(2)
    tT2 = nx[:, 0, :][:, [-2,-1]].unsqueeze(1)
    vv2 = fp.value_net.forward(tT2).reshape(-1)
    q2 = lg2 + vv2.unsqueeze(1) - lg2.mean(dim=1, keepdim=True)
    lg3 = tp.forward(nx).squeeze(2)
    vv3 = tv.forward(tT2).reshape(-1)
    q3 = lg3 + vv3.unsqueeze(1) - lg3.mean(dim=1, keepdim=True)
    na = int(q2.argmax(dim=1)[0])
    nq = float(q3[0, na])
    exp_ = 0.5 + 0.98 * nq
    qa = float(q[0, 3])
    te_ = abs(exp_ - qa)
    hub_ = 0.5*te_**2 if te_ < 1 else te_-0.5
check('手算 q_a 一致', np.isclose(d1['q_a_per_sample'][0], qa, atol=1e-4),
      '%.6f vs %.6f' % (d1['q_a_per_sample'][0], qa))
check('手算 next_argmax 一致', d1['next_action_per_sample'][0] == na,
      '%d vs %d' % (d1['next_action_per_sample'][0], na))
check('手算 expected 一致', np.isclose(d1['expected_per_sample'][0], exp_, atol=1e-4),
      '%.6f vs %.6f' % (d1['expected_per_sample'][0], exp_))
check('手算 huber 一致', np.isclose(float(l1), hub_, atol=1e-4),
      '%.6f vs %.6f' % (float(l1), hub_))
log('')

log('=' * 70)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 70)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))