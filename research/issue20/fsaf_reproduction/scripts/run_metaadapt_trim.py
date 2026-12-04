# -*- coding: utf-8 -*-
"""FSAF 5-shot 适配（metaAdapt）复现 —— 裁剪版

对应上游 evaluate_fsaf_blackbox.py:86-90 的 metaAdapt 步骤：
    metaAdapt(best_iter=710, iter=5, dim, kernel, shot=5, logpath, shot_path, env_spec)
    copy weights/stats/params/theta_{best_iter} -> shot_path
    test_iters=[0,1,2,3,4,5]（li==0 用 weights_{best_iter}，li>0 用 weights_{li-1}）

本版与上游的差异（写入复现报告「补丁/偏差」）：
  M1 best_iter 由 CLI 给（上游硬编码 710）；本轮用 self_trained 的 20。
  M2 n_workers 由 metaAdapt 内部 shot(=5) 决定，单进程串行（上游真并行进程）。
  M3 只评 FSAF（5-shot 适配只影响 FSAF），基线不重跑。
  M4 gym env 的 max_episode_steps 用 env_spec['T']（与上游一致）。
"""
import os, sys, time, json, argparse, shutil
import numpy as np

import collections, collections.abc
for _n in ('Mapping', 'Sequence', 'MutableMapping', 'MutableSequence', 'Iterable', 'Iterator',
           'Callable', 'Hashable', 'Set', 'MutableSet', 'KeysView', 'ItemsView', 'ValuesView'):
    if not hasattr(collections, _n):
        setattr(collections, _n, getattr(collections.abc, _n))

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'fsaf_src')
sys.path.insert(0, SRC)
os.chdir(SRC)
os.environ.setdefault('MPLBACKEND', 'Agg')
os.environ.setdefault('OMP_NUM_THREADS', '1')

import torch
torch.cuda.set_device = lambda *a, **k: None
torch.cuda.manual_seed_all = lambda s: None
if not hasattr(np, 'asscalar'): np.asscalar = lambda a: a.item()
if not hasattr(np, 'int'): np.int = int
if not hasattr(np, 'float'): np.float = float
if not hasattr(np, 'bool'): np.bool = bool

import gym
from gym.envs.registration import register, registry
import itertools
import fsaf.RL.test_recorder as tr
import fsaf.eval.evaluate as ev
from namedlist import namedlist
Transition = tr.Transition

import fsaf.RL.batchrecorder as _br
EnvRunner = _br.EnvRunner


class SerialBatchRecorder(object):
    """与 run_train_fsaf_serial.py 中同名类完全一致（batchrecorder 版替身）。"""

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
        self._rng = [None] * len(self.workers)
        for i, w in enumerate(self.workers):
            w.set_all_seeds()
            self._rng[i] = self._grab_rng()

    @staticmethod
    def _grab_rng():
        return (np.random.get_state(), __import__('random').getstate(), torch.get_rng_state())

    @staticmethod
    def _put_rng(st):
        np.random.set_state(st[0])
        __import__('random').setstate(st[1])
        torch.set_rng_state(st[2])

    def _run_on(self, i):
        master = self._grab_rng()
        self._put_rng(self._rng[i])
        try:
            self.workers[i].record_batch()
        finally:
            self._rng[i] = self._grab_rng()
            self._put_rng(master)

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
        now = time.time()
        self.clear()
        nw = len(self.workers)
        order = list(np.random.permutation(nw)[:self.n_workers])
        for i in order:
            self._run_on(i)
            w = self.workers[i]
            for sample in w.memory:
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
        for i in range(len(self.workers)):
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


# patch: DQN 直接 import 了 BatchRecorder 这个名字
import fsaf.RL.DQN as _dqn
_dqn.BatchRecorder = SerialBatchRecorder

# patch: metaAdapt 直接 import 了 plot_learning_curve_online 这个名字
import metaAdapt as _ma
def _noop_plot(*a, **k):
    print('[patch M5] plot skipped', flush=True)
