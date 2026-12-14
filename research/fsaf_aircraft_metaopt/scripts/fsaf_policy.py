# -*- coding: utf-8 -*-
"""FSAF 真实采集网络（Issue #25 §2）。

严格复刻 pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae 的推理链：
  fsaf/policies/iclr2020_mlp.py : iclr2020_MLP
  fsaf/policies/policies.py     : NeuralAF.forward (line 66-88)
  fsaf/environment/function_gym.py : get_state (line 508-537) 特征构造

网络结构（来自 params_710）：
  policy_net : 4 -> 200 -> 200 -> 200 -> 200 -> 1   (ReLU)
  value_net  : 2 -> 200 -> 200 -> 200 -> 200 -> 1   (ReLU)

4 维输入特征顺序（feature_order_eval_envs）：
  0 posterior_mean    GP 后验均值
  1 posterior_std     GP 后验标准差
  2 incumbent         best-so-far（最大化语义）
  3 timestep_perc     t / T 预算进度

决策链（原版 forward）：
  logits = policy_net(states)                       # (N,)
  tT     = states[:, [t_idx, T_idx]]                # t_idx=-2, T_idx=-1 -> [incumbent, timestep_perc]
  values = value_net(tT)                            # (1,)
  af     = logits + values - mean(logits)           # 中心化后的采集分数
  action = argmax(af)

注意：
  1. 原版是**最大化**语义（get_incumbent = max(Y)，reward = min(y_max - Y) 的负简单遗憾）。
  2. 本模块不做任何 EI 计算。若 checkpoint 缺失，直接抛异常，绝不静默回退。
"""
import os, io, sys, json, hashlib, pickle
import numpy as np

try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
except ImportError as e:
    raise ImportError(
        'FSAF 需要 PyTorch。RCAIDE 环境无 torch 时请用 '
        'D:/Anaconda/envs/RCAIDE/python.exe 运行。原始错误: %s' % e)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
CKPT_DIR = r'D:/RCAIDE/research/fsaf_reproduction/checkpoints/iter_0710'

# 期望指纹（Issue #25 §2）
EXPECT_SHA = {
    'weights_710': '29559a8077fde8d3',
    'theta_710': '2179ae9337fefb6a',
    'params_710': '88cc1a5329ef622f',
    'stats_710': '5404fb7df74bea21',
}

N_FEATURES = 4
FEATURE_ORDER = ['posterior_mean', 'posterior_std', 'incumbent', 'timestep_perc']


class FSAFWeightError(Exception):
    pass


class MLP(nn.Module):
    """逐行复刻 fsaf/policies/iclr2020_mlp.py 的 iclr2020_MLP。"""

    def __init__(self, d_in, d_out, arch_spec, f_act=None):
        super(MLP, self).__init__()
        self.arch_spec = list(arch_spec)
        self.f_act = f_act
        self.is_linear = (self.arch_spec == [])
        if self.is_linear:
            self.fc = nn.ModuleList([nn.Linear(d_in, d_out)])
        else:
            if f_act is None:
                raise ValueError('arch_spec 非空时必须有激活函数')
            self.fc = nn.ModuleList([nn.Linear(d_in, self.arch_spec[0])])
            for i in range(1, len(self.arch_spec)):
                self.fc.append(nn.Linear(self.arch_spec[i - 1], self.arch_spec[i]))
            self.fc.append(nn.Linear(self.arch_spec[-1], d_out))

    def forward(self, X):
        Y = X
        if self.is_linear:
            return self.fc[0](Y)
        for layer in self.fc[:-1]:
            Y = self.f_act(layer(Y))
        return self.fc[-1](Y)


