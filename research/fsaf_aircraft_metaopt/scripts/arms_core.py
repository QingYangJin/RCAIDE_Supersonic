# -*- coding: utf-8 -*-
"""六臂统一 ask/evaluate/tell 驱动框架（Issue #24 §2）。

六臂：
  M01 GP-EI            Matérn5/2 ARD + EI
  M02 DE               DE/rand/1/bin, NP=32, F=.7, CR=.9
  M03 PSO              global-best, NP=32, w=.729, c1=c2=1.494, vmax=.2
  M04 GP-EI-Support    共享支持轨迹，无元参数更新
  M05 FSAF-GP-Frozen   checkpoint710 冻结
  M06 FSAF-GP-Adapted  同初始化 + 16 次共享支持评价适配

预算约定（Issue #24 §2）：
  B=64 : M01/02/03 = 32 init + 32 self ; M04/05/06 = 32 init + 16 support + 16 self
  B=256: M01/02/03 = 32 init + 224 self; M04/05/06 = 32 init + 16 support + 208 self

本模块只实现**接口与预算逻辑**；GP 拟合/Kernel/采集函数的具体实现见 gp_core.py。
"""
import os, io, json, time, math, hashlib
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')

# ---------------- 预算契约（Issue #24 §2） ----------------
BUDGETS = [64, 256]


# 固定 32 个共同初始化点（Issue #24 §2「相同 seed 共享32个初始化点（含 x0）」）
N_INIT = 32
# 固定 16 次共享支持评价（M04/05/06）
N_SUPPORT = 16


def budget_plan(B, arm):
    """返回 {n_init, n_support, n_self, total_charged}。

    Issue #24 §2 冻结口径（不随 B 变化）：
      n_init = 32（所有臂相同，含 x0）
      M01/02/03: n_support = 0,  n_self = B - 32
      M04/05/06: n_support = 16, n_self = B - 32 - 16

    对照 #24 §2 原文：
      每个 256 预算：M01/02/03 = 32+224，M04/05/06 = 32+16+208
    """
    if B not in BUDGETS:
        raise ValueError('budget must be one of %s, got %d' % (BUDGETS, B))
    n_init = N_INIT
    if arm in ('M04', 'M05', 'M06'):
        n_support = N_SUPPORT
    else:
        n_support = 0
    n_self = B - n_init - n_support
    if n_self < 0:
        raise ValueError('budget %d too small for arm %s' % (B, arm))
    total = n_init + n_support + n_self
    assert total == B, 'budget mismatch: %d != %d' % (total, B)
    return {'n_init': n_init, 'n_support': n_support, 'n_self': n_self, 'total_charged': total}


ARMS = {
    'M01': {'name': 'GP-EI', 'family': 'gp', 'support': False},
    'M02': {'name': 'DE', 'family': 'de', 'support': False},
    'M03': {'name': 'PSO', 'family': 'pso', 'support': False},
    'M04': {'name': 'GP-EI-Support', 'family': 'gp', 'support': True},
    'M05': {'name': 'FSAF-GP-Frozen', 'family': 'fsaf', 'support': True, 'adapt': False},
    'M06': {'name': 'FSAF-GP-Adapted', 'family': 'fsaf', 'support': True, 'adapt': True},
}


class BudgetError(Exception):
    pass


class RunLedger(object):
    """单臂运行账本：计费与真实新点分开统计。"""

    def __init__(self, arm, task, B, seed, run_id):
        self.arm = arm
        self.task = task
        self.B = B
        self.seed = seed
        self.run_id = run_id
        self.plan = budget_plan(B, arm)
        self.charged = 0
        self.internal_calls = 0
        self.new_points = 0
        self.cache_hits = 0
        self.records = []      # 每次付费评价
        self._seen = set()

    def can_afford(self, n=1):
        return self.charged + n <= self.B

    def charge(self, x, rec, phase):
        """记一次付费评价。无论缓存命中与否都计费（Issue #24 §1.1）。"""
        if not self.can_afford():
            raise BudgetError('arm %s task %s: budget %d exhausted (charged %d)' % (
                self.arm, self.task, self.B, self.charged))
        self.charged += 1
        internal = int(rec.get('n_mission_calls') or 0)
        self.internal_calls += internal
        is_cache = bool(rec.get('cache_hit'))
        if is_cache:
            self.cache_hits += 1
        else:
            self.new_points += 1
        key = rec.get('key')
        if key and key not in self._seen:
            self._seen.add(key)
        row = {
            'run_id': self.run_id, 'arm': self.arm, 'task': self.task,
            'B': self.B, 'seed': self.seed, 'phase': phase,
            'charged_index': self.charged,
            'request_id': rec.get('request_id'),
            'key': key, 'cache_hit': is_cache,
            'internal_mission_calls': internal,
            'feasible': rec.get('feasible'),
            'objective': rec.get('objective_fuel_kg'),
            'diagnostic': rec.get('diagnostic_fuel_kg'),
            'failure_codes': rec.get('failure_codes'),
            'x': rec.get('x'),
        }
        self.records.append(row)
        return row

    def summary(self):
        feas = [r['objective'] for r in self.records if r.get('objective') is not None]
        return {
            'run_id': self.run_id, 'arm': self.arm, 'task': self.task,
            'B': self.B, 'seed': self.seed,
            'plan': self.plan,
            'charged': self.charged,
            'new_points': self.new_points,
            'cache_hits': self.cache_hits,
            'internal_mission_calls': self.internal_calls,
            'n_feasible': len(feas),
            'feasible_rate': len(feas) / max(1, self.charged),
            'best_objective': min(feas) if feas else None,
            'records': self.records,
        }


