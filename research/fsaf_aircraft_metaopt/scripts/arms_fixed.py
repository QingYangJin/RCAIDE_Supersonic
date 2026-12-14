# -*- coding: utf-8 -*-
"""六臂修正版（Issue #25 §2/§3）：M05/M06 使用真实 FSAF Q 网络，禁止 EI 替代。

与旧版（arms_impl.py，已作废）的差异：
  旧 M05/M06: 继承 GPDriver.ask -> GP 后验 -> expected_improvement -> argsort(-ei)
              所谓 FSAF 仅把 params_710 的 lengthScale 当 ARD 长度尺度初值
  新 M05/M06: 独立 ask -> GP 后验 -> build_state(4维) -> policy_net+value_net -> af -> argmax
              EI 完全不参与 FSAF 决策

M04 保留为 GP-EI + 支持轨迹（真实的 EI 对照臂）。
M01/M02/M03 沿用旧实现（GP-EI / DE / PSO），但 GP 协议与 FSAF 臂对齐。
"""
import os, sys, io, json, math
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from arms_core import ArmDriver, ARMS, budget_plan, N_INIT, N_SUPPORT
from gp_core import GPModel, expected_improvement, candidate_pool
from fsaf_policy import FSAFPolicy, build_state, FSAFWeightError
from fsaf_svgd import SVGDMetaAdapter, INNER_LR, N_PARTICLES

POOL_SIZE = 500
XI = 0.01


# ============ GP 公共层（M01/M04/M05/M06 完全一致）============
class GPBase(ArmDriver):
    """GP 后验 + 共享候选池。子类只实现如何把后验转成采集分数。"""

    def __init__(self, *a, **kw):
        super(GPBase, self).__init__(*a, **kw)
        self.gp = None
        self._refit()

    def _feasible_training(self):
        ys = np.array(self.y, float)
        feas = np.array(self.feas, bool)
        if feas.sum() >= 2:
            return np.array(self.X, float)[feas], ys[feas]
        X = np.array(self.X, float)
        yf = np.where(np.isfinite(ys), ys, 1e3)
        return X, yf

    def _refit(self):
        if len(self.X) == 0:
            self.gp = None
            return
        Xf, yf = self._feasible_training()
        self.gp = GPModel(self.lo, self.hi, self.dim).fit(Xf, yf)

    def after_init(self):
        self._refit()

    def after_support(self):
        self._refit()

    def tell(self, x, rec):
        self._refit()

    def _candidates(self):
        rng = np.random.default_rng(self.seed + 7919 + self.ledger.charged)
        return candidate_pool(self.lo, self.hi, self.dim, POOL_SIZE, rng)

    def _posterior(self, cand):
        mu, sd = self.gp.predict(cand)
        return mu, sd

    def _best_so_far(self):
        """目标是最小化油耗；FSAF 原版是最大化语义，故取负号。"""
        ys = [v for v in self.y if np.isfinite(v)]
        return float(min(ys)) if ys else 1e6


# ============ M01 / M04：GP-EI ============
class GPEIDriver(GPBase):
    """GP-EI 对照臂（EI 采集）。"""

    def ask(self, n):
        if self.gp is None or self.gp.Xn is None:
            return self.sample_uniform(n)
        cand = self._candidates()
        mu, sd = self._posterior(cand)
        best = self._best_so_far()
        ei = expected_improvement(mu, sd, best, XI)
        order = np.argsort(-ei)
        return [self._from_vec(cand[i]) for i in order[:n]]


class GPSupportDriver(GPEIDriver):
    """M04：与 M01 完全相同的 EI 逻辑，但先跑 16 次共享支持轨迹。"""
    pass


