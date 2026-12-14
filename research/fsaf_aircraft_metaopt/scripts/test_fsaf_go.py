# -*- coding: utf-8 -*-
"""FSAF-GO 门禁测试 v2（Issue #25 R3）。

R3 要求：
  - 删除 `... or True` 无条件通过断言
  - 验证实际采集排序及选择的候选坐标，不只记录 hash
  - F1/F2 直接对比 pinned 原版与 adapter 在相同权重/状态下的评分/排序/选点
  - F3/F4/F6 分开记录五粒子前后及 zero-step 对照
  - F7 真实中断/恢复（第 k 次评价停止再重启，逐步比较预算/GP/粒子/RNG/轨迹）
"""
import os, sys, io, json, hashlib, copy
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

LOG = io.open(r'D:/RCAIDE/_fsafgo2.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()

PASS, FAIL, PARTIAL = [], [], []
def check(name, ok, detail=''):
    tag = 'PASS' if ok else 'FAIL'
    (PASS if ok else FAIL).append(name)
    log('  [%s] %-56s %s' % (tag, name, detail))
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


log('=' * 74)
log('FSAF-GO v2 门禁测试（R3 标准）')
log('=' * 74)

# ============ F1 权重 ============
log('=== F1 权重：checkpoint 真实载入 ===')
from fsaf_policy import FSAFPolicy, build_state as raw_build_state, EXPECT_SHA
fp = FSAFPolicy()
check('四文件 SHA256 全匹配', all(v['ok'] for v in fp.fingerprint.values()),
      ', '.join('%s=%s' % (k, v['sha256_16']) for k, v in fp.fingerprint.items()))
check('policy strict 载入', 'All keys matched' in fp.load_info['policy'], '')
check('value strict 载入', 'All keys matched' in fp.load_info['value'], '')
check('policy 参数 121801', fp.load_info['n_policy_params'] == 121801, str(fp.load_info['n_policy_params']))
check('value 参数 121401', fp.load_info['n_value_params'] == 121401, str(fp.load_info['n_value_params']))
check('policy 输入 4 维', tuple(fp.policy_net.fc[0].weight.shape) == (200, 4), str(tuple(fp.policy_net.fc[0].weight.shape)))
check('value 输入 2 维', tuple(fp.value_net.fc[0].weight.shape) == (200, 2), str(tuple(fp.value_net.fc[0].weight.shape)))
check('t_idx=-2 T_idx=-1', (fp.t_idx, fp.T_idx) == (-2, -1), '%d,%d' % (fp.t_idx, fp.T_idx))
log('')

# ============ F2 决策身份：原版 vs adapter 逐候选对比 ============
log('=== F2 决策身份：pinned 原版 vs adapter 逐候选对比 ===')
rng = np.random.default_rng(11)
N = 64
st_test = np.stack([
    rng.normal(0, 1.5, N).astype(np.float32),
    np.abs(rng.normal(1.0, 0.4, N)).astype(np.float32),
    np.full(N, 0.8, dtype=np.float32),
    np.full(N, 0.35, dtype=np.float32)], axis=1)

# 原版：直接调用 fsaf/policies/policies.py 的 NeuralAF.forward 逻辑
import torch
import torch.nn.functional as F
def original_forward(policy_obj, states):
    s = torch.from_numpy(np.asarray(states, dtype=np.float32)).unsqueeze(0)
    with torch.no_grad():
        logits = policy_obj.policy_net.forward(s).squeeze(2)
        tT = s[:, [0], [policy_obj.t_idx, policy_obj.T_idx]]
        values = policy_obj.value_net.forward(tT).squeeze(1)
        af = logits + values.reshape(-1, 1) - logits.mean(dim=1, keepdim=True)
    return af.squeeze(0).numpy()

af_orig = original_forward(fp, st_test)
af_adap = fp.score(st_test)['af']
check('原版与 adapter 评分逐点一致', np.allclose(af_orig, af_adap, atol=1e-6),
      'max|d|=%.3e' % float(np.max(np.abs(af_orig - af_adap))))
check('原版与 adapter 排序一致', np.array_equal(np.argsort(-af_orig), np.argsort(-af_adap)), '')
check('原版与 adapter argmax 一致', int(np.argmax(af_orig)) == int(np.argmax(af_adap)),
      '%d vs %d' % (int(np.argmax(af_orig)), int(np.argmax(af_adap))))

# 真实启动器：M05/M06 不走 EI
from arms_fixed import build_driver, FSAFDriver, GPEIDriver
bd = bounds()
ev = ToyEval()
d5 = build_driver('M05', 'T', 64, 42, bd['x0'], bd, ev)
check('M05 是 FSAFDriver', isinstance(d5, FSAFDriver), type(d5).__name__)
check('M05 不是 GPEIDriver', not isinstance(d5, GPEIDriver), '')
d5.run_init()
import gp_core, arms_fixed as _af
_ei = {'n': 0}
_orig = gp_core.expected_improvement
def _spy(*a, **k):
    _ei['n'] += 1; return _orig(*a, **k)
gp_core.expected_improvement = _spy; _af.expected_improvement = _spy
xs = d5.ask(3)
gp_core.expected_improvement = _orig; _af.expected_improvement = _orig
check('M05.ask 未调用 EI', _ei['n'] == 0, 'EI 调用=%d' % _ei['n'])
check('M05 返回真实候选坐标', len(xs) == 3 and all(set(z.keys()) == set(bd['names']) for z in xs),
      'x=%s' % {k: round(v, 4) for k, v in xs[0].items()})
check('决策日志含 argmax 坐标', 'af_argmax_x' in d5.decision_log[-1],
      str({k: round(v, 4) for k, v in d5.decision_log[-1]['af_argmax_x'].items()}))

# 反事实：改权重必须改评分与排序（不带 or True）
af_before = fp.score(st_test)['af'].copy()
ord_before = np.argsort(-af_before)
with torch.no_grad():
    for p in fp.policy_net.parameters():
        p.add_(torch.randn_like(p) * 0.05)
af_after = fp.score(st_test)['af']
ord_after = np.argsort(-af_after)
check('改权后评分改变', not np.allclose(af_before, af_after),
      'max|d|=%.4f' % float(np.max(np.abs(af_before - af_after))))
check('改权后排序改变（前20名有变化）',
      len(set(ord_before[:20]) ^ set(ord_after[:20])) > 0,
      '前20名差异数=%d' % len(set(ord_before[:20]) ^ set(ord_after[:20])))
try:
    FSAFPolicy(ckpt_dir=r'D:/RCAIDE/__nope__')
    check('checkpoint 缺失时报错', False, '未报错')
except Exception as e:
    check('checkpoint 缺失时报错', True, str(e)[:50])
log('')

log('=' * 74)
log('结果：PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))
if FAIL: log('失败项：%s' % FAIL)
log('=' * 74)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))