# -*- coding: utf-8 -*-
"""MetaBO-T 并行适配层（PPO 版，绕过 mp.Queue 沙箱限制）。

上游 fsaf/RL/ppo_batchrecorder.py 的 BatchRecorder 用 mp.JoinableQueue + mp.Queue，
本机沙箱下 PermissionError(13)。本模块用 subprocess + 127.0.0.1 socket 长度前缀帧
实现同接口的 ParallelPPOBatchRecorder，并 monkeypatch 到 fsaf.RL.ppo 命名空间。

用法：
    from run_metabo_transfer_parallel import patch_ppo, ParallelPPOBatchRecorder
    patch_ppo()                      # 把 PPO 模块里的 BatchRecorder 换掉
    from fsaf.RL.ppo import PPO      # 之后再 import PPO
    # 然后照 MetaBO_transfer 的流程构造 ppo_spec 并 PPO(...).train()
"""
import os, sys, socket, pickle, struct, subprocess, time, itertools, random, copy
import numpy as np
import collections, collections.abc as _abc
for _n in ('Mapping','MutableMapping','Sequence','Iterable','Callable'):
    if not hasattr(collections,_n):
        setattr(collections,_n,getattr(_abc,_n))
import random as _random

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'fsaf_src')
sys.path.insert(0, SRC)
os.chdir(SRC)
os.environ.setdefault('MPLBACKEND', 'Agg')
os.environ.setdefault('OMP_NUM_THREADS', '1')

PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
WORKER = os.path.join(HERE, '_ppo_worker.py')


def send(sock, obj):
    data = pickle.dumps(obj, protocol=4)
    sock.sendall(struct.pack('!Q', len(data)) + data)


def recv(sock):
    buf = b''
    while len(buf) < 8:
        c = sock.recv(8 - len(buf))
        if not c:
            return None
        buf += c
    n = struct.unpack('!Q', buf)[0]
    buf = b''
    while len(buf) < n:
        c = sock.recv(min(1 << 22, n - len(buf)))
        if not c:
            return None
        buf += c
    return pickle.loads(buf)


