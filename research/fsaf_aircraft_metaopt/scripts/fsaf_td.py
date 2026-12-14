# -*- coding: utf-8 -*-
"""航空因果转移构造 + TD 适配损失（Issue #25 §二 A）。

原版依据 fsaf/RL/DQN.py:296-313：
  q_values, _ = pi(states)
  next_q_values, _ = pi(next_states)
  tgt_next_q_values, _ = old_pi(next_states)        # 目标网络
  q_a = q_values.gather(1, actions)
  next_actions = next_q_values.max(1)[1]            # Double DQN
  next_q_a = tgt_next_q_values.gather(1, next_actions)
  expected = rewards + gamma^n * next_q_a * (1 - dones)
  td_error = |expected - q_a|
  loss = -sum(log pi(demo_actions)) + huber(td_error)

航空低预算改造（明确标注）：
  - 原版 states 是 (N_points, 4)，action 是候选点索引
  - 我们有 16 次支持评价，按**时间顺序**构成 15 条转移
  - 每步的 state 用**当时**的 GP 后验重建（不能用全量拟合后反填）
  - reward 用无 oracle 的 best-so-far 改进
"""
import os, sys, io, json
import numpy as np
import torch
import torch.nn.functional as F


def build_causal_transitions(X_hist, y_hist, feas_hist, gp_factory, tt,
                             cand_fn, score_fn, gamma=0.98, n_steps=1):
    """按时间顺序构造 (state, action, reward, next_state, done) 转移。

    X_hist[i], y_hist[i], feas_hist[i] 是第 i 次支持评价**当时**的记录。
    gp_factory(i) 必须返回只用前 i 个点拟合的 GP（不能用未来数据）。
    cand_fn(i) 返回第 i 步的候选池（用当时的 charged 作种子）。
    score_fn(gp, cand, states) -> af 数组
    """
    T = []
    n = len(X_hist)
    if n < 2:
        return T
    j_best = None
    prev_state = None
    prev_action = None
    prev_j = None
    for i in range(n):
        y = y_hist[i]
        ok = feas_hist[i] and np.isfinite(y)
        if not ok:
            continue
        if j_best is None or y < j_best:
            j_best = float(y)
        # 第 i 步的 state 必须用**当时**的 GP（只用前 i 个点）
        gp_i = gp_factory(i)
        cand = cand_fn(i)
        if gp_i is None or cand is None:
            continue
        mu, sd = gp_i.predict(cand)
        t_perc = float(i + 1) / float(n)
        st = tt.build_state(mu, sd, j_best, t_perc)
        # 实际执行的动作 = 第 i 个点的候选池索引（最近邻）
        xi = np.asarray(X_hist[i], float)
        d2 = np.sum((cand - xi) ** 2, axis=1)
        act = int(np.argmin(d2))
        if prev_state is not None:
            # reward：最大化语义下的改进量（无 oracle）
            r = float(tt.f(prev_j) - tt.f(j_best))
            T.append({
                'state': prev_state, 'action': prev_action,
                'reward': r, 'next_state': st,
                'done': 0.0, 'j': prev_j, 'j_next': j_best,
            })
        prev_state, prev_action, prev_j = st, act, j_best
    # 最后一条 done=1
    if T:
        T[-1]['done'] = 1.0
    return T


