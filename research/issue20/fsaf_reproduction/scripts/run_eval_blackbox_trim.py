# -*- coding: utf-8 -*-
"""FSAF 黑盒基准评测 —— 裁剪版

与上游 evaluate_fsaf_blackbox.py 的差异（必须写入复现报告的「补丁/偏差」一节）：
  D1 只评测 li=0 一档（不做 5-shot 适配循环 li=1..5）。上游 test_iters=[0,1,2,3,4,5]。
  D2 跳过 metaAdapt()：上游用 metaAdapt(best_iter=710, iter=5, ...) 在原训练权重上再做 5 轮少样本适配，
     并把 weights_710 复制进 shot_path。本版直接把训练得到的 weights/stats/params/theta 复制进 shot_path，
     即「零适配」评测。这是与上游最大的方法差异，报告中必须显式说明。
  D3 跳过 MetaBO_transfer()：上游为 iclr2020_MetaBO 基线做 100 轮 PPO 迁移；本版不评 iclr2020_MetaBO 基线。
  D4 n_workers=1 串行（本机沙箱禁止命名管道，multiprocessing 全废）。上游 n_workers=10。
  D5 n_episodes 由 CLI 指定，默认 20（上游 200）。
  D6 best_iter 由 CLI 指定（上游硬编码 710）。
  D7 结果另存 JSON（复现报告用），同时保留上游 pickle 格式。
"""
import os, sys, time, json, argparse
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


class SerialBR(object):
    """test_recorder.BatchRecorder 的单进程串行替身（不建 mp.Queue）。"""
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

from fsaf.policies.policies import EI, PI, UCB, MES, NeuralAF, iclr2020_NeuralAF

F_TYPES = ["STYBLINSKI_TANG", "egg", "ackley", "DIXON_PRICE", "POWELL"]
LENGTH_SCALES = [
    [0.175, 0.175],
    [0.034, 0.085],
    [0.07, 0.018],
    [0.922, 0.820, 0.778, 0.647, 0.394, 0.355, 0.279],
    [5.582, 0.786, 4.595, 2.815, 1.068, 0.851, 3.076, 2.796, 0.860, 5.623],
]
DIMS = [2, 2, 2, 7, 10]
N_INITS = [5, 5, 0, 0, 10]


def build_env_spec(idx, af, features, pass_X_to_pi, T):
    return {
        "env_id": "FSAF-{}D{}-v0".format(DIMS[idx], F_TYPES[idx]),
        "D": DIMS[idx],
        "f_type": F_TYPES[idx],
        "f_opts": {
            "bound_translation": 0.3,
            "bound_scaling": 0.3,
            "kernel": "RBF",
            "min_regret": 0,
            "mix_kernel": False,
        },
        "features": features,
        "T": T,
        "T_training": None,
        "n_init_samples": N_INITS[idx],
        "pass_X_to_pi": pass_X_to_pi,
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
        "reward_transformation": "none",
    }


