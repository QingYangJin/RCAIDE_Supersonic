# -*- coding: utf-8 -*-
"""因果轨迹验收（Issue #25 §2）。"""
import os, sys, io, json, copy
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LOG = io.open(r'D:/RCAIDE/_causal.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
PASS, FAIL = [], []
def check(n, ok, d=''):
    (PASS if ok else FAIL).append(n)
    log('  [%s] %-54s %s' % ('PASS' if ok else 'FAIL', n, d))

import fsaf_td as TD
from target_transform import TargetTransform
from gp_core import GPModel, candidate_pool

log('=' * 70)
log('因果轨迹验收')
log('=' * 70)

tt = TargetTransform(3992.146, 60.0)
rng = np.random.default_rng(0)
D = 4
dims = ['x%d' % (i+1) for i in range(D)]
lo = {k: 0.0 for k in dims}; hi = {k: 1.0 for k in dims}
N_INIT, N_SUPP, B = 32, 16, 64

X_init = [rng.random(D) for _ in range(N_INIT)]
y_init = [4000.0 + rng.normal(0, 20) for _ in range(N_INIT)]
f_init = [True] * N_INIT
X_supp = [rng.random(D) for _ in range(N_SUPP)]
y_supp = [3900.0 - 5.0*i + rng.normal(0, 5) for i in range(N_SUPP)]
f_supp = [True]*14 + [False, True]   # 第 15 个不可行

def gp_factory(hX, hy, hf):
    pts = np.array(hX, float)
    ys = np.array([v if v is not None else np.nan for v in hy], float)
    fs = np.array(hf, bool)
    ok = fs & np.isfinite(ys)
    if ok.sum() < 2: return None
    return GPModel(lo, hi, dims).fit(pts[ok], ys[ok])

def cand_factory(i, hX, hy, hf):
    r = np.random.default_rng(1000 + i)
    return candidate_pool(lo, hi, dims, 50, r)

T = TD.build_causal_trajectory(X_init, y_init, f_init, X_supp, y_supp, f_supp,
                               tt, gp_factory, cand_factory, B, dims,
                               fail_penalty=-0.1, gamma=0.98, n_steps=1, n_cand=50)

log('=== C1 转移数与完整性 ===')
check('16 条一阶转移', len(T) == 16, str(len(T)))
check('首条含 32 初始化', T[0]['n_init_in_hist'] == 32, str(T[0]['n_init_in_hist']))
check('第 i 条 state 历史 = 32+i', all(T[i]['n_hist'] == 32+i for i in range(16)),
      'first3=%s last=%s' % ([T[i]['n_hist'] for i in range(3)], T[-1]['n_hist']))
check('第 i 条 next_state 历史 = 33+i', all(T[i]['n_hist_next'] == 33+i for i in range(16)),
      'first3=%s last=%s' % ([T[i]['n_hist_next'] for i in range(3)], T[-1]['n_hist_next']))
log('')
log('=== C2 动作索引精确对应 ===')
ok_act = all(T[i]['action'] == 0 for i in range(16))
check('action 恒为 0（放入第0槽）', ok_act, '')
ok_exact = all(np.allclose(T[i]['executed_x'], T[i]['cand0_x']) for i in range(16))
check('candidate[action] == 实际执行坐标', ok_exact,
      'max|d|=%.2e' % max(np.max(np.abs(np.array(T[i]['executed_x'])-np.array(T[i]['cand0_x']))) for i in range(16)))
log('')
log('=== C3 预算进度 ===')
t0 = T[0]['t_perc']
check('首条 t = 32/64 = 0.5', np.isclose(t0, 32/64.0), '%.6f' % t0)
check('末条 t = 47/64', np.isclose(T[-1]['t_perc'], 47/64.0), '%.6f' % T[-1]['t_perc'])
check('t 单调递增', all(T[i+1]['t_perc'] > T[i]['t_perc'] for i in range(15)), '')
log('')
log('=== C4 奖励方向与不可行惩罚 ===')
rews = [z['reward'] for z in T]
log('  rewards = %s' % [round(r,4) for r in rews])
feas_flags = [z['feasible'] for z in T]
check('不可行事件存在', not all(feas_flags), str(feas_flags.count(False)))
inf_idx = [i for i in range(16) if not feas_flags[i]]
if inf_idx:
    check('不可行事件奖励 = fail_penalty',
          all(np.isclose(rews[i], -0.1) for i in inf_idx),
          'idx=%s r=%s' % (inf_idx, [round(rews[i],4) for i in inf_idx]))
log('')
log('=== C5 incumbent 单调不增 ===')
jseq = [z['j_next'] for z in T]
check('j_next 单调不增', all(jseq[i+1] <= jseq[i] + 1e-9 for i in range(15)),
      'first=%.2f last=%.2f' % (jseq[0], jseq[-1]))
log('')
log('=== C6 因果性：篡改未来不影响当前 ===')
# 篡改第 10 条之后的标签，前 10 条应完全不变
y_supp2 = list(y_supp)
for i in range(10, 16):
    y_supp2[i] = y_supp2[i] - 500.0
T2 = TD.build_causal_trajectory(X_init, y_init, f_init, X_supp, y_supp2, f_supp,
                                tt, gp_factory, cand_factory, B, dims,
                                fail_penalty=-0.1, gamma=0.98, n_steps=1, n_cand=50)
same_st = all(np.allclose(T[i]['state'], T2[i]['state']) for i in range(10))
same_act = all(T[i]['action'] == T2[i]['action'] for i in range(10))
check('篡改未来 -> 前10条 state 不变', same_st, '')
check('篡改未来 -> 前10条 action 不变', same_act, '')
diff_later = not np.allclose(T[12]['state'], T2[12]['state'])
check('篡改未来 -> 后续 state 确实改变', diff_later, '')
log('')
log('=== C7 next_state 与下一条 state 对齐 ===')
# 下一条 state 用更新后历史；本条 next_state 也用更新后历史，但 t 不同
ok_t = all(np.isclose(T[i]['t_perc_next'], T[i+1]['t_perc']) for i in range(15))
check('本条 t_next == 下一条 t', ok_t, '')
ok_done = all(z['done'] == 0.0 for z in T)
check('B64 支持后仍有自主预算 -> done=0', ok_done, '')
log('')
log('=' * 70)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 70)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
