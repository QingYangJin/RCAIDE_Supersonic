# -*- coding: utf-8 -*-
"""五粒子 ensemble 推理（Issue #25 §二 B）。

原版依据：fsaf/RL/batchrecorder.py:151-177
  for particle_id in range(num_particles):
      w = get_weights_target_net(theta, particle_id)
      载入 w -> pi
      _, value, acqu, demo = self.act(state)
      logits.append(acqu[0])
      values += value
  logits = mean(stack(logits), dim=0)      # 平均 logits
  values = values / num_particles          # 平均 value
  action = argmax(logits)

关键：**逐粒子独立前向，再平均输出**；不是参数平均后单次前向。
非线性 MLP 下两者不等价。
"""
import os, sys, io, json
import numpy as np
import torch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fsaf_policy import FSAFPolicy, N_FEATURES
from fsaf_svgd import param_layout, theta_to_state_dict


class ParticleEnsemble(object):
    """五粒子 ensemble 推理器。M05/M06 共用同一规则。"""

    def __init__(self, policy, names, shapes):
        self.policy = policy
        self.names = names
        self.shapes = shapes

    def score_particles(self, theta, states):
        """逐粒子前向，返回 (per_particle_af (M,N), per_particle_value (M,), mean_af (N,))。"""
        M = int(theta.shape[0])
        s = torch.from_numpy(np.asarray(states, dtype=np.float32)).unsqueeze(0)
        afs, vals = [], []
        net = self.policy.policy_net
        vnet = self.policy.value_net
        for pid in range(M):
            sd = theta_to_state_dict(theta[pid], self.names, self.shapes)
            with torch.no_grad():
                for n, p in net.named_parameters():
                    p.copy_(sd['policy_net.' + n])
                for n, p in vnet.named_parameters():
                    p.copy_(sd['value_net.' + n])
                logits = net.forward(s).squeeze(2)
                tT = s[:, [0], [self.policy.t_idx, self.policy.T_idx]]
                values = vnet.forward(tT).squeeze(1)
                af = logits + values.reshape(-1, 1) - logits.mean(dim=1, keepdim=True)
            afs.append(af.squeeze(0).numpy())
            vals.append(float(values.reshape(-1)[0]))
        A = np.stack(afs)          # (M, N)
        V = np.array(vals)         # (M,)
        # 原版：平均 logits（等价于平均 af，因为 mean(logits) 每粒子独立）
        mean_af = A.mean(axis=0)
        mean_v = float(V.mean())
        return A, V, mean_af, mean_v

    def select(self, theta, states):
        """返回 (argmax_idx, 诊断 dict)。"""
        A, V, mean_af, mean_v = self.score_particles(theta, states)
        idx = int(np.argmax(mean_af))
        centered = mean_af - mean_v
        return idx, {
            'per_particle_af_max': [float(A[i].max()) for i in range(A.shape[0])],
            'per_particle_value': [float(v) for v in V],
            'mean_af_max': float(mean_af.max()),
            'mean_value': mean_v,
            'centered_advantage_max': float(centered.max()),
            'centered_advantage_argmax': idx,
            'n_particles': int(A.shape[0]),
        }


def compare_ensemble_vs_average(policy, theta, names, shapes, states):
    """对照：ensemble 平均输出 vs 参数平均单次前向。"""
    ens = ParticleEnsemble(policy, names, shapes)
    A, V, mean_af, mean_v = ens.score_particles(theta, states)
    # 参数平均
    row = theta.mean(dim=0)
    sd = theta_to_state_dict(row, names, shapes)
    net = policy.policy_net; vnet = policy.value_net
    s = torch.from_numpy(np.asarray(states, dtype=np.float32)).unsqueeze(0)
    with torch.no_grad():
        for n, p in net.named_parameters():
            p.copy_(sd['policy_net.' + n])
        for n, p in vnet.named_parameters():
            p.copy_(sd['value_net.' + n])
        logits = net.forward(s).squeeze(2)
        tT = s[:, [0], [policy.t_idx, policy.T_idx]]
        values = vnet.forward(tT).squeeze(1)
        af_avg = (logits + values.reshape(-1, 1) - logits.mean(dim=1, keepdim=True)).squeeze(0).numpy()
    return {
        'ensemble_af': mean_af, 'average_param_af': af_avg,
        'max_abs_diff': float(np.max(np.abs(mean_af - af_avg))),
        'argmax_ensemble': int(np.argmax(mean_af)),
        'argmax_average': int(np.argmax(af_avg)),
    }


if __name__ == '__main__':
    LOG = io.open(r'D:/RCAIDE/_ens.log', 'w', encoding='utf-8')
    def log(*a):
        LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
    fp = FSAFPolicy()
    names, shapes, total = param_layout(fp.policy_net, fp.value_net)
    th = torch.load(r'D:/RCAIDE/research/fsaf_reproduction/checkpoints/iter_0710/theta_710',
                    map_location='cpu', weights_only=False)
    rng = np.random.default_rng(0)
    N = 64
    st = np.stack([rng.normal(0,1.5,N), np.abs(rng.normal(1.0,0.4,N)),
                   np.full(N,0.8), np.full(N,0.35)], axis=1).astype(np.float32)
    log('=== ensemble vs 参数平均 ===')
    r = compare_ensemble_vs_average(fp, th, names, shapes, st)
    log('  max|ensemble - average| = %.6f' % r['max_abs_diff'])
    log('  argmax ensemble = %d' % r['argmax_ensemble'])
    log('  argmax average  = %d' % r['argmax_average'])
    log('  两者等价 = %s' % (r['max_abs_diff'] < 1e-6))
    log('')
    log('=== 逐粒子明细 ===')
    ens = ParticleEnsemble(fp, names, shapes)
    A, V, mean_af, mean_v = ens.score_particles(th, st)
    for i in range(A.shape[0]):
        log('  粒子%d: af_max=%.4f  value=%.4f  centered_max=%.4f' % (
            i, A[i].max(), V[i], A[i].max() - V[i]))
    log('  聚合: af_max=%.4f value=%.4f centered=%.4f' % (
        mean_af.max(), mean_v, mean_af.max() - mean_v))
    LOG.close(); print('done')