_ma.plot_learning_curve_online = _noop_plot

# 黑盒环境所需常量（与 run_eval_blackbox_trim.py 一致）
F_TYPES = ["STYBLINSKI_TANG", "egg", "ackley", "DIXON_PRICE", "POWELL"]
N_INITS = [5, 5, 0, 0, 10]
DIMS = [2, 2, 2, 7, 10]
LENGTH_SCALES = [
    [0.175, 0.175],
    [0.034, 0.085],
    [0.07, 0.018],
    [0.922, 0.820, 0.778, 0.647, 0.394, 0.355, 0.279],
    [5.582, 0.786, 4.595, 2.815, 1.068, 0.851, 3.076, 2.796, 0.860, 5.623],
]


def build_env_spec(idx, T=50, reward_transformation="neg_log10"):
    """上游 evaluate_fsaf_blackbox.py:57-83 的 FSAF env_spec。

    reward_transformation：适配阶段用上游的 'neg_log10'（与训练一致）；
    评测阶段用 'none'（原始 simple regret，与论文 Figure 2 指标定义一致）。
    """
    return {
        "env_id": "FSAF-{}D{}-v0".format(DIMS[idx], F_TYPES[idx]),
        "D": DIMS[idx],
        "f_type": F_TYPES[idx],
        "f_opts": {
            "bound_translation": 0.1,
            "bound_scaling": 0.1,
            "kernel": "RBF",
            "min_regret": 1e-20,
            "mix_kernel": False,
            "metaTrainShot": 5,
        },
        "features": ["posterior_mean", "posterior_std", "incumbent", "timestep_perc"],
        "T": T,
        "T_training": None,
        "n_init_samples": N_INITS[idx],
        "pass_X_to_pi": False,
        "kernel": "RBF",
        "kernel_lengthscale": LENGTH_SCALES[idx],
        "kernel_variance": 1,
        "noise_variance": 8.9e-16,
        "use_prior_mean_function": False,
        "local_af_opt": True,
        "N_MS": 10000,
        "N_S": 2000,
        "N_LS": 1000,
        "k": 10,
        "reward_transformation": reward_transformation,
    }


