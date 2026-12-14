# -*- coding: utf-8 -*-
"""相邻状态一致性验收（Issue #26 §0.1）。"""
import os, sys, io, json
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LOG = io.open(r'D:/RCAIDE/_adj.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
PASS, FAIL = [], []
def check(n, ok, d=''):
    (PASS if ok else FAIL).append(n)
    log('  [%s] %-56s %s' % ('PASS' if ok else 'FAIL', n, d))

import fsaf_td as TD
from target_transform import TargetTransform
from gp_core import GPModel, candidate_pool

log('=' * 72)
log('相邻状态一致性验收')
log('=' * 72)

tt = TargetTransform(3992.146, 60.0)
rng = np.random.default_rng(0)
D = 4; dims = ['x%d' % (i+1) for i in range(D)]
lo = {k: 0.0 for k in dims}; hi = {k: 1.0 for k in dims}
N_INIT, N_SUPP, B, NC = 32, 16, 64, 500
X_init = [rng.random(D) for _ in range(N_INIT)]
y_init = [4000.0 + rng.normal(0,20) for _ in range(N_INIT)]
f_init = [True]*N_INIT
X_supp = [rng.random(D) for _ in range(N_SUPP)]
y_supp = [3900.0 - 5.0*i + rng.normal(0,5) for i in range(N_SUPP)]
f_supp = [True]*14 + [False, True]

def gp_factory(hX, hy, hf):
    pts = np.array(hX, float)
    ys = np.array([v if v is not None else np.nan for v in hy], float)
    fs = np.array(hf, bool)
    ok = fs & np.isfinite(ys)
    if ok.sum() < 2: return None
    return GPModel(lo, hi, dims).fit(pts[ok], ys[ok])

def cand_factory(i, hX, hy, hf):
    r = np.random.default_rng(1000 + i)
    return candidate_pool(lo, hi, dims, NC, r)

T = TD.build_causal_trajectory(X_init, y_init, f_init, X_supp, y_supp, f_supp,
                               tt, gp_factory, cand_factory, B, dims,
                               fail_penalty=-0.1, n_cand=NC)

log('=== A1 next_state[i] == state[i+1] 逐数组 ===')
ok = True; maxd = 0.0
for i in range(len(T)-1):
    a = T[i]['next_state']; b = T[i+1]['state']
    if a.shape != b.shape or not np.allclose(a, b, atol=0):
        ok = False
        maxd = max(maxd, float(np.max(np.abs(a-b))) if a.shape==b.shape else -1)
check('全部 next_state == 下一条 state（严格相等）', ok, 'max|d|=%.2e' % maxd)
log('')
log('=== A2 候选池大小保持 500 ===')
check('全部 n_cand == 500', all(z['n_cand'] == NC for z in T),
      str(sorted(set(z['n_cand'] for z in T))))
check('candidate[0] == 实际执行点',
      all(np.allclose(np.array(z['executed_x']), np.array(z['cand0_x'])) for z in T),
      'max|d|=%.2e' % max(np.max(np.abs(np.array(z['executed_x'])-np.array(z['cand0_x']))) for z in T))
log('')
log('=== A3 预算进度 ===')
check('首条 t = 32/64', np.isclose(T[0]['t_perc'], 32/64.0), '%.6f' % T[0]['t_perc'])
check('末条 t = 47/64', np.isclose(T[-1]['t_perc'], 47/64.0), '%.6f' % T[-1]['t_perc'])
check('末条 t_next = 48/64（自主起点）',
      np.isclose(T[-1]['t_perc_next'], 48/64.0), '%.6f' % T[-1]['t_perc_next'])
check('t 单调递增', all(T[i+1]['t_perc'] > T[i]['t_perc'] for i in range(15)), '')
log('')
log('=== A4 历史长度 ===')
check('state 历史 32..47', all(T[i]['n_hist'] == 32+i for i in range(16)),
      'first3=%s last=%s' % ([T[i]['n_hist'] for i in range(3)], T[-1]['n_hist']))
check('next_state 历史 33..48', all(T[i]['n_hist_next'] == 33+i for i in range(16)),
      'first3=%s last=%s' % ([T[i]['n_hist_next'] for i in range(3)], T[-1]['n_hist_next']))
log('')
log('=== A5 奖励方向与不可行惩罚 ===')
rews = [z['reward'] for z in T]
log('  rewards = %s' % [round(r,4) for r in rews])
inf_idx = [i for i in range(16) if not T[i]['feasible']]
check('不可行事件存在', len(inf_idx) > 0, str(inf_idx))
if inf_idx:
    check('不可行 -> fail_penalty',
          all(np.isclose(rews[i], -0.1) for i in inf_idx),
          str([round(rews[i],4) for i in inf_idx]))
nz = [r for r in rews if abs(r) > 1e-12 and r > -0.0999]
check('存在正向改善奖励', len(nz) > 0, 'n=%d max=%.4f' % (len(nz), max(nz) if nz else 0))
check('所有可行奖励 >= 0', all(rews[i] >= -1e-12 for i in range(16) if T[i]['feasible']), '')
log('')
log('=== A6 因果性：future-label invariance ===')
y_supp2 = list(y_supp)
for i in range(8, 16):
    y_supp2[i] = y_supp2[i] - 800.0
T2 = TD.build_causal_trajectory(X_init, y_init, f_init, X_supp, y_supp2, f_supp,
                                tt, gp_factory, cand_factory, B, dims,
                                fail_penalty=-0.1, n_cand=NC)
same_st = all(np.allclose(T[i]['state'], T2[i]['state']) for i in range(8))
check('篡改后 8 条 -> 前 8 条 state 不变', same_st, '')
same_ns = all(np.allclose(T[i]['next_state'], T2[i]['next_state']) for i in range(7))
check('篡改后 8 条 -> 前 7 条 next_state 不变', same_ns, '')
diff = not np.allclose(T[10]['state'], T2[10]['state'])
check('篡改后 8 条 -> 第 10 条 state 改变', diff, '')
log('')
log('=== A7 incumbent 单调 ===')
jseq = [z['j_next'] for z in T]
check('j_next 单调不增', all(jseq[i+1] <= jseq[i] + 1e-9 for i in range(15)),
      '%.2f -> %.2f' % (jseq[0], jseq[-1]))
log('')
log('=== A8 done 语义 ===')
check('B64 支持后仍有自主预算 -> 全 done=0', all(z['done']==0.0 for z in T), '')
log('')
log('=' * 72)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 72)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))