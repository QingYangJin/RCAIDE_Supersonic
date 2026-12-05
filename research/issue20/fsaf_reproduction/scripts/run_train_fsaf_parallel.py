# -*- coding: utf-8 -*-
"""FSAF train_fsaf.py 真并行复现运行器（subprocess + socket，不改上游磁盘文件）。

背景（A0 结论，见 A0 差异表）：
  DSH workspace-write 沙箱下 multiprocessing 的 Queue / Pipe / Pool 全部 PermissionError
  [WinError 5]（spawn 子进程在 multiprocessing/reduction.py:79 _winapi.DuplicateHandle 被拒）。
  上游 fsaf/RL/batchrecorder.py 一构造就建 mp.JoinableQueue + mp.Queue，故 DQN 无法初始化。
  但 subprocess.Popen + 127.0.0.1 TCP socket + 长度前缀 pickle 实测可用且真并行
  （_a0_mpsubproc_proto.py：4×3s 任务 3.00s 完成，非串行）。

本文件的定位：
  用 ParallelBatchRecorder 替换上游 BatchRecorder，接口逐方法对齐。上游 EnvRunner 的
  record_batch / update_weights / switch_task 语义**原样复用**（worker 子进程里直接
  import 上游 EnvRunner），改变的只有进程间通信方式。

与上游「共享 task_queue 竞争领取」的等价性：
  上游每轮往 JoinableQueue 投 n_workers 个 task，由 NW=n_workers+1 个 worker（含 expert）
  竞争领取，未被领到的 worker 本轮不前进。本实现用主进程 np.random.permutation(NW)
  取前 n_workers 个作为本轮执行者（与串行版 SerialBatchRecorder 完全相同的近似），
  未选中的 worker 保持 next_state / RNG 不动，等价于「没抢到」。随后并行下发、并行收取。

补丁清单（全部写入复现报告）：
  P1 [环境]   保留上游 torch.cuda.set_device(0)（本机 CUDA 已可用，不再打 CPU 补丁；
              这是相对上一轮 CPU-only 的关键变化）
  P2 [规模]   FSAF_ITER 覆盖 n_iterations（源码字符串替换后 exec，不落盘）
  P3 [稳定性] plot_learning_curve_online 换空实现（它另起 mp.Process）
  P4 [兼容]   collections.Mapping 等 Py3.10 移除别名
  P5 [并行]   BatchRecorder -> ParallelBatchRecorder（socket 进程池）
  P6 [兼容]   numpy asscalar/int/float/bool 垫片
  P7 [可见性] 每轮把 stats 增量写进 JSONL（便于中途检查、断点诊断；不影响训练语义）
"""
import os, sys, time, json, socket, struct, pickle, subprocess, atexit, itertools

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'fsaf_src')
WORKER = os.path.join(HERE, '_fsaf_worker.py')
sys.path.insert(0, SRC)
os.chdir(SRC)
os.environ.setdefault('MPLBACKEND', 'Agg')
os.environ.setdefault('OMP_NUM_THREADS', '1')

import torch

# ---------------------------------------------------------------- P6 兼容垫片
if not hasattr(np, 'asscalar'):
    np.asscalar = lambda a: a.item()
if not hasattr(np, 'int'):
    np.int = int
if not hasattr(np, 'float'):
    np.float = float
if not hasattr(np, 'bool'):
    np.bool = bool
import collections, collections.abc as _abc
for _n in ('Mapping', 'MutableMapping', 'Sequence', 'Iterable', 'Callable'):
    if not hasattr(collections, _n):
        setattr(collections, _n, getattr(_abc, _n))
print('[patch P6] numpy/collections compat shims installed', flush=True)

# ---------------------------------------------------------------- P3
import fsaf.RL.plot_learning_curve_online as _plco
_plco.plot_learning_curve_online = lambda *a, **k: None
print('[patch P3] plot_learning_curve_online -> noop', flush=True)


def _send(sock, obj):
    data = pickle.dumps(obj, protocol=4)
    sock.sendall(struct.pack('!Q', len(data)) + data)


def _recv(sock):
    buf = b''
    while len(buf) < 8:
        c = sock.recv(8 - len(buf))
        if not c:
            raise EOFError('worker closed')
        buf += c
    n = struct.unpack('!Q', buf)[0]
    buf = b''
    while len(buf) < n:
        c = sock.recv(min(1 << 22, n - len(buf)))
        if not c:
            raise EOFError('worker closed mid-frame')
        buf += c
    return pickle.loads(buf)


def _to_cpu(x):
    """保留 torch 类型（上游 get_weights_target_net 依赖 .view() 等 tensor 语义），只搬到 CPU。"""
    if isinstance(x, torch.Tensor):
        return x.detach().cpu()
    if isinstance(x, (list, tuple)):
        return [_to_cpu(v) for v in x]
    return x