def make_run_id(arm, task, B, seed):
    return '%s-%s-B%d-s%d-%s' % (arm, task, B, seed,
                                 time.strftime('%Y%m%dT%H%M%S'))


# ---------------- 统一 ask/evaluate/tell ----------------
class ArmDriver(object):
    """所有臂的统一接口。

    子类实现：
      ask(n)     -> list[dict] 请求的候选点（未评价）
      tell(x, rec)             反馈评价结果（可能不可行）
      propose_init() -> list[dict] 32 个共同初始化点（含 x0）
      propose_support() -> list[dict] 16 个共享支持点
    """

    def __init__(self, arm, task, B, seed, x0, bounds, evaluator):
        self.arm = arm
        self.info = ARMS[arm]
        self.task = task
        self.B = B
        self.seed = seed
        self.x0 = dict(x0)
        self.lo = bounds['lo']
        self.hi = bounds['hi']
        self.dim = bounds['names']
        self.evaluate_fn = evaluator
        self.ledger = RunLedger(arm, task, B, seed, make_run_id(arm, task, B, seed))
        self.rng = np.random.default_rng(seed)
        self.X, self.y, self.feas = [], [], []
        self._init_done = self._support_done = False

    # --- 采样基础 ---
    def _clip(self, v):
        return {k: float(np.clip(v[i], self.lo[k], self.hi[k])) for i, k in enumerate(self.dim)}

    def _vec(self, x):
        return np.array([x[k] for k in self.dim], float)

    def _from_vec(self, v):
        return self._clip(v)

    def sample_uniform(self, n, rng=None):
        rng = rng or self.rng
        out = []
        for _ in range(n):
            v = np.array([self.lo[k] + rng.random() * (self.hi[k] - self.lo[k])
                          for k in self.dim], float)
            out.append(self._from_vec(v))
        return out

    # --- 初始化与支持轨迹 ---
    def propose_init(self):
        """32 个共同初始化点（含 x0）。所有臂同 seed 下完全相同。"""
        rng = np.random.default_rng(self.seed)
        pts = [dict(self.x0)]
        pts.extend(self.sample_uniform(self.ledger.plan['n_init'] - 1, rng))
        return pts

    def propose_support(self):
        """16 个共享支持点（M04/05/06 共用）。"""
        rng = np.random.default_rng(self.seed + 991)
        return self.sample_uniform(self.ledger.plan['n_support'], rng)

    # --- 评价与反馈 ---
    def evaluate(self, x, phase):
        rec = self.evaluate_fn(x, self.task)
        self.ledger.charge(x, rec, phase)
        v = self._vec(x)
        self.X.append(v)
        y = rec.get('objective_fuel_kg')
        self.y.append(float(y) if y is not None else np.nan)
        self.feas.append(bool(rec.get('feasible')))
        return rec

    def run_init(self):
        if self._init_done:
            return
        pts = self.propose_init()
        for x in pts:
            self.evaluate(x, 'init')
        self._init_done = True
        self.after_init()

    def run_support(self):
        if not self.info['support'] or self._support_done:
            return
        pts = self.propose_support()
        for x in pts:
            self.evaluate(x, 'support')
        self._support_done = True
        self.after_support()

    def after_init(self):
        pass

    def after_support(self):
        pass

    def run_self(self):
        while self.ledger.charged < self.B:
            xs = self.ask(1)
            if not xs:
                break
            x = xs[0]
            rec = self.evaluate(x, 'self')
            self.tell(x, rec)

    # 子类实现
    def ask(self, n):
        raise NotImplementedError

    def tell(self, x, rec):
        pass

    def run(self):
        t0 = time.time()
        self.run_init()
        self.run_support()
        self.run_self()
        s = self.ledger.summary()
        s['wall_s'] = round(time.time() - t0, 1)
        return s


if __name__ == '__main__':
    # 预算逻辑自检
    print('=== 预算契约自检 ===')
    ok = True
    for B in BUDGETS:
        for arm in sorted(ARMS):
            p = budget_plan(B, arm)
            line = '%-4s B=%-4d init=%-3d support=%-3d self=%-3d total=%-4d' % (
                arm, B, p['n_init'], p['n_support'], p['n_self'], p['total_charged'])
            print(line)
            if p['total_charged'] != B:
                ok = False
    print('全部一致 =', ok)
    print()
    print('=== Issue #24 §2 声明的口径核对 ===')
    # 期望值顺序为 (n_init, n_support, n_self)
    for B, arm, exp_init, exp_sup, exp_self in [
        (64, 'M01', 32, 0, 32), (64, 'M04', 32, 16, 16),
        (256, 'M01', 32, 0, 224), (256, 'M04', 32, 16, 208),
    ]:
        p = budget_plan(B, arm)
        got = (p['n_init'], p['n_support'], p['n_self'])
        print('%-4s B=%-4d 期望 %-14s 实际 %-14s %s' % (
            arm, B, str((exp_init, exp_sup, exp_self)), str(got),
            'OK' if got == (exp_init, exp_sup, exp_self) else 'MISMATCH'))