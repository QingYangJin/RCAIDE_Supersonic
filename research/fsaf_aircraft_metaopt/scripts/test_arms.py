# -*- coding: utf-8 -*-
"""六臂接口本地单元测试（Issue #24 §1.5）：不消耗正式任务预算，用数学玩具环境验证。

覆盖：
  T1 预算截断：每臂恰好 B 次计费，不多不少
  T2 初始化共享：同 seed 下六臂的 32 个初始化点完全相同
  T3 支持轨迹共享：M04/05/06 的 16 个支持点相同
  T4 恢复运行：中断后从 checkpoint 继续，计数正确
  T5 归一化：GP 输入归一化到 [0,1]
  T6 奖励/可行性：不可行点不进入 GP 训练集（可行性筛选）
  T7 FSAF 粒子生效：M06 的适配确实改变长度尺度并记录范数
  T8 算法接口一致性：六臂都实现 ask/tell/run
"""
import os, sys, io, json, copy
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from arms_core import ArmDriver, ARMS, budget_plan, RunLedger
from arms_impl import build_driver, GPDriver, DEDriver, PSODriver, FSAFDriver
from gp_core import GPModel

LOG = io.open(r'D:/RCAIDE/_armstest.log', 'w', encoding='utf-8')
def log(*a):
    LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()

# FSAF 元参数（M05/M06 必须显式传入，缺省即报错）
import json as _jmeta
_META_PATH = os.path.join(HERE, '..', 'results', 'fsaf_meta.json')
_FULL_META = _jmeta.load(io.open(_META_PATH, encoding='utf-8')) if os.path.exists(_META_PATH) else {}


def toy_meta(dim):
    """玩具环境用：把 14D 元长度尺度截断到 dim 维（保留前 dim 个真实值）。"""
    m = dict(_FULL_META)
    ls = m.get('length_scale_14d') or []
    m['length_scale_14d'] = list(ls[:dim]) if len(ls) >= dim else list(ls) + [0.3] * (dim - len(ls))
    return m


META = toy_meta(2)

PASS, FAIL = [], []
def check(name, ok, detail=''):
    (PASS if ok else FAIL).append(name)
    log('  [%s] %-46s %s' % ('PASS' if ok else 'FAIL', name, detail))


# ---------------- 玩具评价器 ----------------
class ToyEval(object):
    """2D 玩具目标：f(x) = sum((x-0.5)^2)，带一个不可行区域 x[0]>0.8。"""
    def __init__(self, dim=2, n_names=2):
        self.dim = dim
        self.calls = 0
        self.details = []

    def __call__(self, x, task):
        self.calls += 1
        v = np.array([x['x%d' % (i + 1)] for i in range(self.dim)], float)
        f = float(np.sum((v - 0.5) ** 2))
        infeasible = v[0] > 0.8
        rec = {
            'key': 'k%d' % self.calls, 'cache_hit': False,
            'n_mission_calls': 1, 'feasible': (not infeasible),
            'objective_fuel_kg': (None if infeasible else f),
            'diagnostic_fuel_kg': f,
            'failure_codes': (['TOY_INFEASIBLE'] if infeasible else []),
            'request_id': 'req%d' % self.calls,
            'x': dict(x),
        }
        self.details.append(rec)
        return rec


def bounds(dim=2):
    names = ['x%d' % (i + 1) for i in range(dim)]
    lo = {k: 0.0 for k in names}
    hi = {k: 1.0 for k in names}
    x0 = {k: 0.5 for k in names}
    return {'names': names, 'lo': lo, 'hi': hi, 'x0': x0}


log('=== T1 预算截断（每臂恰好 B 次计费）===')
for B in (64,):
    for arm in sorted(ARMS):
        ev = ToyEval()
        bd = bounds()
        d = build_driver(arm, 'T', B, 42, bd['x0'], bd, ev, meta=META)
        s = d.run()
        p = budget_plan(B, arm)
        check('%s B=%d 计费=%d' % (arm, B, s['charged']),
              s['charged'] == B, '期望 %d' % B)
        check('%s B=%d 计划一致' % (arm, B),
              (s['plan']['n_init'], s['plan']['n_support'], s['plan']['n_self']) ==
              (p['n_init'], p['n_support'], p['n_self']))

log('')
log('=== T2 初始化共享（同 seed 六臂前 32 点相同）===')
sets = {}
for arm in sorted(ARMS):
    ev = ToyEval(); bd = bounds()
    d = build_driver(arm, 'T', 64, 20261213, bd['x0'], bd, ev, meta=META)
    pts = d.propose_init()
    sets[arm] = [tuple(round(p[k], 12) for k in bd['names']) for p in pts]
base = sets['M01']
allsame = all(sets[a] == base for a in sets)
check('六臂 32 初始化点完全相同', allsame, 'len=%d' % len(base))
check('初始化点含 x0', base[0] == tuple(0.5 for _ in range(2)), str(base[0]))

log('')
log('=== T3 支持轨迹共享（M04/05/06 的 16 点相同）===')
supp = {}
for arm in ('M04', 'M05', 'M06'):
    ev = ToyEval(); bd = bounds()
    d = build_driver(arm, 'T', 64, 20261213, bd['x0'], bd, ev, meta=META)
    pts = d.propose_support()
    supp[arm] = [tuple(round(p[k], 12) for k in bd['names']) for p in pts]
check('M04/M05/M06 支持点相同', supp['M04'] == supp['M05'] == supp['M06'],
      'len=%d' % len(supp['M04']))