class ParallelBatchRecorder(object):
    """上游 BatchRecorder 的 socket 进程池替身：接口同名同签名同统计口径。"""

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
        self.NW = n_workers + 1 if not metaAdapt else n_workers

        # policy_options 由 DQN 传入的 policy_fn 闭包捕获，无法直接取；改从 dqn_spec 走
        # （ParallelBatchRecorder 在 DQN.__init__ 里被调用时，params 里的 policy_options 在这里
        #  通过 policy_fn 的 closure 取不到，故由模块级 _POLICY_OPTIONS 注入，见 main()。）
        opts = _POLICY_OPTIONS

        # ---- 建监听 socket，启动 NW 个 worker 子进程
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(('127.0.0.1', 0))
        self.srv.listen(self.NW)
        port = self.srv.getsockname()[1]
        self.wlog = open(os.path.join(HERE, '_parallel_worker.log'), 'ab')
        t0 = time.time()
        self.procs = []
        for i in range(self.NW):
            self.procs.append(subprocess.Popen(
                [sys.executable, WORKER, SRC, str(port), str(i)],
                stdout=self.wlog, stderr=subprocess.STDOUT))
        # accept，按 hello 里的 worker_id 归位
        self.conns = [None] * self.NW
        for _ in range(self.NW):
            c, _a = self.srv.accept()
            c.settimeout(3600)
            hello = _recv(c)
            wid = int(hello['hello'])
            assert self.conns[wid] is None, 'duplicate worker_id %d' % wid
            self.conns[wid] = c

        # ---- 逐个下发 init 配置
        for i in range(self.NW):
            if i == n_workers:
                cfg = dict(worker_id=i, size=10000, env_id=env_id, seed=10, epsilon=0.0,
                           n_steps=1, gamma=1.0, deterministic=deterministic, demo_prob=1.0)
            else:
                cfg = dict(worker_id=i, size=10000, env_id=env_id, seed=env_seeds[i],
                           epsilon=(0.4 ** (1 + i / (n_workers - 1) * 7) if n_workers != 1 else 0.5),
                           n_steps=n_steps, gamma=gamma, deterministic=deterministic, demo_prob=0.0)
            cfg['policy_options'] = opts
            cfg['env_spec'] = _ENV_SPEC
            cfg['max_episode_steps'] = _ENV_SPEC.get('T_max', _ENV_SPEC.get('T'))
            _send(self.conns[i], {'cmd': 'init', 'cfg': cfg})
        for i in range(self.NW):
            r = _recv(self.conns[i])
            assert r.get('ok'), r
        self.startup_s = time.time() - t0
        print('[P5] %d worker processes up in %.2fs' % (self.NW, self.startup_s), flush=True)
        atexit.register(self._atexit_kill)

    # ------------------------------------------------------------------ 状态
    def _atexit_kill(self):
        for p in getattr(self, 'procs', []):
            try:
                if p.poll() is None:
                    p.kill()
            except Exception:
                pass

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

    # ------------------------------------------------------------ record_batch
    def record_batch(self, gamma, index, para=None):
        now = time.time()
        self.clear()
        # 上游 NW 个 worker 竞争 n_workers 个 task
        nw = self.NW
        chosen = list(np.random.permutation(nw)[:self.n_workers])
        task = {'cmd': 'record_batch'}
        for i in chosen:
            _send(self.conns[i], task)
        # 全部 worker 已在并行执行；按 chosen 顺序阻塞收（收的顺序不影响结果，只影响返回顺序）
        results = {}
        for i in chosen:
            r = _recv(self.conns[i])
            assert r.get('ok'), r
            results[i] = r['payload']

        for i in chosen:
            p = results[i]
            for sample in p['memory']:
                self.mem_size += len(sample[0])
                for k in range(len(sample[0])):
                    if len(sample) == 7 and sample[6][k] is True and not self.metaAdapt:
                        self.buffer[index + 1].add(sample[0][k], sample[1][k], sample[2][k],
                                                   sample[3][k], sample[4][k], sample[5][k])
                    else:
                        self.buffer[index].add(sample[0][k], sample[1][k], sample[2][k],
                                               sample[3][k], sample[4][k], sample[5][k])
            if i != self.n_workers:
                self.worker_reward_sums[i] += p['reward_sum']
                self.worker_n_news[i] += p['n_new']
                self.worker_initial_rewards[i] += p['initial_rewards']
                self.worker_rewards15[i] += p['reward15']
                self.worker_rewards20[i] += p['reward20']
                self.worker_rewards30[i] += p['reward30']
                self.worker_terminal_rewards[i] += p['terminal_rewards']

        self.initial_rewards = list(itertools.chain.from_iterable(self.worker_initial_rewards))
        self.terminal_rewards = list(itertools.chain.from_iterable(self.worker_terminal_rewards))
        self.reward15 = list(itertools.chain.from_iterable(self.worker_rewards15))
        self.reward20 = list(itertools.chain.from_iterable(self.worker_rewards20))
        self.reward30 = list(itertools.chain.from_iterable(self.worker_rewards30))
        self.reward_sum = sum(self.worker_reward_sums)
        self.n_new = sum(self.worker_n_news)
        return time.time() - now

    # ------------------------------------------------------------- 权重广播
    def set_worker_weights(self, pi, theta=None, latent=None, particle=None):
        now = time.time()
        pi.to('cpu')
        sd = {k: v.detach().cpu().numpy() for k, v in pi.state_dict().items()}
        msg = {'cmd': 'set_weights', 'sd': sd, 'theta': _to_cpu(theta),
               'latent': _to_cpu(latent), 'particle': particle}
        for c in self.conns:
            _send(c, msg)
        for c in self.conns:
            r = _recv(c)
            assert r.get('ok'), r
        return time.time() - now

    def switch_task(self, lengthScale, kernel):
        msg = {'cmd': 'switch_task', 'lengthScale': float(lengthScale), 'kernel': str(kernel)}
        for c in self.conns:
            _send(c, msg)
        for c in self.conns:
            r = _recv(c)
            assert r.get('ok'), r

    def cleanup(self):
        for c in self.conns:
            try:
                _send(c, {'cmd': 'bye'})
            except Exception:
                pass
        for p in self.procs:
            try:
                p.wait(timeout=30)
            except Exception:
                p.kill()

    # ----------------------------------------------------------------- 统计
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


