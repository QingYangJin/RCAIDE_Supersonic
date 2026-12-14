# -*- coding: utf-8 -*-
"""TD 适配 v4：修正三个硬错误（Issue #25 最终指令 §1）。

修正对照：
  A. 奖励方向：r = f(J_best_new) - f(J_best_prev)，改善为正
     旧实现 r = f(prev) - f(new)，方向相反
  B. 批次状态：每条转移用自己的 (s_i, a_i, r_i, s'_i, done_i)
     旧实现只取 batch[0] 的 state 却用所有转移的 action/reward
     demo 项必须绑定该状态的合法候选索引，不能用转移索引
  C. 因果时序：第 i 步历史 = 32 共同初始化 + 前 i 个支持评价
     候选池含实际执行坐标的精确槽位，action 索引精确对应
     预算进度 t = (32 + i) / B

对齐原版 DQN.py:296-313：
  q_values, _ = pi(states); next_q, _ = pi(next_states)
  tgt_next_q, _ = old_pi(next_states)
  q_a = q_values.gather(1, actions)
  next_a = next_q.max(1)[1]
  next_q_a = tgt_next_q.gather(1, next_a)
  expected = rewards + gamma^n * next_q_a * (1 - dones)
  td_error = |expected - q_a|
  loss = -log pi(demo_actions) + huber(td_error)
"""
import os, sys, io, json
import numpy as np
import torch
import torch.nn.functional as F


class InvalidActionIndex(Exception):
    pass


# ============ 状态构造 ============
def make_state(tt, gp, cand, j_best, t_perc):
    """给定 GP、候选池、incumbent、预算进度，构造 (N,4) 状态。"""
    mu, sd = gp.predict(cand)
    return tt.build_state(mu, sd, j_best, t_perc)


