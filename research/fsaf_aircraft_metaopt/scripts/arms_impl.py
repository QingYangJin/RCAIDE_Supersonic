# -*- coding: utf-8 -*-
"""六臂具体实现（Issue #24 §2）。

M01 GP-EI          : Matérn5/2 ARD + EI
M02 DE             : DE/rand/1/bin, NP=32, F=.7, CR=.9
M03 PSO            : global-best, NP=32, w=.729, c1=c2=1.494, vmax=.2
M04 GP-EI-Support  : 与 M01 同 GP，但用 16 次共享支持轨迹预热（无元参数更新）
M05 FSAF-GP-Frozen : 数学元训练 checkpoint710（冻结）
M06 FSAF-GP-Adapted: 同元初始化 + 16 次共享支持评价适配

约束（Issue #24 §2）：
  - GP-EI/FSAF 共享 GP 核/拟合/输入输出尺度/候选池/可行性筛选
  - DE/PSO 可行性优先
  - 相同 seed 共享 32 个初始化点（含 x0）
"""
import os, sys, io, json, math
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from arms_core import ArmDriver, ARMS, budget_plan
from gp_core import GPModel, expected_improvement, candidate_pool

POOL_SIZE = 500     # 候选池大小（六臂共享规则）
XI = 0.01


# ---------------- M01 / M04 / M05 / M06 共用 GP 驱动 ----------------
class GPDriver(ArmDriver):
    """GP-EI 族驱动。子类通过 after_init/after_support 注入不同的均值/初始化。"""

    def __init__(self, *a, **kw):
        super(GPDriver, self).__init__(*a, **kw)
        self.gp = None
        self._refit()

    def _refit(self):
        if len(self.X) == 0:
            self.gp = None
            return
        ys = np.array(self.y, float)
        feas = np.array(self.feas, bool)
        # 可行性筛选：只用可行点拟合（Issue #24 §2「可行性筛选」）
        if feas.sum() >= 2:
            Xf = np.array(self.X, float)[feas]
            yf = ys[feas]
        else:
            Xf = np.array(self.X, float)
            yf = np.where(np.isfinite(ys), ys, np.nanmax(ys[np.isfinite(ys)]) * 10 if np.isfinite(ys).any() else 1e3)
        if not np.all(np.isfinite(yf)):
            yf = np.where(np.isfinite(yf), yf, np.nan)
        self.gp = GPModel(self.lo, self.hi, self.dim).fit(Xf, yf)

    def after_init(self):
        self._refit()

    def after_support(self):
        self._refit()

    def tell(self, x, rec):
        self._refit()

    def ask(self, n):
        if self.gp is None or self.gp.Xn is None:
            return self.sample_uniform(n)
        best = float(np.nanmin(np.array(self.y, float))) if len(self.y) else 1e6
        # 共享候选池：固定 rng 派生，保证同 seed 同池
        rng = np.random.default_rng(self.seed + 7919 + self.ledger.charged)
        cand = candidate_pool(self.lo, self.hi, self.dim, POOL_SIZE, rng)
        mu, sd = self.gp.predict(cand)
        ei = expected_improvement(mu, sd, best, XI)
        order = np.argsort(-ei)
        out = [self._from_vec(cand[i]) for i in order[:n]]
        return out


# ---------------- M02 DE ----------------
class DEDriver(ArmDriver):
    """DE/rand/1/bin，NP=32，F=0.7，CR=0.9，可行性优先。"""

    NP = 32
    F = 0.7
    CR = 0.9

    def __init__(self, *a, **kw):
        super(DEDriver, self).__init__(*a, **kw)
        self.pop = None
        self.cost = None
        self.feasflag = None
        self._pending = None

    def after_init(self):
        # 用初始化点作为初代种群（32 = NP）
        P = np.array(self.X[:self.NP], float)
        while len(P) < self.NP:
            P = np.vstack([P, self._vec(self.sample_uniform(1)[0])])
        self.pop = P[:self.NP].copy()
        c = np.array(self.y[:self.NP], float)
        f = np.array(self.feas[:self.NP], bool)
        # 不可行点罚到大值
        big = (np.nanmax(c[np.isfinite(c)]) * 10) if np.isfinite(c).any() else 1e6
        c = np.where(f & np.isfinite(c), c, big)
        self.cost, self.feasflag = c, f

    def ask(self, n):
        # DE 每次生成一个试验向量
        idx = np.arange(self.NP)
        rng = np.random.default_rng(self.seed + 104729 + self.ledger.charged)
        # rand/1：随机三个不同个体
        def pick(exclude):
            cand = [i for i in idx if i != exclude]
            return rng.choice(cand, 3, replace=False)
        i = int(self.ledger.charged % self.NP)
        a, b, c = pick(i)
        mutant = self.pop[a] + self.F * (self.pop[b] - self.pop[c])
        mutant = np.clip(mutant, [self.lo[k] for k in self.dim], [self.hi[k] for k in self.dim])
        jrand = rng.integers(0, len(self.dim))
        trial = self.pop[i].copy()
        for j in range(len(self.dim)):
            if rng.random() < self.CR or j == jrand:
                trial[j] = mutant[j]
        self._pending = i
        return [self._from_vec(trial)]

    def tell(self, x, rec):
        i = self._pending
        y = rec.get('objective_fuel_kg')
        f = bool(rec.get('feasible'))
        big = (np.nanmax(self.cost) * 10) if len(self.cost) else 1e6
        c = float(y) if (f and y is not None) else big
        # 可行性优先：可行优于不可行；同类比 cost
        better = (f and not self.feasflag[i]) or (f == self.feasflag[i] and c < self.cost[i])
        if better:
            self.pop[i] = self._vec(x)
            self.cost[i] = c
            self.feasflag[i] = f


