# -*- coding: utf-8 -*-
"""FSAF SVGD 元适配（Issue #25 §3）：复刻原版 metaAdapt 的粒子内循环。

原版机制（fsaf/RL/DQN.py:447-509 + metaAdapt.py）：
  theta: (5, 243202)  5 个粒子的元参数
  for each task:
      for particle_id in range(5):
          w = get_weights_target_net(theta, particle_id)
          载入 w 到 pi，采样，算 loss_NLL
          grads[particle] = autograd.grad(loss_NLL, pi.parameters())
      K, gradK = kernel(theta)
      theta = theta - inner_lr * (K @ grads - gradK) / n_params

关键常数（metaAdapt.py:35, 61）：inner_lr = 1e-2, num_particles = 5, inner_loop_steps = 1
"""
import os, sys, io, json, hashlib
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fsaf_policy import FSAFPolicy, build_state, N_FEATURES

CKPT_DIR = r'D:/RCAIDE/research/fsaf_reproduction/checkpoints/iter_0710'
INNER_LR = 1e-2
N_PARTICLES = 5


def param_layout(net_policy, net_value):
    names, shapes = [], []
    for n, p in net_policy.named_parameters():
        names.append(n); shapes.append(tuple(p.shape))
    for n, p in net_value.named_parameters():
        names.append('value.' + n); shapes.append(tuple(p.shape))
    total = sum(int(np.prod(s)) for s in shapes)
    return names, shapes, total


def theta_to_state_dict(theta_row, names, shapes):
    w = {}
    off = 0
    for n, s in zip(names, shapes):
        k = int(np.prod(s))
        seg = theta_row[off:off + k]
        if n.startswith('value.'):
            w['value_net.' + n[len('value.'):]] = seg.reshape(s)
        else:
            w['policy_net.' + n] = seg.reshape(s)
        off += k
    return w