# ============ 因果轨迹重建 ============
def build_causal_trajectory(X_init, y_init, feas_init,
                            X_supp, y_supp, feas_supp,
                            tt, gp_factory, cand_factory, B, dim_names,
                            fail_penalty=0.0, gamma=0.98, n_steps=1,
                            n_cand=500):
    """按真实时序构造 16 条一阶转移（Issue #26 §0.1 修正相邻状态一致性）。

    关键不变式：**next_state[i] 必须与 state[i+1] 逐数组一致**。
    最后一条 next_state 必须是第一个自主决策的状态。

    实现方式：先构造全部 state（含 16 个支持 + 1 个自主起点），
    再令 next_state[i] = state[i+1]。这样从构造上保证一致，
    不依赖两次独立调用的巧合。

    候选池：固定随机池替换第 0 槽为实际执行点，**保持 n_cand 个**（不扩成 501）。

    第 i 步（i=0..15）：
      历史 = 32 初始化 + 前 i 个支持（不含 x_i）
      GP 只用历史拟合
      incumbent = 历史中最好的可行油耗
      t = (32 + i) / B
      候选池 = cand_factory(i) 替换槽 0 为 x_i，action = 0
    第 16 步（自主起点，只用作第 15 条的 next_state）：
      历史 = 32 初始化 + 16 个支持
      t = (32 + 16) / B = 48/B
      候选池 = cand_factory(16)（不插支持点）
    """
    n_init = len(X_init)
    n_supp = len(X_supp)
    if n_supp < 1:
        return []

    hist_X = [np.asarray(x, float) for x in X_init]
    hist_y = [float(v) if np.isfinite(v) else None for v in y_init]
    hist_f = [bool(v) for v in feas_init]
    j_best = None
    for yy, ff in zip(hist_y, hist_f):
        if ff and yy is not None:
            j_best = yy if j_best is None else min(j_best, yy)
    if j_best is None:
        raise ValueError('初始化点中无可行点，无法定 incumbent')

    def _fit(hX, hy, hf):
        return gp_factory(hX, hy, hf)

    def _pool(i, replace_x=None):
        """固定候选池；replace_x 给定时替换第 0 槽，保持 n_cand 个。"""
        base = np.asarray(cand_factory(i, hist_X, hist_y, hist_f), float)
        if base.shape[0] != n_cand:
            raise ValueError('候选池大小 %d != %d' % (base.shape[0], n_cand))
        if replace_x is None:
            return base
        out = base.copy()
        out[0] = np.asarray(replace_x, float)
        return out

    # ---- 阶段 1：构造 16 个支持状态 + 1 个自主起点状态 ----
    states = []
    pools = []
    metas = []
    for i in range(n_supp):
        gp_i = _fit(hist_X, hist_y, hist_f)
        if gp_i is None:
            raise ValueError('第 %d 步 GP 拟合失败' % i)
        pool_i = _pool(i, replace_x=X_supp[i])
        t_perc = (n_init + i) / float(B)
        st = make_state(tt, gp_i, pool_i, j_best, t_perc)
        states.append(st)
        pools.append(pool_i)
        metas.append({'t_perc': float(t_perc), 'j_best': float(j_best),
                      'n_hist': int(len(hist_X))})
        # 执行该动作，更新历史
        yi = float(y_supp[i]) if np.isfinite(y_supp[i]) else None
        fi = bool(feas_supp[i])
        if fi and yi is not None:
            j_best = yi if j_best is None else min(j_best, yi)
        hist_X.append(np.asarray(X_supp[i], float))
        hist_y.append(yi)
        hist_f.append(fi)
    # 自主起点状态（第 16 个）
    gp_end = _fit(hist_X, hist_y, hist_f)
    if gp_end is None:
        raise ValueError('支持结束后 GP 拟合失败')
    pool_end = _pool(n_supp, replace_x=None)
    t_end = (n_init + n_supp) / float(B)
    st_end = make_state(tt, gp_end, pool_end, j_best, t_end)
    states.append(st_end)
    pools.append(pool_end)
    metas.append({'t_perc': float(t_end), 'j_best': float(j_best),
                  'n_hist': int(len(hist_X)), 'is_autonomous_start': True})

    # ---- 阶段 2：组装转移，next_state[i] = state[i+1] ----
    T = []
    j_prev_hist = None
    j_hist = []
    jb = None
    for yy, ff in zip(y_init, feas_init):
        if ff and yy is not None:
            jb = yy if jb is None else min(jb, yy)
    j_hist.append(jb)
    for i in range(n_supp):
        yi = float(y_supp[i]) if np.isfinite(y_supp[i]) else None
        fi = bool(feas_supp[i])
        if fi and yi is not None:
            jb = yi if jb is None else min(jb, yi)
        j_hist.append(jb)

    for i in range(n_supp):
        j_before = j_hist[i]
        j_after = j_hist[i + 1]
        fi = bool(feas_supp[i])
        if fi and j_after < j_before - 1e-12:
            r = float(tt.f(j_after) - tt.f(j_before))
        elif fi:
            r = 0.0
        else:
            r = float(fail_penalty)
        T.append({
            'state': states[i],
            'action': 0,
            'reward': float(r),
            'next_state': states[i + 1],
            'done': 0.0,
            't_perc': metas[i]['t_perc'],
            't_perc_next': metas[i + 1]['t_perc'],
            'j_prev': float(j_before), 'j_next': float(j_after),
            'feasible': fi,
            'executed_x': [float(v) for v in np.asarray(X_supp[i], float)],
            'cand0_x': [float(v) for v in pools[i][0]],
            'n_cand': int(pools[i].shape[0]),
            'n_hist': int(metas[i]['n_hist']),
            'n_hist_next': int(metas[i + 1]['n_hist']),
            'n_init_in_hist': int(n_init),
        })
    return T

# ============ TD 损失（逐样本） ============
def _q_of_batch(net_p, net_v, states, t_idx, T_idx):
    """states: (B, N, 4) -> q (B, N), value (B,)"""
    logits = net_p.forward(states).squeeze(2)              # (B, N)
    tT = states[:, [0], :][:, :, [t_idx, T_idx]]           # (B, 1, 2)
    tT = states[:, 0, :][:, [t_idx, T_idx]].unsqueeze(1)   # (B, 1, 2)
    v = net_v.forward(tT).reshape(-1)                      # (B,)
    q = logits + v.unsqueeze(1) - logits.mean(dim=1, keepdim=True)
    return q, v