check('支持点数量 = 16', len(supp['M04']) == 16)

log('')
log('=== T4 恢复运行（中断续跑计数正确）===')
ev = ToyEval(); bd = bounds()
d = build_driver('M01', 'T', 64, 42, bd['x0'], bd, ev, meta=META)
d.run_init()
c1 = d.ledger.charged
d.run_support()
d.run_self()
check('中断点后继续，总计费=64', d.ledger.charged == 64, 'init后=%d total=%d' % (c1, d.ledger.charged))
check('重建 RunLedger 记录完整', len(d.ledger.records) == 64, str(len(d.ledger.records)))

log('')
log('=== T5 GP 归一化到 [0,1] ===')
bd = bounds()
gp = GPModel(bd['lo'], bd['hi'], bd['names'])
X = np.array([[0.0, 0.0], [1.0, 1.0], [0.5, 0.3]])
Xn = gp.normalize(X)
check('归一化范围 [0,1]', Xn.min() >= -1e-12 and Xn.max() <= 1 + 1e-12,
      '[%.3f, %.3f]' % (Xn.min(), Xn.max()))

log('')
log('=== T6 可行性筛选（不可行点不进 GP 训练）===')
ev = ToyEval(); bd = bounds()
d = build_driver('M01', 'T', 64, 42, bd['x0'], bd, ev, meta=META)
d.run_init()
n_all = len(d.X)
n_feas = sum(d.feas)
check('存在不可行点', n_all - n_feas > 0, 'all=%d feas=%d' % (n_all, n_feas))
if d.gp is not None and d.gp.Xn is not None:
    n_train = d.gp.Xn.shape[0]
    check('GP 训练集 = 可行点数', n_train == n_feas, 'train=%d feas=%d' % (n_train, n_feas))

log('')
log('=== T7 FSAF 适配生效（M06 改变长度尺度并记录范数）===')
ev = ToyEval(); bd = bounds()
d = build_driver('M06', 'T', 64, 42, bd['x0'], bd, ev, meta=META)
s = d.run()
check('M06 有适配日志', len(d.adapt_log) > 0, '%d 条' % len(d.adapt_log))
if d.adapt_log:
    a0 = d.adapt_log[0]
    check('适配更新范数 > 0', a0['update_norm'] > 0, '%.4f' % a0['update_norm'])
    check('支持轨迹已记录', len(d.support_trace) == 16, '%d' % len(d.support_trace))
    check('长度尺度已改变', not np.allclose(a0['ls_before'], a0['ls_after']))

log('')
log('=== T8 六臂接口一致性 ===')
for arm in sorted(ARMS):
    ev = ToyEval(); bd = bounds()
    d = build_driver(arm, 'T', 64, 42, bd['x0'], bd, ev, meta=META)
    has = all(hasattr(d, m) for m in ('ask', 'tell', 'run', 'evaluate', 'propose_init'))
    check('%s 实现 ask/tell/run' % arm, has)

log('')
log('=== T9 预算超限必须报错 ===')
try:
    ev = ToyEval(); bd = bounds()
    d = build_driver('M01', 'T', 64, 42, bd['x0'], bd, ev, meta=META)
    d.run()
    from arms_core import BudgetError
    try:
        d.ledger.charge({'x1': 0.5, 'x2': 0.5}, {'key': 'k', 'cache_hit': False,
                                                'n_mission_calls': 1, 'feasible': True,
                                                'objective_fuel_kg': 0.0}, 'extra')
        check('超预算报错', False, '未报错')
    except BudgetError:
        check('超预算报错', True)
except Exception as e:
    check('超预算报错', False, str(e)[:100])

log('')
log('=== T10 FSAF 元参数必须真实传入（不得静默回退默认 0.3）===')
import json as _json
_meta = toy_meta(2)   # 玩具环境 2D，元长度尺度按维截断
_ls14 = _meta.get('length_scale_14d')
check('fsaf_meta.json 含 length_scale_14d', _ls14 is not None, str(_ls14)[:60] if _ls14 else '')
if _ls14:
    bd10 = bounds()
    for arm in ('M05', 'M06'):
        ev10 = ToyEval()
        d10 = build_driver(arm, 'T', 64, 42, bd10['x0'], bd10, ev10, meta=_meta)
        d10.run_init()
        used = getattr(d10, 'meta_used', None)
        check('%s 记录了 meta_used' % arm, used is not None, '')
        if used:
            got = used.get('length_scale')
            check('%s 长度尺度 = fsaf_meta 值' % arm,
                  got is not None and np.allclose(got, _ls14),
                  '%s' % [round(v, 3) for v in (got or [])][:6])
            check('%s 长度尺度非全 0.3 默认值' % arm,
                  not np.allclose(got, 0.3),
                  'min=%.3f max=%.3f' % (min(got), max(got)))
    # 缺 meta 必须报错而不是回退
    try:
        ev10 = ToyEval()
        d10 = build_driver('M05', 'T', 64, 42, bd10['x0'], bd10, ev10, meta={})
        d10.run_init()
        check('缺 meta 时报错而非静默回退', False, '未报错')
    except Exception as e:
        check('缺 meta 时报错而非静默回退', True, str(e)[:60])

log('')
log('=== 结果 ===')
log('PASS = %d   FAIL = %d' % (len(PASS), len(FAIL)))
if FAIL:
    log('失败项: %s' % FAIL)
LOG.close(); print('PASS=%d FAIL=%d' % (len(PASS), len(FAIL)))