def run_one(idx, af, logpath, load_iter, n_episodes, T, deterministic, verbose=True):
    """按 evaluate_fsaf_blackbox.py 的 eval_spec 跑一个 (f_type, AF) 组合。"""
    if af == "FSAF":
        features = ["posterior_mean", "posterior_std", "incumbent", "timestep_perc"]
        pass_X_to_pi = False
        policy_specs = {}
    elif af == "MES":
        features = ["posterior_mean", "posterior_std"]
        pass_X_to_pi = True
        policy_specs = {"dim": DIMS[idx]}
    else:
        features = ["posterior_mean", "posterior_std", "incumbent", "timestep_perc"]
        pass_X_to_pi = False
        if af == "EI":
            policy_specs = {}
        elif af == "PI":
            policy_specs = {"xi": 0.5}
        elif af == "GP-UCB":
            policy_specs = {"kappa": "gp_ucb", "delta": 0.0001}
        else:
            raise ValueError("unknown af " + af)

    env_spec = build_env_spec(idx, af, features, pass_X_to_pi, T)
    if env_spec["env_id"] in registry.env_specs:
        del registry.env_specs[env_spec["env_id"]]
    register(id=env_spec["env_id"], entry_point="fsaf.environment.function_gym:FSAF",
             max_episode_steps=env_spec["T"], reward_threshold=None, kwargs=env_spec)

    dummy = gym.make(env_spec["env_id"])
    feat_order = dummy.unwrapped.feature_order_eval_envs
    if af == "FSAF":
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
    elif af == "MES":
        policy_fn = lambda *_: MES(dim=policy_specs["dim"])
        pi = None; theta = None
    else:
        pi = None; theta = None
        if af == "EI":
            policy_fn = lambda *_: EI(feature_order=feat_order)
        elif af == "PI":
            policy_fn = lambda *_: PI(feature_order=feat_order, xi=policy_specs["xi"])
        else:
            policy_fn = lambda *_: UCB(feature_order=feat_order, kappa=policy_specs["kappa"],
                                       D=dummy.unwrapped.D, delta=policy_specs["delta"])
    dummy.close()

    t0 = time.time()
    env_seeds = [int(100 + i) for i in range(n_episodes)]
    br = SerialBR(size=T * n_episodes, env_id=env_spec["env_id"], env_seeds=env_seeds,
                  policy_fn=policy_fn, n_workers=n_episodes, deterministic=deterministic)
    if af == "FSAF":
        br.set_worker_weights(pi=pi, theta=theta, latent=None)
    br.record_batch(gamma=1.0, lam=1.0)
    trs = Transition(*zip(*br.memory.copy()))
    rewards = list(trs.reward)
    br.cleanup()
    wall = time.time() - t0

    # 每个 episode 的最终 simple regret：T*n_episodes 的平铺序列，每 T 个一集
    rew = np.array(rewards, dtype=float)
    assert len(rew) == T * n_episodes, (len(rew), T, n_episodes)
    grid = rew.reshape(n_episodes, T)          # 每行一个 episode 的 simple regret 轨迹
    final = grid[:, -1]
    out = {
        "f_type": F_TYPES[idx], "dim": DIMS[idx], "af": af,
        "load_iter": load_iter, "T": T, "n_episodes": n_episodes,
        "deterministic": deterministic,
        "wall_s": round(wall, 2),
        "final_regret_median": float(np.median(final)),
        "final_regret_q25": float(np.percentile(final, 25)),
        "final_regret_q75": float(np.percentile(final, 75)),
        "final_regret_mean": float(np.mean(final)),
        "final_regret_min": float(np.min(final)),
        "final_regret_max": float(np.max(final)),
        "final_regrets": [float(v) for v in final],
        # 逐种子轨迹（n_episodes × T），供导出 CSV 与绘制收敛曲线
        "trajectories": [[float(v) for v in row] for row in grid],
        "q50_by_step": [float(np.median(grid[:, j])) for j in range(T)],
        "q25_by_step": [float(np.percentile(grid[:, j], 25)) for j in range(T)],
        "q75_by_step": [float(np.percentile(grid[:, j], 75)) for j in range(T)],
    }
    if verbose:
        print("[{}|{}D|{}] iter={} eps={} wall={:.1f}s median={:.6g} q25={:.6g} q75={:.6g}".format(
            out["f_type"], out["dim"], af, load_iter, n_episodes, wall,
            out["final_regret_median"], out["final_regret_q25"], out["final_regret_q75"]), flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, help="训练日志目录名")
    ap.add_argument("--best-iter", type=int, required=True)
    ap.add_argument("--n-episodes", type=int, default=20)
    ap.add_argument("--T", type=int, default=80)
    ap.add_argument("--afs", default="FSAF,EI,PI,GP-UCB,MES")
    ap.add_argument("--fidx", default="0,1,2")
    ap.add_argument("--out", required=True)
    ap.add_argument("--deterministic", type=int, default=1)
    a = ap.parse_args()
    if not os.path.isabs(a.out):
        a.out = os.path.normpath(os.path.join(HERE, a.out))
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)

    logpath = os.path.join(SRC, "fsaf", "log", "FSAF-GP-v0", a.model)
    if not os.path.isdir(logpath):
        raise SystemExit("no such logpath: " + logpath)
    afs = [s.strip() for s in a.afs.split(",") if s.strip()]
    fidx = [int(s) for s in a.fidx.split(",")]
    det = bool(a.deterministic)

    results = []
    t_all = time.time()
    for idx in fidx:
        for af in afs:
            try:
                results.append(run_one(idx, af, logpath, a.best_iter, a.n_episodes,
                                       a.T, det))
            except Exception as e:
                import traceback
                traceback.print_exc()
                results.append({"f_type": F_TYPES[idx], "dim": DIMS[idx], "af": af,
                                "error": "%s: %s" % (type(e).__name__, e)})
            with open(a.out, "w", encoding="utf-8") as f:
                json.dump({"model": a.model, "best_iter": a.best_iter,
                           "n_episodes": a.n_episodes, "T": a.T,
                           "deterministic": det, "elapsed_s": round(time.time() - t_all, 1),
                           "results": results}, f, ensure_ascii=False, indent=1)
    print("DONE total {:.1f}s -> {}".format(time.time() - t_all, a.out), flush=True)


if __name__ == "__main__":
    main()