_POLICY_OPTIONS = None
_ENV_SPEC = None


def main():
    global _POLICY_OPTIONS
    it = os.environ.get('FSAF_ITER')
    path = os.path.join(SRC, 'train_fsaf.py')
    src = open(path, encoding='utf-8').read()

    # 从源码里把 dqn_spec["policy_options"] 抠出来（DQN 内部的 policy_fn 是 closure，取不到）
    # 做法：执行「从文件头到 dqn_spec 赋值结束」的前缀（含 n_iterations/batch_size 等常量定义）
    import ast
    tree = ast.parse(src)
    end = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == 'dqn_spec' for t in node.targets):
            end = node.end_lineno
            break
    assert end is not None, 'dqn_spec not found'
    prefix = '\n'.join(src.splitlines()[:end])
    ns = {'__file__': path, '__name__': '__main__', '__builtins__': __builtins__}
    exec(compile(prefix, path, 'exec'), ns)
    _POLICY_OPTIONS = ns['dqn_spec']['policy_options']
    global _ENV_SPEC
    _ENV_SPEC = ns['env_spec']
    print('[P5] policy_options arch=%s' % (_POLICY_OPTIONS['arch_spec'],), flush=True)

    # P3b: 上游用 mp.Process 起在线画图子进程（spawn 下要 pickle lambda，且沙箱下 mp 不可用）
    # 画图已被 P3 变为 noop，这里把这三行替换为空操作，其余逻辑不变。
    for _o, _n in (
        ('p = mp.Process(target=plot_learning_curve_online, kwargs={"logpath": logpath, "reload": True})',
         'p = None  # [patch P3b] online plot disabled'),
        ('p.start()', 'pass  # [patch P3b]'),
        ('p.terminate()', 'pass  # [patch P3b]'),
    ):
        src = src.replace(_o, _n, 1)
    print('[patch P3b] mp.Process(plot) -> noop', flush=True)

    if it:
        old = 'n_iterations = 1000'
        if old not in src:
            raise SystemExit('cannot find n_iterations line')
        src = src.replace(old, 'n_iterations = %s' % int(it), 1)
        print('[patch P2] n_iterations 1000 -> %s' % it, flush=True)

    # P8 [复验] FSAF_SEED 覆盖独立训练 seed：策略/元参数 RNG（DQN.set_all_seeds 用 params["seed"]）
    # 与各 worker 环境 RNG（env_seeds）必须同时偏移，否则「换 seed」只换了一半随机性。
    sd = os.environ.get('FSAF_SEED')
    if sd:
        _old_s = '"seed": 0,'
        _old_e = '"env_seeds": list(range(n_workers)),'
        for _o, _what in ((_old_s, 'seed'), (_old_e, 'env_seeds')):
            if _o not in src:
                raise SystemExit('cannot find %s line for P8' % _what)
        S = int(sd)
        src = src.replace(_old_s, '"seed": %d,' % S, 1)
        src = src.replace(_old_e, '"env_seeds": list(range(%d, %d)),' % (S * 1000, S * 1000 + 5), 1)
        print('[patch P8] seed -> %d, env_seeds -> range(%d,%d)' % (S, S * 1000, S * 1000 + 5), flush=True)

    import fsaf.RL.DQN as _dqn
    _dqn.BatchRecorder = ParallelBatchRecorder
    print('[patch P5] BatchRecorder -> ParallelBatchRecorder (socket multiprocess)', flush=True)

    g = {'__name__': '__main__', '__file__': path, '__builtins__': __builtins__}
    t0 = time.time()
    exec(compile(src, path, 'exec'), g)
    print('[done] %.1fs' % (time.time() - t0), flush=True)


if __name__ == '__main__':
    main()