def svgd_kernel(theta, h=None):
    """SVGD RBF 核。

    数值保护（诊断后加）：
      - theta 是 (5, 243202)，原始平方距离量级 ~1e5，
        直接 exp(-d2/h) 在 h 过小时下溢、在 h 过大时全 1，梯度爆炸。
      - 这里用**归一化后的距离**：先按维标准化 theta，再算 d2，
        bandwidth 用 median heuristic，并夹在合理区间。
    """
    M = theta.shape[0]
    # 逐维标准化，消除 243k 维尺度差异
    mu = theta.mean(dim=0, keepdim=True)
    sd = theta.std(dim=0, keepdim=True).clamp(min=1e-8)
    z = (theta - mu) / sd

    # median heuristic（用子采样估）
    sub = z[:, ::max(1, z.shape[1] // 512)]
    d2_sub = torch.cdist(sub, sub) ** 2
    pos = d2_sub[d2_sub > 0]
    med = torch.median(pos) if pos.numel() > 0 else torch.tensor(1.0)
    h_auto = med / np.log(M + 1.0)
    if h is None:
        h = h_auto
    h = float(torch.clamp(h, min=1e-3, max=1e3))

    # 全维平方距离（分块）
    d2_full = torch.zeros(M, M)
    step = max(1, z.shape[1] // 8)
    for s in range(0, z.shape[1], step):
        seg = z[:, s:s + step]
        d2_full = d2_full + torch.cdist(seg, seg) ** 2

    K = torch.exp(-d2_full / h)
    gradK = torch.zeros_like(theta)
    for i in range(M):
        diff = theta[i:i + 1, :] - theta
        gradK = gradK + (-(2.0 / h) * K[i:i + 1, :].T * diff)
    gradK = gradK / M
    return K, gradK


class SVGDMetaAdapter(object):
    def __init__(self, policy, ckpt_dir=None):
        self.policy = policy
        self.ckpt_dir = ckpt_dir or CKPT_DIR
        self.theta_path = os.path.join(self.ckpt_dir, 'theta_710')
        self.names, self.shapes, self.total = param_layout(
            policy.policy_net, policy.value_net)
        self.theta = None
        self.load_info = {}

    def load_theta(self):
        th = torch.load(self.theta_path, map_location='cpu', weights_only=False)
        if th.dim() != 2 or th.shape[1] != self.total:
            raise ValueError('theta shape %s vs total %d' % (tuple(th.shape), self.total))
        self.theta = th.clone().detach()
        self.load_info = {'shape': list(th.shape), 'total_params': self.total,
                          'n_particles': int(th.shape[0])}
        return self.theta

    def adapt(self, states, targets, inner_lr=INNER_LR, n_steps=1):
        if self.theta is None:
            self.load_theta()
        theta = self.theta.clone().detach().requires_grad_(True)
        st = torch.from_numpy(np.asarray(states, dtype=np.float32)).unsqueeze(0)
        tgt = torch.from_numpy(np.asarray(targets, dtype=np.float32)).unsqueeze(1)
        M = theta.shape[0]
        losses, grad_norms = [], []
        net = self.policy.policy_net
        for step in range(n_steps):
            grads = []
            for pid in range(M):
                sd = theta_to_state_dict(theta[pid], self.names, self.shapes)
                with torch.no_grad():
                    for n, p in net.named_parameters():
                        p.copy_(sd['policy_net.' + n])
                net.train()
                out = net.forward(st).squeeze(2).squeeze(0).unsqueeze(1)
                loss = F.mse_loss(out, tgt)
                g = torch.autograd.grad(loss, list(net.parameters()), allow_unused=True)
                gvec = torch.cat([(gi if gi is not None else torch.zeros_like(p)).reshape(-1)
                                  for gi, p in zip(g, list(net.parameters()))])
                pad = torch.zeros(self.total - gvec.numel())
                grads.append(torch.cat([gvec, pad]))
                losses.append(float(loss.item()))
                grad_norms.append(float(gvec.norm()))
            G = torch.stack(grads)
            # 梯度裁剪，避免单步更新过大
            gn = G.norm(dim=1, keepdim=True).clamp(min=1e-12)
            G = G * torch.clamp(10.0 / gn, max=1.0)
            K, gradK = svgd_kernel(theta)
            update = (K @ G - gradK) / float(self.total)
            if not torch.isfinite(update).all():
                raise RuntimeError('SVGD update 含非有限值，拒绝应用')
            theta = (theta - inner_lr * update).detach().requires_grad_(True)
        net.eval()
        self.theta = theta.detach()
        mean_row = self.theta.mean(dim=0)
        sd_mean = theta_to_state_dict(mean_row, self.names, self.shapes)
        with torch.no_grad():
            for n, p in net.named_parameters():
                p.copy_(sd_mean['policy_net.' + n])
        net.eval()
        return {
            'n_particles': int(M),
            'n_support': int(len(targets)),
            'inner_lr': inner_lr,
            'n_steps': n_steps,
            'losses_per_particle': losses,
            'grad_norms_per_particle': grad_norms,
            'mean_loss': float(np.mean(losses)),
            'theta_shape': list(self.theta.shape),
        }


if __name__ == '__main__':
    LOG = io.open(r'D:/RCAIDE/_svgd.log', 'w', encoding='utf-8')
    def log(*a):
        LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
    log('=== SVGD 适配自检 ===')
    fp = FSAFPolicy()
    h0 = fp.weight_hash()
    ad = SVGDMetaAdapter(fp)
    th = ad.load_theta()
    log('  theta shape = %s  total=%d' % (tuple(th.shape), ad.total))
    rng = np.random.default_rng(0)
    N = 16
    mu = rng.normal(0, 1, N).astype(np.float32)
    sdv = np.abs(rng.normal(.5, .2, N)).astype(np.float32)
    st = build_state(mu, sdv, 0.3, 0.25)
    tg = -np.abs(mu)
    info = ad.adapt(st, tg, n_steps=1)
    h1 = fp.weight_hash()
    log('  n_particles=%d n_support=%d inner_lr=%g' % (
        info['n_particles'], info['n_support'], info['inner_lr']))
    log('  mean_loss = %.6f' % info['mean_loss'])
    log('  grad_norms = %s' % [round(v, 4) for v in info['grad_norms_per_particle']])
    log('  hash %s -> %s  changed=%s' % (h0[:16], h1[:16], h0 != h1))
    log('  theta std mean = %.6f' % float(ad.theta.std(dim=0).mean()))
    LOG.close(); print('done')