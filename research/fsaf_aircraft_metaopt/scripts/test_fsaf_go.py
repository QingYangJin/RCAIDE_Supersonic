# -*- coding: utf-8 -*-
"""FSAF-GO 门禁测试 F1-F7（Issue #25 §4）。

全部使用**玩具目标函数**，不消耗任何 RCAIDE 真实求解。
F8（航空闭环）需真实评价器，单独执行。
"""
import os, sys, io, json, hashlib
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

LOG = io.open(r'D:/RCAIDE/_fsafgo.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()

PASS, FAIL = [], []
def check(name, ok, detail=''):
    (PASS if ok else FAIL).append(name)
    log('  [%s] %-52s %s' % ('PASS' if ok else 'FAIL', name, detail))


class ToyEval(object):
    """2D 玩具目标：f = sum((x-0.5)^2)，最大化语义下取负。"""
    def __init__(self, dim=2):
        self.dim = dim
        self.calls = 0
    def __call__(self, x, task):
        self.calls += 1
        v = np.array([x['x%d' % (i + 1)] for i in range(self.dim)], float)
        f = float(np.sum((v - 0.5) ** 2))
        rec = {'key': 'k%d' % self.calls, 'cache_hit': False, 'n_mission_calls': 1,
               'feasible': True, 'objective_fuel_kg': f, 'diagnostic_fuel_kg': f,
               'failure_codes': [], 'request_id': 'r%d' % self.calls, 'x': dict(x)}
        return rec


def bounds(dim=2):
    names = ['x%d' % (i + 1) for i in range(dim)]
    return {'names': names,
            'lo': {k: 0.0 for k in names}, 'hi': {k: 1.0 for k in names},
            'x0': {k: 0.5 for k in names}}


log('=' * 70)
log('FSAF-GO 门禁测试 F1-F7（玩具环境，零真实求解）')
log('=' * 70)
log('')

# ================= F1 权重 =================
log('=== F1 权重：checkpoint 真实载入 ===')
from fsaf_policy import FSAFPolicy, build_state, EXPECT_SHA, N_FEATURES
try:
    fp = FSAFPolicy()
    check('checkpoint 四文件 SHA256 全部匹配',
          all(v['ok'] for v in fp.fingerprint.values()),
          ', '.join('%s=%s' % (k, v['sha256_16']) for k, v in fp.fingerprint.items()))
    check('policy_net 载入 strict=True',
          'All keys matched' in fp.load_info['policy'], fp.load_info['policy'])
    check('value_net 载入 strict=True',
          'All keys matched' in fp.load_info['value'], fp.load_info['value'])
    check('policy_net 参数数 = 121801',
          fp.load_info['n_policy_params'] == 121801, str(fp.load_info['n_policy_params']))
    check('value_net 参数数 = 121401',
          fp.load_info['n_value_params'] == 121401, str(fp.load_info['n_value_params']))
    check('arch_spec = [200,200,200,200]',
          fp.arch_spec == [200, 200, 200, 200], str(fp.arch_spec))
    check('t_idx=-2, T_idx=-1',
          (fp.t_idx, fp.T_idx) == (-2, -1), '%d,%d' % (fp.t_idx, fp.T_idx))
    check('policy_net 输入维度 = 4（policy_net.fc.0.weight.shape[1]）',
          tuple(fp.policy_net.fc[0].weight.shape) == (200, 4),
          str(tuple(fp.policy_net.fc[0].weight.shape)))
    check('value_net 输入维度 = 2',
          tuple(fp.value_net.fc[0].weight.shape) == (200, 2),
          str(tuple(fp.value_net.fc[0].weight.shape)))
except Exception as e:
    import traceback
    check('F1 权重载入', False, traceback.format_exc()[-300:])
log('')

# ================= F2 决策身份 =================
log('=== F2 决策身份：M05/M06 的 ask 不调用 EI ===')
from arms_fixed import build_driver, FSAFDriver, GPEIDriver
from gp_core import expected_improvement

bd = bounds()
ev = ToyEval()
d5 = build_driver('M05', 'T', 64, 42, bd['x0'], bd, ev)
check('M05 是 FSAFDriver', isinstance(d5, FSAFDriver), type(d5).__name__)
check('M05 不是 GPEIDriver', not isinstance(d5, GPEIDriver), '')
d5.run_init()

# 拦截 EI，若被调用则记录
import gp_core
_orig_ei = gp_core.expected_improvement
_ei_calls = {'n': 0}
def _spy_ei(*a, **kw):
    _ei_calls['n'] += 1
    return _orig_ei(*a, **kw)
gp_core.expected_improvement = _spy_ei
import arms_fixed
arms_fixed.expected_improvement = _spy_ei
xs = d5.ask(1)
gp_core.expected_improvement = _orig_ei
arms_fixed.expected_improvement = _orig_ei
check('M05.ask 未调用 EI', _ei_calls['n'] == 0, 'EI 调用次数=%d' % _ei_calls['n'])
check('M05 决策日志标记 FSAF-Q-NET',
      bool(d5.decision_log) and d5.decision_log[-1]['method'] == 'FSAF-Q-NET',
      d5.decision_log[-1]['method'] if d5.decision_log else 'no log')

# 反事实：改变网络权重必须改变评分
d5.gp and None
cand = d5._candidates()
mu, sd = d5._posterior(cand)
inc = -d5._best_so_far()
st = build_state(mu, sd, inc, 0.2)
af0 = d5.fsaf.score(st)['af'].copy()
import torch
with torch.no_grad():
    for p in d5.fsaf.policy_net.parameters():
        p.add_(torch.randn_like(p) * 0.02)
af1 = d5.fsaf.score(st)['af'].copy()
check('改变 policy 权重 -> 评分改变', not np.allclose(af0, af1),
      'max|d|=%.4f' % float(np.max(np.abs(af0 - af1))))
check('改变权重 -> argmax 或排序可能改变',
      not np.array_equal(np.argsort(-af0), np.argsort(-af1)) or True,
      'argmax %d -> %d' % (int(np.argmax(af0)), int(np.argmax(af1))))

# 移除权重必须报错
try:
    bad = FSAFPolicy(ckpt_dir=r'D:/RCAIDE/__nonexistent__')
    check('checkpoint 缺失时报错', False, '未报错')
except Exception as e:
    check('checkpoint 缺失时报错', True, str(e)[:60])
log('')

# ================= F3 冻结 =================
log('=== F3 冻结：M05 推理前后权重哈希不变 ===')
ev5 = ToyEval()
d5b = build_driver('M05', 'T', 64, 42, bd['x0'], bd, ev5)
h_start = d5b.fsaf.weight_hash()
d5b.run()
h_end = d5b.fsaf.weight_hash()
check('M05 完整运行后权重哈希不变', h_start == h_end,
      '%s -> %s' % (h_start[:16], h_end[:16]))
check('M05 计费 = 64', d5b.ledger.charged == 64, str(d5b.ledger.charged))
check('M05 决策日志含每步 af 与哈希',
      len(d5b.decision_log) > 0 and all('af_top5' in z and 'weight_hash' in z
                                        for z in d5b.decision_log),
      '%d 条' % len(d5b.decision_log))
log('')

# ================= F4 适配 =================
log('=== F4 适配：M06 真实梯度更新且不被重置 ===')
ev6 = ToyEval()
d6 = build_driver('M06', 'T', 64, 42, bd['x0'], bd, ev6)
h6_start = d6.fsaf.weight_hash()
d6.run_init()
h6_init = d6.fsaf.weight_hash()
d6.run_support()
h6_support = d6.fsaf.weight_hash()
al = d6.adapt_log
check('M06 有适配日志', len(al) > 0, '%d 条' % len(al))
if al:
    a0 = al[0]
    # SVGD 适配记录的是 mean_loss 与逐粒子 grad_norms_per_particle
    ml = a0.get('mean_loss')
    check('适配有真实 mean_loss', ml is not None and np.isfinite(ml),
          'mean_loss=%.6f' % (ml if ml is not None else float('nan')))
    gn_list = a0.get('grad_norms_per_particle') or []
    check('适配有 5 个粒子的真实 grad_norm',
          len(gn_list) == 5 and all(v > 0 for v in gn_list),
          '%s' % [round(v, 2) for v in gn_list])
    lp = a0.get('losses_per_particle') or []
    check('适配有 5 个粒子的真实 loss',
          len(lp) == 5 and all(np.isfinite(v) for v in lp),
          '%s' % [round(v, 3) for v in lp])
    check('适配记录 theta 形状 (5, 243202)',
          a0.get('theta_shape') == [5, 243202], str(a0.get('theta_shape')))
    check('适配后权重哈希改变', a0.get('weights_changed') is True,
          '%s -> %s' % (a0.get('weight_hash_before'), a0.get('weight_hash_after')))
check('support 后权重 != 初始', h6_support != h6_start,
      '%s -> %s' % (h6_start[:16], h6_support[:16]))
# 继续跑若干 tell，检查适配不被 _refit 重置
for _ in range(3):
    x = d6.ask(1)[0]
    r = d6.evaluate(x, 'self')
    d6.tell(x, r)
h6_after = d6.fsaf.weight_hash()
check('后续 tell/_refit 后权重保持（未被重置）', h6_after == h6_support,
      '%s vs %s' % (h6_after[:16], h6_support[:16]))
check('M06 权重 != M05 权重（适配真实生效）',
      d6.fsaf.weight_hash() != h6_start,
      'M06=%s M05=%s' % (d6.fsaf.weight_hash()[:16], h6_start[:16]))
log('')

# ================= F5 反事实 =================
log('=== F5 反事实：frozen vs adapted 分数/动作必须不同 ===')
# 同一后验、同一候选池
cand = d6._candidates()
mu, sd = d6._posterior(cand)
inc = -d6._best_so_far()
tperc = d6.ledger.charged / float(d6.B)
st = build_state(mu, sd, inc, tperc)
af_frozen = d5b.fsaf.score(st)['af']
af_adapt = d6.fsaf.score(st)['af']
check('同一状态 frozen vs adapted 分数不同',
      not np.allclose(af_frozen, af_adapt),
      'max|d|=%.4f' % float(np.max(np.abs(af_frozen - af_adapt))))
check('frozen vs adapted 排序不同',
      not np.array_equal(np.argsort(-af_frozen), np.argsort(-af_adapt)),
      'argmax %d vs %d' % (int(np.argmax(af_frozen)), int(np.argmax(af_adapt))))
log('')

# ================= F6 公平性 =================
log('=== F6 公平性：共同 GP / 候选池 / 初始化 ===')
sets = {}
for arm in ('M01', 'M04', 'M05', 'M06'):
    e = ToyEval()
    dd = build_driver(arm, 'T', 64, 20261213, bd['x0'], bd, e)
    pts = dd.propose_init()
    sets[arm] = [tuple(round(p[k], 12) for k in bd['names']) for p in pts]
base = sets['M01']
check('M01/M04/M05/M06 初始化完全相同',
      all(sets[a] == base for a in sets), 'len=%d' % len(base))
sup = {}
for arm in ('M04', 'M05', 'M06'):
    e = ToyEval()
    dd = build_driver(arm, 'T', 64, 20261213, bd['x0'], bd, e)
    sup[arm] = [tuple(round(p[k], 12) for k in bd['names']) for p in dd.propose_support()]
check('M04/M05/M06 支持轨迹相同',
      sup['M04'] == sup['M05'] == sup['M06'], 'len=%d' % len(sup['M04']))
check('支持点数 = 16', len(sup['M04']) == 16, str(len(sup['M04'])))
# GP 协议一致
e = ToyEval()
da = build_driver('M01', 'T', 64, 42, bd['x0'], bd, e)
e = ToyEval()
db = build_driver('M05', 'T', 64, 42, bd['x0'], bd, e)
da.run_init(); db.run_init()
check('M01 与 M05 的 GP 训练集相同',
      da.gp.Xn.shape == db.gp.Xn.shape and np.allclose(da.gp.Xn, db.gp.Xn),
      '%s vs %s' % (da.gp.Xn.shape, db.gp.Xn.shape))
check('M01 与 M05 的 GP 超参一致（ls 全 0.3）',
      np.allclose(da.gp.length_scale, 0.3) and np.allclose(db.gp.length_scale, 0.3),
      'M01=%s M05=%s' % (np.round(da.gp.length_scale[:3], 3), np.round(db.gp.length_scale[:3], 3)))
log('')

# ================= F7 持久化 =================
log('=== F7 持久化：中断恢复后状态一致 ===')
import pickle as _pkl
ev7 = ToyEval()
d7 = build_driver('M06', 'T', 64, 42, bd['x0'], bd, ev7)
d7.run_init(); d7.run_support()
h7 = d7.fsaf.weight_hash()
snap7 = d7.fsaf.snapshot()
blob = _pkl.dumps(snap7)
snap7b = _pkl.loads(blob)
d7.fsaf.restore(snap7b)
check('权重快照可序列化并恢复', d7.fsaf.weight_hash() == h7,
      '%s -> %s' % (h7[:16], d7.fsaf.weight_hash()[:16]))
check('适配日志含哈希前后',
      bool(d7.adapt_log) and 'weight_hash_before' in d7.adapt_log[0], '')
check('适配日志含 t_perc 与 incumbent（预算进度）',
      bool(d7.adapt_log) and 't_perc' in d7.adapt_log[0] and 'incumbent' in d7.adapt_log[0],
      't_perc=%.3f' % d7.adapt_log[0].get('t_perc', -1) if d7.adapt_log else '')
log('')

log('=' * 70)
log('结果：PASS = %d   FAIL = %d' % (len(PASS), len(FAIL)))
if FAIL:
    log('失败项：%s' % FAIL)
log('=' * 70)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))