class SerialBR(object):
    """test_recorder 版（评测用）单进程串行替身。"""
    def __init__(self, size, env_id, env_seeds, policy_fn, n_workers, deterministic=False):
        assert size % n_workers == 0
        self.n_workers = n_workers
        self.size = size
        self.env_id = env_id
        self.deterministic = deterministic
        self.env_seeds = [int(s) for s in env_seeds]
        self.worker_batch_sizes = [size // n_workers] * n_workers
        self.workers = []
        for i in range(n_workers):
            self.workers.append(tr.EnvRunner(
                worker_id=i, size=self.worker_batch_sizes[i], env_id=env_id,
                seed=self.env_seeds[i], policy_fn=policy_fn,
                task_queue=None, res_queue=None, deterministic=deterministic))
        self.clear()

    def clear(self):
        self.cur_size = self.size
        self.worker_sizes = [0] * self.n_workers
        self.memory = []
        self.worker_memories = [[] for _ in range(self.n_workers)]
        self.reward_sum = 0
        self.worker_reward_sums = [0] * self.n_workers
        self.n_new = 0
        self.worker_n_news = [0] * self.n_workers
        self.initial_rewards = []
        self.worker_initial_rewards = [[] for _ in range(self.n_workers)]
        self.terminal_rewards = []
        self.worker_terminal_rewards = [[] for _ in range(self.n_workers)]

    def record_batch(self, gamma, lam, para=None):
        t0 = time.time()
        self.clear()
        for i, w in enumerate(self.workers):
            w.record_batch(gamma=gamma, lam=lam)
            self.worker_memories[i] += w.memory.copy()
            self.worker_sizes[i] += len(w.memory)
            self.worker_reward_sums[i] += w.reward_sum
            self.worker_n_news[i] += w.n_new
            self.worker_initial_rewards[i] += w.initial_rewards
            self.worker_terminal_rewards[i] += w.terminal_rewards
        self.memory = list(itertools.chain.from_iterable(
            [self.worker_memories[i] for i in range(self.n_workers)]))
        self.initial_rewards = list(itertools.chain.from_iterable(self.worker_initial_rewards))
        self.terminal_rewards = list(itertools.chain.from_iterable(self.worker_terminal_rewards))
        self.reward_sum = sum(self.worker_reward_sums)
        self.n_new = sum(self.worker_n_news)
        assert self.is_full(), "serial batch recorder not full: %d vs %d" % (len(self.memory), self.size)
        return time.time() - t0

    def set_worker_weights(self, pi, theta=None, latent=None):
        sd = pi.state_dict() if pi is not None else None
        for w in self.workers:
            if sd is not None:
                w.update_weights(sd, theta, latent)
        return 0.0

    def switch_task(self, dim, kernel):
        for w in self.workers:
            w.update_weights_dim_kernel(dim, kernel)

    def cleanup(self):
        for w in self.workers:
            try:
                w.env.close()
            except Exception:
                pass

    def is_empty(self):
        return len(self.memory) == 0

    def is_full(self):
        return len(self.memory) == self.cur_size

    def __len__(self):
        return len(self.memory)


tr.BatchRecorder = SerialBR
ev.BatchRecorder = SerialBR

from fsaf.policies.policies import NeuralAF


def run_fsaf_eval(idx, logpath, load_iter, n_episodes, T, deterministic=True):
    """用 evaluate 路径评一个 FSAF checkpoint。"""
    env_spec = build_env_spec(idx, T=T, reward_transformation="none")
    if env_spec["env_id"] in registry.env_specs:
        del registry.env_specs[env_spec["env_id"]]
    register(id=env_spec["env_id"], entry_point="fsaf.environment.function_gym:FSAF",
             max_episode_steps=env_spec["T"], reward_threshold=None, kwargs=env_spec)
    dummy = gym.make(env_spec["env_id"])
    pi, train_params, _ = ev.load_fsaf_policy(
        logpath=logpath, load_iter=load_iter, env=dummy, device="cpu",
        deterministic=deterministic)
    theta = None
    th_path = os.path.join(logpath, "theta_" + str(load_iter))
    if os.path.exists(th_path):
        with open(th_path, "rb") as f:
            theta = torch.load(f, map_location="cpu").detach().cpu()
    opts = train_params["policy_options"]
    policy_fn = lambda osp, asp, det: NeuralAF(observation_space=osp, action_space=asp,
                                               deterministic=det, options=opts)
    dummy.close()

    t0 = time.time()
    env_seeds = [int(100 + i) for i in range(n_episodes)]
    br = SerialBR(size=T * n_episodes, env_id=env_spec["env_id"], env_seeds=env_seeds,
                  policy_fn=policy_fn, n_workers=n_episodes, deterministic=deterministic)
    br.set_worker_weights(pi=pi, theta=theta, latent=None)
    br.record_batch(gamma=1.0, lam=1.0)
    trs = Transition(*zip(*br.memory.copy()))
    rewards = list(trs.reward)
    br.cleanup()
    wall = time.time() - t0
    rew = np.array(rewards, dtype=float)
    grid = rew.reshape(n_episodes, T)
    final = grid[:, -1]
    return {
        "load_iter": load_iter, "wall_s": round(wall, 2), "n_episodes": n_episodes, "T": T,
        "final_regret_median": float(np.median(final)),
        "final_regret_q25": float(np.percentile(final, 25)),
        "final_regret_q75": float(np.percentile(final, 75)),
        "final_regrets": [float(v) for v in final],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--best-iter", type=int, required=True)
    ap.add_argument("--fidx", default="2")
    ap.add_argument("--shot-step", type=int, default=5)
    ap.add_argument("--n-episodes", type=int, default=20)
    ap.add_argument("--T", type=int, default=50)
    ap.add_argument("--out", required=True)
    ap.add_argument("--suffix", default="", help="shot_path 后缀（冒烟用，避免污染正式结果）")
    a = ap.parse_args()
    if not os.path.isabs(a.out):
        a.out = os.path.normpath(os.path.join(HERE, a.out))
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)

    logpath = os.path.join(SRC, "fsaf", "log", "FSAF-GP-v0", a.model)
    if not os.path.isdir(logpath):
        raise SystemExit("no such logpath: " + logpath)
    fidx = [int(s) for s in a.fidx.split(",") if s.strip()]
    results = []
    t_all = time.time()
    for idx in fidx:
        dim = DIMS[idx]
        kernel = "RBF"
        shot = 5
        shot_path = os.path.join(logpath, "shot{}D_{}_{}{}".format(dim, F_TYPES[idx], kernel, a.suffix))
        env_spec = build_env_spec(idx, T=a.T)
        # 上游: metaAdapt(best_iter, iter=shot_step, dim, kernel, shot=5, logpath, shot_path, env_spec)
        t0 = time.time()
        if not os.path.isdir(shot_path) or not os.path.exists(os.path.join(shot_path, "weights_0")):
            _ma.metaAdapt(best_iter=a.best_iter, iter=a.shot_step, dim=dim, kernel=kernel,
                          shot=shot, logpath=logpath, shot_path=shot_path, env_spec=env_spec)
        adapt_wall = time.time() - t0
        print("[{}|{}D] metaAdapt done wall={:.1f}s -> {}".format(
            F_TYPES[idx], dim, adapt_wall, shot_path), flush=True)
        # 上游 :96-99 把 best_iter 的四个文件复制进 shot_path
        os.makedirs(shot_path, exist_ok=True)
        for pat in ("weights_{}", "stats_{}", "params_{}", "theta_{}"):
            src = os.path.join(logpath, pat.format(a.best_iter))
            dst = os.path.join(shot_path, pat.format(a.best_iter))
            if os.path.exists(src):
                shutil.copy(src, dst)

        # 上游 test_iters=[0,1,2,3,4,5]；li==0 用 best_iter，li>0 用 li-1
        entry = {"f_type": F_TYPES[idx], "dim": dim, "kernel": kernel,
                 "best_iter": a.best_iter, "adapt_wall_s": round(adapt_wall, 1),
                 "shot_path": shot_path, "runs": []}
        for li in [0] + list(range(1, a.shot_step + 1)):
            load_iter = a.best_iter if li == 0 else (li - 1)
            try:
                r = run_fsaf_eval(idx, shot_path, load_iter, a.n_episodes, a.T, True)
                r["li"] = li
                entry["runs"].append(r)
                print("[{}|{}D|FSAF|li={}] load_iter={} wall={:.1f}s median={:.6g} q25={:.6g} q75={:.6g}".format(
                    F_TYPES[idx], dim, li, load_iter, r["wall_s"], r["final_regret_median"],
                    r["final_regret_q25"], r["final_regret_q75"]), flush=True)
            except Exception as e:
                import traceback
                traceback.print_exc()
                entry["runs"].append({"li": li, "load_iter": load_iter, "error": "%s: %s" % (type(e).__name__, e)})
        results.append(entry)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"model": a.model, "best_iter": a.best_iter, "shot_step": a.shot_step,
                       "n_episodes": a.n_episodes, "T": a.T,
                       "elapsed_s": round(time.time() - t_all, 1), "results": results},
                      f, ensure_ascii=False, indent=1)
    print("DONE {:.1f}s -> {}".format(time.time() - t_all, a.out), flush=True)


if __name__ == "__main__":
    main()
