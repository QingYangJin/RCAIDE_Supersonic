# -*- coding: utf-8 -*-
"""六臂修正版 v2（Issue #25 R1/R2）。

相对 v1 的修正：
  R1.1 目标符号/归一化：统一用 TargetTransform f=(J_ref-J)/s
       特征 = [(J_ref-mu)/s, sigma/s, (J_ref-J_best)/s, charged/B]
  R2.1 M05/M06 同一 theta_710 五粒子元初始化，同一粒子选择规则
  R2.2 适配用真实 loss_fn（含 value_net 梯度）
  R2.4 SVGD 分母用参数张量数（20），不是标量总数
"""
import os, sys, io, json, math
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from arms_core import ArmDriver, ARMS, budget_plan, N_INIT, N_SUPPORT
from gp_core import GPModel, expected_improvement, candidate_pool
from fsaf_policy import FSAFPolicy
from fsaf_svgd import SVGDMetaAdapter, INNER_LR, N_PARTICLES
from target_transform import TargetTransform, calibrate_from_driver

POOL_SIZE = 500
XI = 0.01
ALGO_VERSION = 'fsaf_v2'


class GPBase(ArmDriver):
    def __init__(self, *a, **kw):
        super(GPBase, self).__init__(*a, **kw)
        self.gp = None
        self.tt = None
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
        if self.tt is None and len(yf) >= 2:
            self.tt = TargetTransform.from_paid_points(yf)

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
        return self.gp.predict(cand)

    def _best_so_far(self):
        ys = [v for v in self.y if np.isfinite(v)]
        return float(min(ys)) if ys else 1e6

    def _ensure_tt(self):
        if self.tt is None:
            self.tt = calibrate_from_driver(self)
        return self.tt


class GPEIDriver(GPBase):
    def ask(self, n):
        if self.gp is None or self.gp.Xn is None:
            return self.sample_uniform(n)
        cand = self._candidates()
        mu, sd = self._posterior(cand)
        ei = expected_improvement(mu, sd, self._best_so_far(), XI)
        order = np.argsort(-ei)
        return [self._from_vec(cand[i]) for i in order[:n]]


class GPSupportDriver(GPEIDriver):
    pass