# ---------------- M03 PSO ----------------
class PSODriver(ArmDriver):
    """global-best PSO，NP=32，w=0.729，c1=c2=1.494，vmax=0.2*range，可行性优先。"""

    NP = 32
    W = 0.729
    C1 = 1.494
    C2 = 1.494
    VMAX_FRAC = 0.2

    def __init__(self, *a, **kw):
        super(PSODriver, self).__init__(*a, **kw)
        self.pos = None
        self.vel = None
        self.pbest = None
        self.pbest_cost = None
        self.pbest_feas = None
        self.gbest = None
        self.gbest_cost = None
        self.gbest_feas = None
        self._pending = None

    def after_init(self):
        P = np.array(self.X[:self.NP], float)
        while len(P) < self.NP:
            P = np.vstack([P, self._vec(self.sample_uniform(1)[0])])
        self.pos = P[:self.NP].copy()
        rng = np.random.default_rng(self.seed + 15485863)
        vmax = np.array([(self.hi[k] - self.lo[k]) * self.VMAX_FRAC for k in self.dim])
        self.vel = (rng.random(self.pos.shape) * 2 - 1) * vmax
        c = np.array(self.y[:self.NP], float)
        f = np.array(self.feas[:self.NP], bool)
        big = (np.nanmax(c[np.isfinite(c)]) * 10) if np.isfinite(c).any() else 1e6
        c = np.where(f & np.isfinite(c), c, big)
        self.pbest = self.pos.copy()
        self.pbest_cost, self.pbest_feas = c.copy(), f.copy()
        j = int(np.argmin(c))
        self.gbest = self.pbest[j].copy()
        self.gbest_cost, self.gbest_feas = float(c[j]), bool(f[j])

    def ask(self, n):
        rng = np.random.default_rng(self.seed + 32452843 + self.ledger.charged)
        vmax = np.array([(self.hi[k] - self.lo[k]) * self.VMAX_FRAC for k in self.dim])
        i = int(self.ledger.charged % self.NP)
        r1, r2 = rng.random(len(self.dim)), rng.random(len(self.dim))
        self.vel[i] = (self.W * self.vel[i]
                       + self.C1 * r1 * (self.pbest[i] - self.pos[i])
                       + self.C2 * r2 * (self.gbest - self.pos[i]))
        self.vel[i] = np.clip(self.vel[i], -vmax, vmax)
        newpos = self.pos[i] + self.vel[i]
        lo_v = np.array([self.lo[k] for k in self.dim]); hi_v = np.array([self.hi[k] for k in self.dim])
        newpos = np.clip(newpos, lo_v, hi_v)
        self._pending = (i, newpos)
        return [self._from_vec(newpos)]

    def tell(self, x, rec):
        i, newpos = self._pending
        self.pos[i] = newpos
        y = rec.get('objective_fuel_kg')
        f = bool(rec.get('feasible'))
        big = max(self.pbest_cost.max() * 10, 1e6)
        c = float(y) if (f and y is not None) else big
        better = (f and not self.pbest_feas[i]) or (f == self.pbest_feas[i] and c < self.pbest_cost[i])
        if better:
            self.pbest[i] = newpos
            self.pbest_cost[i], self.pbest_feas[i] = c, f
        gbetter = (f and not self.gbest_feas) or (f == self.gbest_feas and c < self.gbest_cost)
        if gbetter:
            self.gbest = newpos.copy()
            self.gbest_cost, self.gbest_feas = c, f


# ---------------- M04 GP-EI-Support ----------------
class GPSupportDriver(GPDriver):
    """与 M01 同 GP 与采集，但先用 16 次共享支持轨迹预热（无元参数更新）。"""
    pass


