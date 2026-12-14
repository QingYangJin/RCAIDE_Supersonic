# -*- coding: utf-8 -*-
"""SVGD 元适配 —— 严格复刻原版（Issue #25 R2.4）。

原版依据：
  fsaf/RL/DQN.py:360-388  kernel()
  fsaf/RL/DQN.py:447-509  MAML 内循环
  fsaf/RL/DQN.py:179-190  get_inner_loop_parameter_dict
  metaAdapt.py:35,61      inner_lr=1e-2, inner_loop_steps=1

修正的 4 处偏差（旧实现 -> 原版）：
  1. 分母：旧用 total=243202 标量数 -> 原版 len(names_weights_copy)=20 个参数张量
  2. 距离：旧用逐维标准化后再算 -> 原版直接 pdist 原始 theta（欧氏）
  3. h：旧用 median heuristic -> 原版 h = mean(e_dists)^2 / log(num_particles)
  4. grad_kernel：旧用逐点循环 -> 原版 -K@theta + theta*sum(K) 再除 h

另：exp(-d/h+1) 中原版写的是 exp(-d_matrix/(h+1))，h+1 是防除零，不是 d+1。
"""
import os, sys, io, json, hashlib
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fsaf_policy import FSAFPolicy

CKPT_DIR = r'D:/RCAIDE/research/fsaf_reproduction/checkpoints/iter_0710'
INNER_LR = 1e-2
N_PARTICLES = 5


def param_layout(net_policy, net_value):
    """返回 (names, shapes, total)。顺序与 named_parameters 一致。"""
    names, shapes = [], []
    for n, p in net_policy.named_parameters():
        if p.requires_grad:
            names.append(n); shapes.append(tuple(p.shape))
    for n, p in net_value.named_parameters():
        if p.requires_grad:
            names.append('value.' + n); shapes.append(tuple(p.shape))
    total = sum(int(np.prod(s)) for s in shapes)
    return names, shapes, total


def theta_to_state_dict(theta_row, names, shapes):
    """按 DQN.py:402-417 get_weights_target_net 的规则展开一行 theta。"""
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


def svgd_kernel(particle_tensor, num_particles):
    """逐行复刻 DQN.py:360-388。

    particle_tensor: (M, D)
    返回 (kernel_matrix (M,M), grad_kernel (M,D), h)
    """
    M = int(num_particles)
    if M == 1:
        eye = torch.eye(1, dtype=particle_tensor.dtype)
        return eye, torch.zeros_like(particle_tensor), 0.0
    # 原版：pdist 原始 theta 的欧氏距离
    e_dists = torch.nn.functional.pdist(particle_tensor, p=2)
    d_matrix = torch.zeros((M, M), dtype=particle_tensor.dtype)
    triu = torch.triu_indices(row=M, col=M, offset=1)
    d_matrix[triu[0], triu[1]] = e_dists
    d_matrix = d_matrix.transpose(0, 1)
    d_matrix[triu[0], triu[1]] = e_dists
    # h = mean(e_dists)^2 / log(M)
    mean_dist = torch.mean(e_dists) ** 2
    h = mean_dist / float(np.log(M))
    # exp(-d / (h+1))
    K = torch.exp(-d_matrix / (h + 1.0))
    kernel_sum = torch.sum(K, dim=1, keepdim=True)
    # grad_kernel = (-K @ theta + theta * sum(K)) / h
    grad_kernel = -torch.matmul(K, particle_tensor)
    grad_kernel = grad_kernel + particle_tensor * kernel_sum
    grad_kernel = grad_kernel / h
    return K, grad_kernel, float(h)


