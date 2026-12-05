# -*- coding: utf-8 -*-
"""FSAF 训练 worker 子进程（socket 版，替代 multiprocessing.Process）。

上游 EnvRunner 继承 mp.Process，其 set_all_seeds / record_batch / update_weights /
switch_task 逻辑与「是否独立进程」无关，因此本文件直接复用上游 EnvRunner 类，
只把 task_queue / res_queue 换成与父进程的 socket 帧协议。

argv: SRC PORT WORKER_ID
握手: 连上后先发 {'hello': WORKER_ID}；父进程回 {'cmd':'init','cfg':{...}}；
      之后按 {'cmd': 'record_batch'|'set_weights'|'switch_task'|'bye'} 循环。
"""
import os, sys, socket, pickle, struct, time

SRC = sys.argv[1]
PORT = int(sys.argv[2])
WID = int(sys.argv[3])

sys.path.insert(0, SRC)
os.chdir(SRC)
os.environ.setdefault('MPLBACKEND', 'Agg')
os.environ.setdefault('OMP_NUM_THREADS', '1')
os.environ['CUDA_VISIBLE_DEVICES'] = ''   # worker 只用 CPU（上游 EnvRunner 的 pi 亦在 CPU）

import numpy as np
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

import torch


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


def main():
    from fsaf.policies.policies import NeuralAF
    from fsaf.RL.batchrecorder import EnvRunner

    s = socket.create_connection(('127.0.0.1', PORT), timeout=600)
    send(s, {'hello': WID})
    init = recv(s)
    if init is None or init.get('cmd') != 'init':
        raise SystemExit('bad init: %r' % (init,))
    cfg = init['cfg']
    opts = cfg['policy_options']

    # 子进程必须自己注册 gym 环境（上游在主进程 train_fsaf.py:112 注册；worker 是独立解释器）
    from gym.envs.registration import register, registry
    _eid = cfg['env_id']
    if _eid in registry.env_specs:
        del registry.env_specs[_eid]
    register(id=_eid, entry_point='fsaf.environment.function_gym:FSAF',
             max_episode_steps=cfg['max_episode_steps'], reward_threshold=None,
             kwargs=cfg['env_spec'])

    def policy_fn(observation_space, action_space, deterministic):
        return NeuralAF(observation_space=observation_space, action_space=action_space,
                        deterministic=deterministic, options=opts)

    env = EnvRunner(worker_id=WID, size=cfg['size'], env_id=cfg['env_id'], seed=cfg['seed'],
                    policy_fn=policy_fn, task_queue=None, res_queue=None,
                    epsilon=cfg['epsilon'], n_steps=cfg['n_steps'], gamma=cfg['gamma'],
                    deterministic=cfg['deterministic'], demo_prob=cfg['demo_prob'])
    send(s, {'ok': True, 'worker_id': WID, 'pid': os.getpid()})

    while True:
        msg = recv(s)
        if msg is None or msg['cmd'] == 'bye':
            try:
                env.env.close()
            except Exception:
                pass
            break
        cmd = msg['cmd']
        if cmd == 'record_batch':
            t0 = time.time()
            env.record_batch()
            payload = {'worker_id': WID, 'memory': env.memory, 'reward_sum': env.reward_sum,
                       'n_new': env.n_new, 'initial_rewards': env.initial_rewards,
                       'terminal_rewards': env.terminal_rewards, 'reward15': env.reward15,
                       'reward20': env.reward20, 'reward30': env.reward30,
                       't': time.time() - t0}
            send(s, {'ok': True, 'payload': payload})
        elif cmd == 'set_weights':
            sd = {k: torch.from_numpy(v) for k, v in msg['sd'].items()}
            env.update_weights(sd, msg['theta'], msg['latent'], particle=msg['particle'])
            send(s, {'ok': True})
        elif cmd == 'switch_task':
            env.env.unwrapped.f_opts['kernel'] = msg['kernel']
            env.env.unwrapped.general_setting(D=env.env.unwrapped.D)
            env.env.unwrapped.f_opts['lengthscale_low'] = msg['lengthScale'] - 0.03
            env.env.unwrapped.f_opts['lengthscale_high'] = msg['lengthScale'] + 0.03
            env.set_all_seeds()
            env.env.unwrapped.set_af_functions(af_fun=env.pi.af)
            env.clear()
            send(s, {'ok': True})
        elif cmd == 'clear_stats':
            send(s, {'ok': True})
        else:
            send(s, {'ok': False, 'err': 'unknown cmd %r' % cmd})
    s.close()


if __name__ == '__main__':
    main()