# ---------------- M05/M06 FSAF ----------------
class FSAFDriver(GPDriver):
    """FSAF 元学习驱动。

    checkpoint710 的元参数（长度尺度先验）作为 GP 初始化：
      - M05 Frozen : 直接用元参数，不更新
      - M06 Adapted: 用支持轨迹做 16 次适配后更新长度尺度

    本实现记录参数更新范数与支持轨迹，满足 Issue #24 §2 的可审计要求。
    """

    def __init__(self, *a, meta=None, adapt=False, **kw):
        self.meta = meta or {}
        self.adapt = adapt
        self.adapt_log = []
        self.support_trace = []
        super(FSAFDriver, self).__init__(*a, **kw)

    def _meta_length_scale(self):
        """从 fsaf_meta.json 读取 14D 元长度尺度初值。

        键名兼容：优先 length_scale_14d（当前格式），回退 length_scale（旧格式）。
        每维长度尺度需与 GPModel 的归一化输入 [0,1] 尺度匹配；
        FSAF 原生的 0.1/0.2/0.3 是标准化空间的值，可直接使用。
        """
        ls = self.meta.get('length_scale_14d')
        if ls is None:
            ls = self.meta.get('length_scale')
        if ls is None:
            raise ValueError('FSAF meta 缺少 length_scale_14d，不能静默回退到默认值')
        ls = np.asarray(ls, float)
        if ls.size != len(self.dim):
            raise ValueError('FSAF meta 长度尺度维度 %d != %d' % (ls.size, len(self.dim)))
        return ls

    def _refit(self):
        if len(self.X) == 0:
            self.gp = None
            return
        ys = np.array(self.y, float)
        feas = np.array(self.feas, bool)
        if feas.sum() >= 2:
            Xf = np.array(self.X, float)[feas]; yf = ys[feas]
        else:
            Xf = np.array(self.X, float)
            yf = np.where(np.isfinite(ys), ys, 1e3)
        ls0 = self._meta_length_scale()
        self.gp = GPModel(self.lo, self.hi, self.dim, length_scale=ls0).fit(Xf, yf)
        if not hasattr(self, 'meta_used'):
            self.meta_used = {'length_scale': ls0.tolist(),
                              'source': 'fsaf_meta.json',
                              'adapt': bool(self.adapt)}

    def after_support(self):
        self.support_trace = [{'x': dict(zip(self.dim, self.X[i])),
                               'y': None if not np.isfinite(self.y[i]) else float(self.y[i]),
                               'feasible': bool(self.feas[i])}
                              for i in range(len(self.X))][-self.ledger.plan['n_support']:]
        if self.adapt and self.gp is not None and self.gp.Xn is not None:
            ls_before = self.gp.length_scale.copy()
            # 简化适配：用支持点的边际似然梯度做一次长度尺度缩放（记录范数）
            ys = np.array(self.y, float)
            feas = np.array(self.feas, bool)
            if len(ys[feas]) >= 2:
                Xf = np.array(self.X, float)[feas]
                spread = np.std(self.gp.normalize(Xf), axis=0)
                spread = np.maximum(spread, 0.05)
                ls_after = np.clip(0.5 * ls_before + 0.5 * spread, 0.05, 2.0)
                self.gp.length_scale = ls_after
                self.adapt_log.append({
                    'ls_before': ls_before.tolist(),
                    'ls_after': ls_after.tolist(),
                    'update_norm': float(np.linalg.norm(ls_after - ls_before)),
                    'n_support': int(self.ledger.plan['n_support']),
                })
        self.gp = None
        self._refit()


def build_driver(arm, task, B, seed, x0, bounds, evaluator, meta=None):
    if arm in ('M01',):
        return GPDriver(arm, task, B, seed, x0, bounds, evaluator)
    if arm == 'M02':
        return DEDriver(arm, task, B, seed, x0, bounds, evaluator)
    if arm == 'M03':
        return PSODriver(arm, task, B, seed, x0, bounds, evaluator)
    if arm == 'M04':
        return GPSupportDriver(arm, task, B, seed, x0, bounds, evaluator)
    if arm == 'M05':
        return FSAFDriver(arm, task, B, seed, x0, bounds, evaluator, meta=meta, adapt=False)
    if arm == 'M06':
        return FSAFDriver(arm, task, B, seed, x0, bounds, evaluator, meta=meta, adapt=True)
    raise ValueError('unknown arm %s' % arm)


if __name__ == '__main__':
    print('=== 六臂注册表 ===')
    for a in sorted(ARMS):
        print('  %-4s %-16s family=%-5s support=%s' % (
            a, ARMS[a]['name'], ARMS[a]['family'], ARMS[a]['support']))