class SVGDMetaAdapter(object):
    """5 粒子 SVGD 元适配。M05 与 M06 共用同一 theta_710 初始化。"""

    def __init__(self, policy, ckpt_dir=None):
        self.policy = policy
        self.ckpt_dir = ckpt_dir or CKPT_DIR
        self.theta_path = os.path.join(self.ckpt_dir, 'theta_710')
        self.names, self.shapes, self.total = param_layout(
            policy.policy_net, policy.value_net)
        self.n_params_tensors = len(self.names)
        self.theta = None
        self.load_info = {}

    def load_theta(self):
        th = torch.load(self.theta_path, map_location='cpu', weights_only=False)
        if th.dim() != 2 or th.shape[1] != self.total:
            raise ValueError('theta shape %s vs total %d' % (tuple(th.shape), self.total))
        self.theta = th.clone().detach()
        self.load_info = {'shape': list(th.shape), 'total_params': self.total,
                          'n_particles': int(th.shape[0]),
                          'n_param_tensors': self.n_params_tensors}
        return self.theta

    def particles_to_net(self, pid=None):
        """把指定粒子（或粒子均值）写回网络。"""
        if self.theta is None:
            self.load_theta()
        row = self.theta.mean(dim=0) if pid is None else self.theta[pid]
        sd = theta_to_state_dict(row, self.names, self.shapes)
        with torch.no_grad():
            for n, p in self.policy.policy_net.named_parameters():
                p.copy_(sd['policy_net.' + n])
            for n, p in self.policy.value_net.named_parameters():
                p.copy_(sd['value_net.' + n])
        self.policy.policy_net.eval()
        self.policy.value_net.eval()
        return row

    def adapt(self, loss_fn, inner_lr=INNER_LR, n_steps=1):
        """执行原版 SVGD 内循环。

        loss_fn(pid) -> (loss_tensor, params_list)  params 必须包含 policy+value 全部参数
        返回诊断 dict，含每粒子 loss、梯度范数、实际 delta_theta 范数、K 矩阵统计。
        """
        if self.theta is None:
            self.load_theta()
        theta = self.theta.clone().detach().requires_grad_(True)
        M = theta.shape[0]
        denom = float(self.n_params_tensors)   # 原版：参数张量个数，不是标量总数
        diag = {'n_particles': int(M), 'n_param_tensors': self.n_params_tensors,
                'total_scalars': self.total, 'denom_used': denom,
                'inner_lr': inner_lr, 'n_steps': n_steps, 'steps': []}

        for step in range(n_steps):
            grads = []
            losses = []
            gnorms = []
            for pid in range(M):
                self.particles_to_net(pid)
                loss, params = loss_fn(pid)
                params = list(params)
                g = torch.autograd.grad(loss, params, allow_unused=True)
                gvec = torch.cat([(gi if gi is not None else torch.zeros_like(p)).reshape(-1)
                                  for gi, p in zip(g, params)])
                grads.append(gvec)
                losses.append(float(loss.item())); gnorms.append(float(gvec.norm()))
            G = torch.stack(grads)
            K, gradK, h = svgd_kernel(theta, M)
            theta_before = theta.detach().clone()
            update = (torch.matmul(K, G) - gradK) / denom
            if not torch.isfinite(update).all():
                raise RuntimeError('SVGD update 含非有限值')
            theta = (theta - inner_lr * update).detach().requires_grad_(True)
            delta = (theta.detach() - theta_before)
            diag['steps'].append({
                'step': step,
                'losses_per_particle': losses,
                'grad_norms_per_particle': gnorms,
                'delta_theta_norm_per_particle': [float(delta[i].norm()) for i in range(M)],
                'delta_theta_norm_total': float(delta.norm()),
                'h': h,
                'K_diag': [float(K[i, i]) for i in range(M)],
                'K_offdiag_mean': float((K.sum() - K.diag().sum()) / (M * (M - 1))),
                'update_norm': float(update.norm()),
            })

        self.theta = theta.detach()
        self.particles_to_net(None)   # 粒子均值写回
        diag['theta_shape'] = list(self.theta.shape)
        diag['theta_particle_std_mean'] = float(self.theta.std(dim=0).mean())
        return diag


if __name__ == '__main__':
    LOG = io.open(r'D:/RCAIDE/_svgd2.log', 'w', encoding='utf-8')
    def log(*a):
        LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
    log('=== 原版 SVGD 复刻自检 ===')
    fp = FSAFPolicy()
    ad = SVGDMetaAdapter(fp)
    ad.load_theta()
    log('  theta shape = %s' % (tuple(ad.theta.shape),))
    log('  n_param_tensors = %d   total_scalars = %d' % (ad.n_params_tensors, ad.total))
    log('  原版分母 = n_param_tensors = %d（旧实现误用 %d）' % (ad.n_params_tensors, ad.total))
    log('')
    log('=== 核函数对照（原版公式）===')
    K, gradK, h = svgd_kernel(ad.theta, 5)
    log('  h = %.6f' % h)
    log('  K 对角 = %s' % [round(float(K[i, i]), 6) for i in range(5)])
    off = (K.sum() - K.diag().sum()) / 20
    log('  K 非对角均值 = %.6e' % float(off))
    log('  gradK 范数 = %.4f' % float(gradK.norm()))
    LOG.close(); print('done')