class FSAFDriver(GPBase):
    def __init__(self, *a, **kw):
        self.adapt = kw.pop('adapt', False)
        self.ckpt_dir = kw.pop('ckpt_dir', None)
        self.zero_step = kw.pop('zero_step', False)
        self._fsaf = None
        self._svgd = None
        self._init_particle_hash = None
        self.adapt_log = []
        self.support_trace = []
        self.decision_log = []
        super(FSAFDriver, self).__init__(*a, **kw)

    def _ensure_fsaf(self):
        if self._fsaf is None:
            self._fsaf = FSAFPolicy(self.ckpt_dir)
            self._svgd = SVGDMetaAdapter(self._fsaf, ckpt_dir=self.ckpt_dir)
            self._svgd.load_theta()
            self._svgd.particles_to_net(None)
            self._init_particle_hash = self._particle_hash()
        return self._fsaf

    @property
    def fsaf(self):
        self._ensure_fsaf()
        return self._fsaf

    def _particle_hash(self):
        import hashlib as _h
        if self._svgd is None or self._svgd.theta is None:
            return ''
        hh = _h.sha256()
        hh.update(self._svgd.theta.detach().cpu().numpy().tobytes())
        return hh.hexdigest()

    def _net_hash(self):
        return self.fsaf.weight_hash()

    def ask(self, n):
        if self.gp is None or self.gp.Xn is None:
            return self.sample_uniform(n)
        self._ensure_fsaf()
        tt = self._ensure_tt()
        cand = self._candidates()
        mu, sd = self._posterior(cand)
        t_perc = self.ledger.charged / float(self.B)
        states = tt.build_state(mu, sd, self._best_so_far(), t_perc)
        sc = self.fsaf.score(states)
        af = sc['af']
        order = np.argsort(-af)
        top = int(order[0])
        self.decision_log.append({
            'charged': self.ledger.charged, 't_perc': t_perc,
            'j_best': self._best_so_far(), 'tt': tt.to_dict(),
            'af_top5': [float(af[i]) for i in order[:5]],
            'af_argmax_idx': top,
            'af_argmax_x': {k: float(cand[top][j]) for j, k in enumerate(self.dim)},
            'af_std': float(np.std(af)), 'value': sc['value'],
            'net_hash': self._net_hash()[:16],
            'particle_hash': self._particle_hash()[:16],
            'method': 'FSAF-Q-NET'})
        return [self._from_vec(cand[i]) for i in order[:n]]

    def after_init(self):
        self._ensure_fsaf()
        self._refit()
        self._ensure_tt()
        self._assert_frozen('after_init')

    def after_support(self):
        self._ensure_fsaf()
        n = len(self.X)
        self.support_trace = [
            {'x': dict(zip(self.dim, self.X[i])),
             'y': None if not np.isfinite(self.y[i]) else float(self.y[i]),
             'feasible': bool(self.feas[i])}
            for i in range(max(0, n - N_SUPPORT), n)]
        if self.adapt and not self.zero_step:
            self._svgd_adapt()
        self._refit()
        self._assert_frozen('after_support')

    def tell(self, x, rec):
        self._refit()
        self._assert_frozen('tell')

    def _assert_frozen(self, where):
        if self.adapt and not self.zero_step:
            return
        h = self._particle_hash()
        if self._init_particle_hash and h != self._init_particle_hash:
            raise AssertionError('Frozen 粒子在 %s 后被改动 %s -> %s' % (
                where, self._init_particle_hash[:16], h[:16]))

    def _svgd_adapt(self):
        n = len(self.X)
        if n < 2:
            self.adapt_log.append({'skipped': 'support 不足'})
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
        tt = self._ensure_tt()
        mu, sd = self.gp.predict(Xs)
        j_best = float(np.min(ys))
        t_perc = self.ledger.charged / float(self.B)
        states = tt.build_state(mu, sd, j_best, t_perc)
        targets = tt.f(ys)
        import torch
        import torch.nn.functional as F
        st_t = torch.from_numpy(states.astype(np.float32)).unsqueeze(0)
        tg_t = torch.from_numpy(targets.astype(np.float32)).unsqueeze(1)

        def loss_fn(pid):
            net = self.fsaf.policy_net
            vnet = self.fsaf.value_net
            net.train(); vnet.train()
            logits = net.forward(st_t).squeeze(2).squeeze(0).unsqueeze(1)
            tT = st_t[:, [0], [self.fsaf.t_idx, self.fsaf.T_idx]]
            values = vnet.forward(tT).reshape(-1)[0]
            pred = logits + values - logits.mean()
            loss = F.mse_loss(pred, tg_t)
            params = list(net.parameters()) + list(vnet.parameters())
            return loss, params

        h_before_net = self._net_hash()
        h_before_par = self._particle_hash()
        try:
            diag = self._svgd.adapt(loss_fn, inner_lr=INNER_LR, n_steps=1)
        except Exception as e:
            self.adapt_log.append({'skipped': 'SVGD 失败: %s' % str(e)[:150]})
            return
        diag.update({
            'kind': 'SVGD_meta_adapt_v2',
            'net_hash_before': h_before_net[:16],
            'net_hash_after': self._net_hash()[:16],
            'particle_hash_before': h_before_par[:16],
            'particle_hash_after': self._particle_hash()[:16],
            't_perc': t_perc, 'j_best': j_best,
            'n_support_used': int(len(ys)), 'tt': tt.to_dict()})
        self.adapt_log.append(diag)


def build_driver(arm, task, B, seed, x0, bounds, evaluator, meta=None,
                 ckpt_dir=None, zero_step=False):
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
                          adapt=False, ckpt_dir=ckpt_dir, zero_step=zero_step)
    if arm == 'M06':
        return FSAFDriver(arm, task, B, seed, x0, bounds, evaluator,
                          adapt=True, ckpt_dir=ckpt_dir, zero_step=zero_step)
    raise ValueError('unknown arm %s' % arm)


if __name__ == '__main__':
    print('ALGO_VERSION =', ALGO_VERSION)
    for a in sorted(ARMS):
        print('  %-4s %-16s' % (a, ARMS[a]['name']))