class ParallelPPOBatchRecorder(object):
    """接口逐方法对齐上游 fsaf.RL.ppo_batchrecorder.BatchRecorder。"""

    def __init__(self, size, env_id, env_seeds, policy_fn, n_workers, deterministic=False,
                 env_spec=None, policy_options=None):
        assert size > 0
        self.n_workers = int(n_workers)
        self.size = int(size)
        self.env_id = env_id
        self.env_seeds = list(env_seeds)
        self.deterministic = deterministic
        assert len(self.env_seeds) == self.n_workers
        self.worker_batch_sizes = [self.size // self.n_workers] * self.n_workers
        assert self.size - sum(self.worker_batch_sizes) == 0, \
            'All workers shall get assigned the same batch size!'
        self.clear()

        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(('127.0.0.1', 0))
        self._srv.listen(self.n_workers)
        port = self._srv.getsockname()[1]

        self._procs = []
        if env_spec is None:
            env_spec = _CFG.get('env_spec')
        if policy_options is None:
            policy_options = _CFG.get('policy_options')
        if policy_options is None:
            raise ValueError('policy_options is required (call set_cfg or pass explicitly)')
        cfg = {
            'policy_options': policy_options,
            'env_id': env_id,
            'max_episode_steps': int(env_spec['T']) if env_spec else 100,
            'env_spec': env_spec,
            'size': self.worker_batch_sizes[0],
            'seed': 0,
            'deterministic': bool(deterministic),
        }
        for i in range(self.n_workers):
            env = dict(os.environ)
            env['CUDA_VISIBLE_DEVICES'] = ''
            env['MPLBACKEND'] = 'Agg'
            env['OMP_NUM_THREADS'] = '1'
            env['PYTHONIOENCODING'] = 'utf-8'
            p = subprocess.Popen([PY, WORKER, SRC, str(port), str(i)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=env)
            self._procs.append(p)

        self._conns = [None] * self.n_workers
        deadline = time.time() + 300
        while any(c is None for c in self._conns):
            if time.time() > deadline:
                raise RuntimeError('worker handshake timeout')
            self._srv.settimeout(5.0)
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            conn.settimeout(1800)
            hello = recv(conn)
            if not hello or 'hello' not in hello:
                conn.close(); continue
            wid = int(hello['hello'])
            send(conn, {'cmd': 'init', 'cfg': dict(cfg, seed=int(self.env_seeds[wid]))})
            ack = recv(conn)
            if not ack or not ack.get('ok'):
                raise RuntimeError('worker %d init failed: %r' % (wid, ack))
            self._conns[wid] = conn
        self._srv.close()

    # ---------------- 上游同接口 ----------------
    def clear(self):
        self.cur_size = self.size
        self.worker_sizes = [0 for _ in range(self.n_workers)]
        self.memory = []
        self.worker_memories = [[] for _ in range(self.n_workers)]
        self.reward_sum = 0
        self.worker_reward_sums = [0 for _ in range(self.n_workers)]
        self.n_new = 0
        self.worker_n_news = [0 for _ in range(self.n_workers)]
        self.initial_rewards = []
        self.worker_initial_rewards = [[] for _ in range(self.n_workers)]
        self.terminal_rewards = []
        self.worker_terminal_rewards = [[] for _ in range(self.n_workers)]

    def overview_dict(self):
        return {'size': self.size, 'n_workers': self.n_workers,
                'worker_batch_sizes': self.worker_batch_sizes,
                'env_seeds': self.env_seeds, 'deterministic': self.deterministic}

    def record_batch(self, gamma, lam):
        now = time.time()
        for c in self._conns:
            send(c, {'cmd': 'record_batch', 'gamma': gamma, 'lam': lam})
        self.clear()
        got = [None] * self.n_workers
        # 逐连接顺序读（每个 worker 恰好回一帧，各自独立 socket，不会互相阻塞）
        for wid, c in enumerate(self._conns):
            r = recv(c)
            if r is None or not r.get('ok'):
                raise RuntimeError('worker %d record_batch failed: %r' % (wid, r))
            got[wid] = r['payload']
        for wid, pl in enumerate(got):
            cur_memory = pl['memory']
            self.worker_memories[wid] += list(cur_memory)
            self.worker_sizes[wid] += len(cur_memory)
            self.worker_reward_sums[wid] += pl['reward_sum']
            self.worker_n_news[wid] += pl['n_new']
            self.worker_initial_rewards[wid] += list(pl['initial_rewards'])
            self.worker_terminal_rewards[wid] += list(pl['terminal_rewards'])
        self.memory = list(itertools.chain.from_iterable(
            [self.worker_memories[i] for i in range(self.n_workers)]))
        self.initial_rewards = list(itertools.chain.from_iterable(self.worker_initial_rewards))
        self.terminal_rewards = list(itertools.chain.from_iterable(self.worker_terminal_rewards))
        assert self.is_full(), 'len=%d cur_size=%d' % (len(self), self.cur_size)
        self.reward_sum = sum(self.worker_reward_sums)
        self.n_new = sum(self.worker_n_news)
        return time.time() - now

    def set_worker_weights(self, pi):
        now = time.time()
        pi.to('cpu')
        sd = {k: v.detach().cpu().numpy() for k, v in pi.state_dict().items()}
        for c in self._conns:
            send(c, {'cmd': 'set_pi_weights', 'sd': sd})
        for wid, c in enumerate(self._conns):
            r = recv(c)
            if r is None or not r.get('ok'):
                raise RuntimeError('worker %d set weights failed: %r' % (wid, r))
        return time.time() - now

    def cleanup(self):
        for c in self._conns:
            try:
                send(c, {'cmd': 'bye'})
            except Exception:
                pass
        for p in self._procs:
            try:
                p.wait(timeout=10)
            except Exception:
                p.kill()
        for c in self._conns:
            try:
                c.close()
            except Exception:
                pass

    def sample(self, batch_size):
        return random.sample(self.memory, batch_size)

    def get_batch_stats(self):
        assert self.is_full()
        bs = dict()
        bs['size'] = len(self)
        bs['worker_sizes'] = self.worker_sizes
        bs['avg_step_reward'] = self.reward_sum / len(self)
        bs['avg_initial_reward'] = np.mean(self.initial_rewards)
        bs['avg_terminal_reward'] = np.mean(self.terminal_rewards)
        bs['avg_ep_reward'] = self.reward_sum / self.n_new
        bs['avg_ep_len'] = len(self) / self.n_new
        bs['n_new'] = self.n_new
        bs['worker_n_news'] = self.worker_n_news
        return bs

    def iterate(self, minibatch_size, shuffle):
        assert self.is_full()
        pos = 0
        idx = list(range(len(self)))
        if shuffle:
            random.shuffle(idx)
        while pos < len(self):
            if pos + 2 * minibatch_size > len(self):
                cur = len(self) - pos
            else:
                cur = minibatch_size
            cur_idx = idx[pos:pos + cur]
            yield [self.memory[i] for i in cur_idx]
            pos += cur

    def is_empty(self):
        return len(self) == 0

    def is_full(self):
        return len(self) == self.cur_size

    def __len__(self):
        return len(self.memory)


_CFG = {}


def set_cfg(env_spec, policy_options):
    """PPO.__init__ 调用 BatchRecorder 时只传 5 个参数，env_spec/policy_options 由这里注入。"""
    _CFG['env_spec'] = env_spec
    _CFG['policy_options'] = policy_options


_ORIG = {}


def patch_ppo():
    """把 fsaf.RL.ppo 命名空间里的 BatchRecorder 换成并行版。"""
    import fsaf.RL.ppo as M
    if 'BatchRecorder' in _ORIG:
        return M
    _ORIG['BatchRecorder'] = M.BatchRecorder
    M.BatchRecorder = ParallelPPOBatchRecorder
    return M