def _sha256_16(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()[:16]


def verify_checkpoint(ckpt_dir=None, strict=True):
    """核对 checkpoint 四个文件的 SHA256 前 16 位。"""
    d = ckpt_dir or CKPT_DIR
    out = {}
    for fn, exp in EXPECT_SHA.items():
        p = os.path.join(d, fn)
        if not os.path.exists(p):
            if strict:
                raise FSAFWeightError('checkpoint 文件缺失: %s' % p)
            out[fn] = {'exists': False}
            continue
        got = _sha256_16(p)
        out[fn] = {'path': p, 'sha256_16': got, 'expected': exp,
                   'ok': got == exp, 'bytes': os.path.getsize(p)}
        if strict and got != exp:
            raise FSAFWeightError(
                'checkpoint 指纹不符: %s 实际 %s 期望 %s' % (fn, got, exp))
    return out


class FSAFPolicy(object):
    """真实的 FSAF 采集网络（policy_net + value_net）。

    - 从 checkpoint 载入全部参数（strict=True，缺键即报错）
    - 提供 score(states) -> (af, logits, value) 的原版决策链
    - 支持参数快照/恢复（用于 Frozen 与 Adapted 的隔离）
    """

    def __init__(self, ckpt_dir=None, device='cpu'):
        d = ckpt_dir or CKPT_DIR
        self.ckpt_dir = d
        self.device = torch.device(device)
        self.fingerprint = verify_checkpoint(d, strict=True)

        pp = os.path.join(d, 'params_710')
        self.params = pickle.loads(open(pp, 'rb').read())
        po = self.params['policy_options']
        self.arch_spec = list(po['arch_spec'])
        self.arch_spec_value = list(po['arch_spec_value'])
        self.t_idx = int(po['t_idx'])
        self.T_idx = int(po['T_idx'])
        self.activations = po.get('activations', 'relu')
        f_act = F.relu if self.activations == 'relu' else torch.tanh

        self.policy_net = MLP(N_FEATURES, 1, self.arch_spec, f_act).to(self.device)
        self.value_net = MLP(2, 1, self.arch_spec_value, f_act).to(self.device)

        wp = os.path.join(d, 'weights_710')
        sd = torch.load(wp, map_location='cpu', weights_only=False)
        pk = {k[len('policy_net.'):]: v for k, v in sd.items() if k.startswith('policy_net.')}
        vk = {k[len('value_net.'):]: v for k, v in sd.items() if k.startswith('value_net.')}
        if not pk or not vk:
            raise FSAFWeightError('weights_710 中找不到 policy_net / value_net 参数')
        r1 = self.policy_net.load_state_dict(pk, strict=True)
        r2 = self.value_net.load_state_dict(vk, strict=True)
        self.policy_net.eval()
        self.value_net.eval()
        self.load_info = {'policy': str(r1), 'value': str(r2),
                          'n_policy_params': sum(p.numel() for p in self.policy_net.parameters()),
                          'n_value_params': sum(p.numel() for p in self.value_net.parameters())}
        self._init_snapshot = self.snapshot()

    # ---- 权重指纹 ----
    def weight_hash(self):
        h = hashlib.sha256()
        for m in (self.policy_net, self.value_net):
            for p in m.parameters():
                h.update(p.detach().cpu().numpy().tobytes())
        return h.hexdigest()

    def snapshot(self):
        return {n: p.detach().clone() for n, p in
                list(self.policy_net.named_parameters()) +
                [('value.' + n, p) for n, p in self.value_net.named_parameters()]}

    def restore(self, snap):
        with torch.no_grad():
            for n, p in self.policy_net.named_parameters():
                p.copy_(snap[n])
            for n, p in self.value_net.named_parameters():
                p.copy_(snap['value.' + n])

    # ---- 原版决策链 ----
    def forward_raw(self, states):
        """states: (N, 4) numpy -> (af (N,), logits (N,), value scalar)"""
        s = torch.from_numpy(np.asarray(states, dtype=np.float32)).to(self.device)
        if s.dim() != 2 or s.shape[1] != N_FEATURES:
            raise ValueError('states 必须是 (N, %d)，实际 %s' % (N_FEATURES, tuple(s.shape)))
        s3 = s.unsqueeze(0)
        logits = self.policy_net.forward(s3).squeeze(2)
        tT = s3[:, [0], [self.t_idx, self.T_idx]]
        values = self.value_net.forward(tT).squeeze(1)
        af = logits + values.reshape(-1, 1) - logits.mean(dim=1, keepdim=True)
        return af.squeeze(0), logits.squeeze(0), float(values.reshape(-1)[0].item())

    def score(self, states):
        """返回纯 numpy 的采集分数（最大化语义，越大越好）。"""
        with torch.no_grad():
            af, lg, v = self.forward_raw(states)
        return {'af': af.detach().cpu().numpy(),
                'logits': lg.detach().cpu().numpy(),
                'value': v}

    def select(self, states):
        """返回 argmax 动作索引（原版 act() 的 greedy 分支）。"""
        s = self.score(states)
        return int(np.argmax(s['af'])), s


def build_state(gp_mean, gp_std, incumbent, timestep_perc):
    """按原版 get_state 的顺序拼 4 维状态。"""
    n = len(gp_mean)
    return np.stack([
        np.asarray(gp_mean, dtype=np.float32).ravel(),
        np.asarray(gp_std, dtype=np.float32).ravel(),
        np.full(n, float(incumbent), dtype=np.float32),
        np.full(n, float(timestep_perc), dtype=np.float32),
    ], axis=1)


if __name__ == '__main__':
    LOG = io.open(r'D:/RCAIDE/_fsaf_net.log', 'w', encoding='utf-8')
    def log(*a):
        LOG.write(' '.join(str(x) for x in a) + chr(10)); LOG.flush()
    log('=== FSAF 网络自检 ===')
    p = FSAFPolicy()
    log('  arch_spec = %s' % p.arch_spec)
    log('  t_idx=%d T_idx=%d' % (p.t_idx, p.T_idx))
    log('  load_info = %s' % json.dumps(p.load_info))
    log('  权重哈希 = %s' % p.weight_hash()[:16])
    rng = np.random.default_rng(0)
    N = 6
    st = build_state(rng.normal(0, 1, N), np.abs(rng.normal(.5, .2, N)), 0.3, 0.1)
    sc = p.score(st)
    log('  af = %s' % np.round(sc['af'], 4).tolist())
    log('  argmax = %d' % int(np.argmax(sc['af'])))
    log('')
    log('=== 参数快照/恢复 ===')
    h0 = p.weight_hash()
    snap = p.snapshot()
    with torch.no_grad():
        for q in p.policy_net.parameters():
            q.add_(0.1)
    h1 = p.weight_hash()
    p.restore(snap)
    h2 = p.weight_hash()
    log('  原哈希     = %s' % h0[:16])
    log('  扰动后     = %s  (变化=%s)' % (h1[:16], h0 != h1))
    log('  恢复后     = %s  (一致=%s)' % (h2[:16], h2 == h0))
    LOG.close(); print('done')