def td_loss(policy_net, value_net, target_net_p, target_net_v,
            batch, gamma=0.98, n_steps=1, t_idx=-2, T_idx=-1):
    """原版 TD 损失（DQN.py:296-313）的航空版。

    batch: list of dicts with state/action/reward/next_state/done
    返回 (loss, 诊断 dict)
    """
    if not batch:
        raise ValueError('空 batch')
    # batch 中每条 state 是 (N,4)；这里取第 0 条作为共同候选池（所有转移共用同一候选池）
    st0 = np.asarray(batch[0]['state'], dtype=np.float32)
    nx0 = np.asarray(batch[0]['next_state'], dtype=np.float32)
    if st0.ndim != 2 or st0.shape[1] != 4:
        raise ValueError('state 必须是 (N,4)，实际 %s' % (st0.shape,))
    states = torch.from_numpy(st0)
    nexts = torch.from_numpy(nx0)
    acts = torch.tensor([b['action'] for b in batch], dtype=torch.long)
    rews = torch.tensor([b['reward'] for b in batch], dtype=torch.float32)
    dones = torch.tensor([b['done'] for b in batch], dtype=torch.float32)

    def q_of(net_p, net_v, s):
        # s: (N, 4)
        s3 = s.unsqueeze(0)                                   # (1, N, 4)
        logits = net_p.forward(s3).squeeze(2).squeeze(0)       # (N,)
        tT = s3[:, [0], [t_idx, T_idx]]                       # (1, 2)
        v = net_v.forward(tT).reshape(-1)[0]
        return logits + v - logits.mean(), v

    # 当前 Q（带梯度）
    q_cur, v_cur = q_of(policy_net, value_net, states)
    # 下一状态 Q（在线网络，用于选动作）
    with torch.no_grad():
        q_next, _ = q_of(policy_net, value_net, nexts)
        # 目标网络（用于估值）
        q_next_tgt, _ = q_of(target_net_p, target_net_v, nexts)
        next_actions = q_next.max(0)[1]
        next_q = q_next_tgt.gather(0, next_actions.unsqueeze(0)).squeeze(0)
        expected = rews + (gamma ** n_steps) * next_q * (1.0 - dones)
    # 动作必须在候选范围内
    acts_c = torch.clamp(acts, 0, q_cur.numel() - 1)
    q_a = q_cur.gather(0, acts_c)
    td_error = (expected - q_a).abs()
    huber = torch.where(td_error < 1.0, 0.5 * td_error ** 2, td_error - 0.5).mean()
    # demo 项：原版 -sum(log pi(demo_actions))；航空版用 best action 作 demo
    demo = torch.argmax(expected)
    logp = F.log_softmax(q_cur, dim=0)
    demo_loss = -logp[demo]
    loss = demo_loss + huber
    return loss, {
        'td_error_mean': float(td_error.mean()),
        'td_error_max': float(td_error.max()),
        'huber': float(huber),
        'demo_loss': float(demo_loss),
        'q_a_mean': float(q_a.mean()),
        'expected_mean': float(expected.mean()),
        'n_transitions': int(len(batch)),
        'gamma': gamma, 'n_steps': n_steps,
    }


if __name__ == '__main__':
    LOG = io.open(r'D:/RCAIDE/_td.log', 'w', encoding='utf-8')
    def log(*a):
        LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
    log('=== TD 损失自检（随机 batch）===')
    import torch.nn as nn
    sys.path.insert(0, 'D:/RCAIDE/research/fsaf_aircraft_metaopt/scripts')
    from fsaf_policy import FSAFPolicy
    import copy
    fp = FSAFPolicy()
    tp = copy.deepcopy(fp.policy_net)
    tv = copy.deepcopy(fp.value_net)
    rng = np.random.default_rng(0)
    N = 32; NB = 8
    batch = []
    for i in range(NB):
        s = np.stack([rng.normal(0,1.5,N), np.abs(rng.normal(1,0.4,N)),
                      np.full(N,0.8), np.full(N,0.35)], axis=1).astype(np.float32)
        s2 = s.copy()
        batch.append({'state': s, 'action': int(rng.integers(0,N)),
                      'reward': float(rng.normal(0,0.1)), 'next_state': s2,
                      'done': 0.0 if i < NB-1 else 1.0})
    loss, diag = td_loss(fp.policy_net, fp.value_net, tp, tv, batch)
    log('  loss = %.6f' % float(loss))
    log('  诊断 = %s' % json.dumps(diag, indent=1))
    loss.backward()
    gn = sum(float(p.grad.norm()) for p in fp.policy_net.parameters() if p.grad is not None)
    log('  policy 梯度范数 = %.4f' % gn)
    LOG.close(); print('done')