def td_loss_v4(policy_net, value_net, target_net_p, target_net_v, batch,
               gamma=0.98, n_steps=1, t_idx=-2, T_idx=-1,
               demo_action_mode='none'):
    """逐样本 Double DQN 损失。

    batch: list of {state (N,4), action int, reward float, next_state (M,4), done float}
    要求所有 state 长度一致（候选池大小相同），否则显式报错。
    demo_action_mode: 'none' 表示不加 demo 项（纯 TD 航空变体）
    """
    if not batch:
        raise ValueError('空 batch')
    Ns = set(np.asarray(b['state']).shape[0] for b in batch)
    Ms = set(np.asarray(b['next_state']).shape[0] for b in batch)
    if len(Ns) != 1 or len(Ms) != 1:
        raise ValueError('候选池长度不一致: state=%s next=%s' % (sorted(Ns), sorted(Ms)))
    B = len(batch)
    N = Ns.pop(); M = Ms.pop()
    states = torch.from_numpy(np.stack([np.asarray(b['state'], np.float32) for b in batch]))
    nexts = torch.from_numpy(np.stack([np.asarray(b['next_state'], np.float32) for b in batch]))
    acts = torch.tensor([int(b['action']) for b in batch], dtype=torch.long)
    rews = torch.tensor([float(b['reward']) for b in batch], dtype=torch.float32)
    dones = torch.tensor([float(b['done']) for b in batch], dtype=torch.float32)

    # 动作索引严格校验，不 clamp
    for k, a in enumerate(acts.tolist()):
        if a < 0 or a >= N:
            raise InvalidActionIndex('第 %d 条动作索引 %d 越界 [0,%d)' % (k, a, N))

    q_cur, v_cur = _q_of_batch(policy_net, value_net, states, t_idx, T_idx)
    with torch.no_grad():
        q_next, _ = _q_of_batch(policy_net, value_net, nexts, t_idx, T_idx)
        q_tgt, _ = _q_of_batch(target_net_p, target_net_v, nexts, t_idx, T_idx)
        next_a = q_next.argmax(dim=1)                       # (B,)
        next_q = q_tgt.gather(1, next_a.unsqueeze(1)).squeeze(1)
        expected = rews + (gamma ** n_steps) * next_q * (1.0 - dones)
    q_a = q_cur.gather(1, acts.unsqueeze(1)).squeeze(1)      # (B,)
    td_error = (expected - q_a).abs()
    huber = torch.where(td_error < 1.0, 0.5 * td_error ** 2, td_error - 0.5).mean()
    loss = huber
    demo_info = None
    if demo_action_mode != 'none':
        raise ValueError('demo 模式尚未实现合法语义，只允许 none')
    return loss, {
        'td_error_mean': float(td_error.mean()),
        'td_error_max': float(td_error.max()),
        'td_error_per_sample': [float(v) for v in td_error],
        'huber': float(huber),
        'q_a_per_sample': [float(v) for v in q_a],
        'expected_per_sample': [float(v) for v in expected],
        'next_action_per_sample': [int(v) for v in next_a],
        'reward_per_sample': [float(v) for v in rews],
        'done_per_sample': [float(v) for v in dones],
        'n_transitions': B, 'n_candidates': N, 'n_next_candidates': M,
        'gamma': gamma, 'n_steps': n_steps,
        'demo_mode': demo_action_mode,
    }


if __name__ == '__main__':
    LOG = io.open(r'D:/RCAIDE/_tdv4.log', 'w', encoding='utf-8')
    def log(*a):
        LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
    log('=== 奖励方向单测（已知改善/无改善/不可行）===')
    from target_transform import TargetTransform
    tt = TargetTransform(3992.146, 60.0)
    cases = [(4032.4123, 3930.5814, '改善'), (4000.0, 4000.0, '无改善'),
             (4000.0, 4050.0, '恶化')]
    for jp, jn, name in cases:
        r = float(tt.f(jn) - tt.f(jp))
        log('  %-8s J %.4f -> %.4f  r=%+.6f  符号正确=%s' % (
            name, jp, jn, r, (r > 0) if name=='改善' else ((r==0) if name=='无改善' else (r<0))))
    log('  不可行惩罚 fail_penalty = -0.1（冻结常数）')
    LOG.close(); print('done')