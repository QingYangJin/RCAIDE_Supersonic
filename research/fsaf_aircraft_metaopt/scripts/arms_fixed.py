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
from fsaf_svgd import SVGDMetaAdapter, INNER_LR, N_PARTICLES, param_layout
from fsaf_ensemble import ParticleEnsemble
from target_transform import TargetTransform, calibrate_from_driver

POOL_SIZE = 500
XI = 0.01
ALGO_VERSION = 'fsaf_v4'
from g2_evaluator import MODEL_TAG
RESULT_NAMESPACE = ALGO_VERSION + '_' + MODEL_TAG   # g2.3.0: arms_fsaf_v4_g230
TD_GAMMA = 0.98
FAIL_PENALTY = -0.1   # 不可行事件的冻结惩罚（最大化语义）
TD_N_STEPS = 1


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
        self._ens = None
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
            # Issue #25 §二 B：五粒子 ensemble 推理，不用参数平均
            names, shapes, total = param_layout(self._fsaf.policy_net, self._fsaf.value_net)
            self._ens = ParticleEnsemble(self._fsaf, names, shapes)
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
        # Issue #25 §二 B：逐粒子前向后平均输出（batchrecorder.py:151-177）
        A, V, mean_af, mean_v = self._ens.score_particles(self._svgd.theta, states)
        order = np.argsort(-mean_af)
        top = int(order[0])
        centered = mean_af - mean_v
        self.decision_log.append({
            'charged': self.ledger.charged, 't_perc': t_perc,
            'j_best': self._best_so_far(), 'tt': tt.to_dict(),
            'af_top5': [float(mean_af[i]) for i in order[:5]],
            'af_argmax_idx': top,
            'af_argmax_x': {k: float(cand[top][j]) for j, k in enumerate(self.dim)},
            'af_std': float(np.std(mean_af)),
            'q_max': float(mean_af.max()),
            'value_mean': float(mean_v),
            'centered_advantage_max': float(centered.max()),
            'per_particle_af_max': [float(A[i].max()) for i in range(A.shape[0])],
            'per_particle_value': [float(v) for v in V],
            'net_hash': self._net_hash()[:16],
            'particle_hash': self._particle_hash()[:16],
            'method': 'FSAF-Q-NET-ENSEMBLE',
            'n_particles': int(A.shape[0])})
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

    def _build_transitions(self):
        """按真实时序构造 16 条因果转移（Issue #25 §1C）。

        第 i 步历史 = 32 共同初始化 + 前 i 个支持评价（全部已付费）。
        GP 只用历史拟合（不含 x_i）。
        候选池把 x_i 放入第 0 槽位，action=0 精确对应。
        t = (32 + i) / B。
        """
        import fsaf_td as TD
        n = len(self.X)
        if n < N_SUPPORT + N_INIT:
            raise ValueError('观测不足: %d < %d' % (n, N_SUPPORT + N_INIT))
        # 前 N_INIT 是共同初始化，接下来 N_SUPPORT 是支持评价
        X_init = self.X[:N_INIT]
        y_init = self.y[:N_INIT]
        f_init = self.feas[:N_INIT]
        X_supp = self.X[N_INIT:N_INIT + N_SUPPORT]
        y_supp = self.y[N_INIT:N_INIT + N_SUPPORT]
        f_supp = self.feas[N_INIT:N_INIT + N_SUPPORT]
        tt = self._ensure_tt()
        from gp_core import GPModel, candidate_pool

        def gp_factory(hX, hy, hf):
            pts = np.array(hX, float)
            ys = np.array([v if v is not None else np.nan for v in hy], float)
            fs = np.array(hf, bool)
            ok = fs & np.isfinite(ys)
            if ok.sum() < 2:
                return None
            return GPModel(self.lo, self.hi, self.dim).fit(pts[ok], ys[ok])

        def cand_factory(i, hX, hy, hf):
            rng = np.random.default_rng(self.seed + 7919 + i)
            return candidate_pool(self.lo, self.hi, self.dim, POOL_SIZE, rng)

        return TD.build_causal_trajectory(
            X_init, y_init, f_init, X_supp, y_supp, f_supp,
            tt, gp_factory, cand_factory, self.B, self.dim,
            fail_penalty=FAIL_PENALTY, gamma=TD_GAMMA, n_steps=TD_N_STEPS)

    def _svgd_adapt(self):
        """真实 TD 适配（Issue #25 §1A/B/C 修正后）。"""
        import torch
        import copy
        import fsaf_td as TD
        try:
            trans = self._build_transitions()
        except Exception as e:
            import traceback
            self.adapt_log.append({
                'status': 'BLOCKED',
                'reason': '因果轨迹构造失败: %s' % str(e)[:200],
                'traceback': traceback.format_exc()[-800:]})
            raise RuntimeError('M06 适配阻塞: %s' % str(e)[:200])
        if len(trans) < 2:
            self.adapt_log.append({'status': 'BLOCKED',
                                   'reason': '转移不足 %d' % len(trans)})
            raise RuntimeError('M06 适配阻塞: 转移不足')
        tt = self._ensure_tt()
        tgt_p = copy.deepcopy(self.fsaf.policy_net)
        tgt_v = copy.deepcopy(self.fsaf.value_net)
        for q in tgt_p.parameters():
            q.requires_grad_(False)
        for q in tgt_v.parameters():
            q.requires_grad_(False)

        def loss_fn(pid):
            net = self.fsaf.policy_net
            vnet = self.fsaf.value_net
            net.train(); vnet.train()
            loss, diag = TD.td_loss_v4(
                net, vnet, tgt_p, tgt_v, trans,
                gamma=TD_GAMMA, n_steps=TD_N_STEPS,
                t_idx=self.fsaf.t_idx, T_idx=self.fsaf.T_idx,
                demo_action_mode='none')
            self._last_td_diag = diag
            return loss, list(net.parameters()) + list(vnet.parameters())

        h_before_net = self._net_hash()
        h_before_par = self._particle_hash()
        try:
            diag = self._svgd.adapt(loss_fn, inner_lr=INNER_LR, n_steps=1)
        except Exception as e:
            import traceback
            self.adapt_log.append({'status': 'BLOCKED',
                                   'reason': 'TD 适配失败: %s' % str(e)[:200],
                                   'traceback': traceback.format_exc()[-800:]})
            raise RuntimeError('M06 适配失败: %s' % str(e)[:200])
        diag.update({
            'status': 'OK',
            'kind': 'SVGD_TD_v4',
            'n_transitions': len(trans),
            'td_diag': getattr(self, '_last_td_diag', {}),
            'gamma': TD_GAMMA, 'n_steps': TD_N_STEPS,
            'fail_penalty': FAIL_PENALTY,
            'net_hash_before': h_before_net[:16],
            'net_hash_after': self._net_hash()[:16],
            'particle_hash_before': h_before_par[:16],
            'particle_hash_after': self._particle_hash()[:16],
            't_perc': self.ledger.charged / float(self.B),
            'tt': tt.to_dict(),
            'transitions_full': [
                {k: z[k] for k in ('action','reward','done','t_perc','t_perc_next',
                                   'j_prev','j_next','feasible','n_cand','n_hist',
                                   'n_init_in_hist','executed_x','cand0_x')}
                for z in trans],
        })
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