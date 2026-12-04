# -*- coding: utf-8 -*-
"""FSAF train_fsaf.py 单进程串行复现运行器（不改上游磁盘文件，补丁全部运行时注入）。

为什么需要这个文件：
  DSH 沙箱禁止程序打开 Windows 命名管道，multiprocessing.Queue / JoinableQueue 全部
  PermissionError [WinError 5]。上游 BatchRecorder（fsaf/RL/batchrecorder.py:316-317）
  一构造就建队列，因此 DQN 无法初始化。这里用「单进程串行」实现同一套接口替换它。

补丁清单（全部写入复现报告）：
  P1 [环境]   torch.cuda.set_device(0) / torch.cuda.manual_seed_all -> CPU 无操作。
  P2 [规模]   环境变量 FSAF_ITER 覆盖 n_iterations=1000（源码字符串替换后 exec，不落盘）。
  P3 [稳定性] plot_learning_curve_online 换空实现（它会另起 mp.Process）。
  P4 [兼容]   collections.Mapping 等 Py3.10 移除别名（_shim/sitecustomize.py 提供）。
  P5 [并行]   BatchRecorder -> SerialBatchRecorder：去掉 Queue/Process，worker 顺序执行；
              每个 worker 的 numpy/random/torch 全局 RNG 状态独立保存与恢复，尽量保持
              与「每 worker 独立进程」相同的随机语义。
              expert/demo worker（worker_id == n_workers）与上游一致地不参与 record_batch
              （上游每轮只投递 n_workers 个任务）。
"""
import os, sys, time, random
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'fsaf_src')
sys.path.insert(0, SRC)
os.chdir(SRC)
os.environ.setdefault('MPLBACKEND', 'Agg')
os.environ.setdefault('OMP_NUM_THREADS', '1')

import torch
torch.cuda.set_device = lambda *a, **k: None
torch.cuda.manual_seed_all = lambda s: None

# P6 [兼容] numpy>=1.23 删除了 np.asscalar / np.int 等别名，上游代码仍在用：
#   fsaf/environment/function_gym.py:82  np.int(...)
#   fsaf/environment/function_gym.py:586,594  np.asscalar(...)
#   fsaf/environment/objectives.py:344  np.asscalar(...)
if not hasattr(np, 'asscalar'):
    np.asscalar = lambda a: a.item()
if not hasattr(np, 'int'):
    np.int = int
if not hasattr(np, 'float'):
    np.float = float
if not hasattr(np, 'bool'):
    np.bool = bool
print('[patch P6] numpy asscalar/int/float/bool compat shims installed', flush=True)

import fsaf.RL.plot_learning_curve_online as _plco
def _noop_plot(*a, **k):
    print('[patch P3] plot skipped', flush=True)
_plco.plot_learning_curve_online = _noop_plot

import fsaf.RL.batchrecorder as _br
EnvRunner = _br.EnvRunner