# ============ M05 / M06：真实 FSAF ============
class FSAFDriver(GPBase):
    """真实 FSAF：policy_net + value_net 决定采集分数，不使用 EI。

    adapt=False -> M05 Frozen：权重全程冻结，after_init/after_support/tell 前后哈希不变
    adapt=True  -> M06 Adapted：在 16 次支持轨迹后做一次真实梯度更新，
                   更新后的权重持久保存在 self.fsaf 中，不被 _refit 重置
    """

    def __init__(self, *a, **kw):
        self.adapt = kw.pop('adapt', False)
        self.ckpt_dir = kw.pop('ckpt_dir', None)
        self._fsaf = None
        self._init_hash = None
        self.adapt_log = []
        self.support_trace = []
        self.decision_log = []
        super(FSAFDriver, self).__init__(*a, **kw)

    @property
    def fsaf(self):
        if self._fsaf is None:
            self._fsaf = FSAFPolicy(self.ckpt_dir)
            self._init_hash = self._fsaf.weight_hash()
        return self._fsaf

    # ---- 决策：完全不用 EI ----
    def ask(self, n):
        if self.gp is None or self.gp.Xn is None:
            return self.sample_uniform(n)
        cand = self._candidates()
        mu, sd = self._posterior(cand)
        # 原版最大化语义：incumbent = max(Y)；我们的 Y 是最小化油耗，取负
        incumbent = -self._best_so_far()
        t_perc = self.ledger.charged / float(self.B)
        states = build_state(mu, sd, incumbent, t_perc)
        sc = self.fsaf.score(states)
        af = sc['af']
        order = np.argsort(-af)   # 最大化 af
        self.decision_log.append({
            'charged': self.ledger.charged,
            't_perc': t_perc, 'incumbent': incumbent,
            'af_top5': [float(af[i]) for i in order[:5]],
            'af_std': float(np.std(af)),
            'value': sc['value'],
            'weight_hash': self.fsaf.weight_hash()[:16],
            'method': 'FSAF-Q-NET',
        })
        return [self._from_vec(cand[i]) for i in order[:n]]

    # ---- M05：冻结，哈希必须不变 ----
    def after_init(self):
        self._refit()
        if not self.adapt:
            h = self.fsaf.weight_hash()
            assert h == self._init_hash, 'M05 权重在 after_init 后被改动！'

    def after_support(self):
        self.support_trace = [
            {'x': dict(zip(self.dim, self.X[i])),
             'y': None if not np.isfinite(self.y[i]) else float(self.y[i]),
             'feasible': bool(self.feas[i])}
            for i in range(max(0, len(self.X) - N_SUPPORT), len(self.X))]
        if self.adapt:
            self._adapt_from_support()
        self._refit()
        if not self.adapt:
            h = self.fsaf.weight_hash()
            assert h == self._init_hash, 'M05 权重在 after_support 后被改动！'

    def tell(self, x, rec):
        self._refit()
        if not self.adapt:
            h = self.fsaf.weight_hash()
            assert h == self._init_hash, 'M05 权重在 tell 后被改动！'

    # ---- M06：真实 SVGD 元适配 ----
    def _adapt_from_support(self):
        """在 16 次已付费支持观测上执行原版 SVGD 内循环（fsaf/RL/DQN.py:447-509）。

        - 从 theta_710 (5, 243202) 出发
        - 每粒子展开权重、算 policy_net 的 MSE 梯度
        - K, gradK = svgd_kernel(theta)
        - theta = theta - inner_lr * (K @ G - gradK) / n_params
        - 粒子均值写回 policy_net，持久保存在 self._fsaf 中

        GP 完全不参与适配，_refit 也不会触碰网络权重。
        """
        n = len(self.X)
        if n < 2:
            self.adapt_log.append({'skipped': 'support 样本不足'})
            return
        idx = list(range(max(0, n - N_SUPPORT), n))
        Xs = np.array([self.X[i] for i in idx], float)
        ys = np.array([self.y[i] for i in idx], float)
        feas = np.array([self.feas[i] for i in idx], bool)
        keep = feas & np.isfinite(ys)
        if keep.sum() < 2:
            self.adapt_log.append({'skipped': '可行样本不足'})
            return
        Xs, ys = Xs[keep], ys[keep]

        mu, sd = self.gp.predict(Xs)
        y_best = float(np.min(ys))
        incumbent = -y_best
        t_perc = self.ledger.charged / float(self.B)
        states = build_state(mu, sd, incumbent, t_perc)
        targets = -(ys - y_best)

        h_before = self.fsaf.weight_hash()
        ad = SVGDMetaAdapter(self.fsaf, ckpt_dir=self.ckpt_dir)
        try:
            info = ad.adapt(states, targets, inner_lr=INNER_LR, n_steps=1)
        except Exception as e:
            self.adapt_log.append({'skipped': 'SVGD 失败: %s' % str(e)[:120]})
            return
        h_after = self.fsaf.weight_hash()
        info.update({
            'kind': 'SVGD_meta_adapt',
            'weight_hash_before': h_before[:16],
            'weight_hash_after': h_after[:16],
            'weights_changed': h_before != h_after,
            't_perc': t_perc,
            'incumbent': incumbent,
        })
        self.adapt_log.append(info)

def build_driver(arm, task, B, seed, x0, bounds, evaluator, meta=None, ckpt_dir=None):
    """工厂。M05/M06 需要 PyTorch；缺失时直接报错，不回退。"""
    if arm == 'M01':
        return GPEIDriver(arm, task, B, seed, x0, bounds, evaluator)
    if arm == 'M02':
        from arms_impl import DEDriver
        return DEDriver(arm, task, B, seed, x0, bounds, evaluator)
    if arm == 'M03':
        from arms_impl import PSODriver
        return PSODriver(arm, task, B, seed, x0, bounds, evaluator)
    if arm == 'M04':
        return GPSupportDriver(arm, task, B, seed, x0, bounds, evaluator)
    if arm == 'M05':
        return FSAFDriver(arm, task, B, seed, x0, bounds, evaluator,
                          adapt=False, ckpt_dir=ckpt_dir)
    if arm == 'M06':
        return FSAFDriver(arm, task, B, seed, x0, bounds, evaluator,
                          adapt=True, ckpt_dir=ckpt_dir)
    raise ValueError('unknown arm %s' % arm)


if __name__ == '__main__':
    print('=== 修正版六臂注册 ===')
    for a in sorted(ARMS):
        print('  %-4s %-16s' % (a, ARMS[a]['name']))