class SerialBatchRecorder(object):
    """BatchRecorder 的单进程串行替身，接口与上游 BatchRecorder 一致。"""

    def __init__(self, size, env_id, env_seeds, policy_fn, n_workers, buffer,
                 n_steps=1, gamma=0.99, deterministic=False, metaAdapt=False, demo_prob=1 / 256):
        self.env_id = env_id
        self.deterministic = deterministic
        self.metaAdapt = metaAdapt
        self.buffer = buffer
        assert size > 0
        self.n_workers = n_workers
        self.size = size
        self.clear()
        assert len(env_seeds) == n_workers
        self.env_seeds = env_seeds
        self.worker_batch_sizes = [self.size // self.n_workers] * self.n_workers
        self.workers = []
        NW = self.n_workers + 1 if not self.metaAdapt else self.n_workers
        for i in range(NW):
            if i == self.n_workers:
                self.workers.append(EnvRunner(worker_id=i, size=10000, env_id=self.env_id, seed=10,
                                              policy_fn=policy_fn, task_queue=None, res_queue=None,
                                              deterministic=self.deterministic, epsilon=0,
                                              n_steps=1, gamma=1, demo_prob=1))
            else:
                self.workers.append(EnvRunner(worker_id=i, size=10000, env_id=self.env_id, seed=self.env_seeds[i],
                                              policy_fn=policy_fn, task_queue=None, res_queue=None,
                                              deterministic=self.deterministic,
                                              epsilon=0.4 ** (1 + i / (n_workers - 1) * 7) if n_workers != 1 else 0.5,
                                              n_steps=n_steps, gamma=gamma, demo_prob=0))
        # 每个 worker 的全局 RNG 状态（模拟独立进程）
        self._rng = [None] * len(self.workers)
        for i, w in enumerate(self.workers):
            w.set_all_seeds()
            self._rng[i] = self._grab_rng()

    @staticmethod
    def _grab_rng():
        return (np.random.get_state(), random.getstate(), torch.get_rng_state())

    @staticmethod
    def _put_rng(st):
        np.random.set_state(st[0])
        random.setstate(st[1])
        torch.set_rng_state(st[2])

    def _run_on(self, i):
        master = self._grab_rng()          # 主进程 RNG（对应上游的独立主进程）
        self._put_rng(self._rng[i])
        try:
            self.workers[i].record_batch()
        finally:
            self._rng[i] = self._grab_rng()  # worker 自己的 RNG 前进
            self._put_rng(master)            # 恢复主进程 RNG，避免串行执行污染其随机流

    def clear(self):
        self.cur_size = self.size
        self.worker_sizes = [0 for _ in range(self.n_workers)]
        self.memory = []
        self.worker_memories = [[] for _ in range(self.n_workers)]
        self.reward_sum = 0
        self.worker_reward_sums = [0 for _ in range(self.n_workers)]
        self.n_new = 0
        self.worker_n_news = [0 for _ in range(self.n_workers)]
        self.reward15 = []
        self.reward20 = []
        self.reward30 = []
        self.initial_rewards = []
        self.worker_initial_rewards = [[] for _ in range(self.n_workers)]
        self.worker_rewards15 = [[] for _ in range(self.n_workers)]
        self.worker_rewards20 = [[] for _ in range(self.n_workers)]
        self.worker_rewards30 = [[] for _ in range(self.n_workers)]
        self.terminal_rewards = []
        self.worker_terminal_rewards = [[] for _ in range(self.n_workers)]
        self.mem_size = 0

    def overview_dict(self):
        return {"size": self.size, "n_workers": self.n_workers,
                "env_seeds": self.env_seeds, "deterministic": self.deterministic}

    def record_batch(self, gamma, index, para=None):
        import itertools
        now = time.time()
        self.clear()
        # 上游把 n_workers 个 task 投进共享 task_queue，由 NW=n_workers+1 个 worker（含 expert）
        # 竞争领取；worker_id==n_workers 的那份 memory 进 buffer[index+1] 且不计入统计。
        # 串行版用固定 RNG 决定本轮谁领到任务，统计口径与上游一致。
        nw = len(self.workers)
        order = list(np.random.permutation(nw)[:self.n_workers])
        for i in order:
            self._run_on(i)
            w = self.workers[i]
            mem = w.memory
            for sample in mem:
                self.mem_size += len(sample[0])
                for k in range(len(sample[0])):
                    if len(sample) == 7 and sample[6][k] is True and not self.metaAdapt:
                        self.buffer[index + 1].add(sample[0][k], sample[1][k], sample[2][k],
                                                   sample[3][k], sample[4][k], sample[5][k])
                    else:
                        self.buffer[index].add(sample[0][k], sample[1][k], sample[2][k],
                                               sample[3][k], sample[4][k], sample[5][k])
            if i < self.n_workers:
                self.worker_reward_sums[i] += w.reward_sum
                self.worker_n_news[i] += w.n_new
                self.worker_initial_rewards[i] += w.initial_rewards
                self.worker_rewards15[i] += w.reward15
                self.worker_rewards20[i] += w.reward20
                self.worker_rewards30[i] += w.reward30
                self.worker_terminal_rewards[i] += w.terminal_rewards
        self.initial_rewards = list(itertools.chain.from_iterable(self.worker_initial_rewards))
        self.terminal_rewards = list(itertools.chain.from_iterable(self.worker_terminal_rewards))
        self.reward15 = list(itertools.chain.from_iterable(self.worker_rewards15))
        self.reward20 = list(itertools.chain.from_iterable(self.worker_rewards20))
        self.reward30 = list(itertools.chain.from_iterable(self.worker_rewards30))
        self.reward_sum = sum(self.worker_reward_sums)
        self.n_new = sum(self.worker_n_news)
        return time.time() - now

    def set_worker_weights(self, pi, theta=None, latent=None, particle=None):
        now = time.time()
        pi.to("cpu")
        sd = pi.state_dict()
        for w in self.workers:
            w.update_weights(sd, theta, latent, particle=particle)
        return time.time() - now

    def switch_task(self, lengthScale, kernel):
        for w in self.workers:
            w.env.unwrapped.f_opts["kernel"] = kernel
            w.env.unwrapped.general_setting(D=w.env.unwrapped.D)
            w.env.unwrapped.f_opts["lengthscale_low"] = lengthScale - 0.03
            w.env.unwrapped.f_opts["lengthscale_high"] = lengthScale + 0.03
            w.set_all_seeds()
            w.env.unwrapped.set_af_functions(af_fun=w.pi.af)
            w.clear()
        for i, w in enumerate(self.workers):
            self._rng[i] = self._grab_rng()

    def cleanup(self):
        for w in self.workers:
            try:
                w.env.close()
            except Exception:
                pass

    def get_batch_stats(self):
        d = {}
        d["size"] = len(self)
        d["worker_sizes"] = self.worker_sizes
        d["avg_step_reward"] = self.reward_sum / max(len(self), 1)
        d["avg_initial_reward"] = float(np.mean(self.initial_rewards)) if self.initial_rewards else float('nan')
        d["step15_reward"] = float(np.mean(self.reward15)) if self.reward15 else float('nan')
        d["step20_reward"] = float(np.mean(self.reward20)) if self.reward20 else float('nan')
        d["step30_reward"] = float(np.mean(self.reward30)) if self.reward30 else float('nan')
        d["avg_terminal_reward"] = float(np.mean(self.terminal_rewards)) if self.terminal_rewards else float('nan')
        d["avg_ep_reward"] = self.reward_sum / self.n_new if self.n_new else float('nan')
        d["avg_ep_len"] = len(self) / self.n_new if self.n_new else float('nan')
        d["n_new"] = self.n_new
        d["worker_n_news"] = self.worker_n_news
        return d

    def is_empty(self):
        return len(self) == 0

    def is_full(self):
        return len(self) == self.cur_size

    def __len__(self):
        return self.mem_size


def main():
    it = os.environ.get('FSAF_ITER')
    path = os.path.join(SRC, 'train_fsaf.py')
    src = open(path, encoding='utf-8').read()
    if it:
        old = 'n_iterations = 1000'
        if old not in src:
            raise SystemExit('cannot find n_iterations line')
        src = src.replace(old, 'n_iterations = %s' % int(it), 1)
        print('[patch P2] n_iterations 1000 -> %s' % it, flush=True)

    # P5: 在 exec 之前替换 DQN 模块里引用的 BatchRecorder 名字
    import fsaf.RL.DQN as _dqn
    _dqn.BatchRecorder = SerialBatchRecorder
    print('[patch P5] BatchRecorder -> SerialBatchRecorder (single process)', flush=True)

    g = {'__name__': '__main__', '__file__': path, '__builtins__': __builtins__}
    t0 = time.time()
    exec(compile(src, path, 'exec'), g)
    print('[done] %.1fs' % (time.time() - t0), flush=True)


if __name__ == '__main__':
    main()
