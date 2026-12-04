# -*- coding: utf-8 -*-
"""FSAF 合成 GP 基准评测 —— 裁剪版（对应论文 Table 2 / Figure 7）

与上游 evaluate_fsaf_gps.py 的差异（写入复现报告的「补丁/偏差」一节）：
  G1 只评测 li=0 一档（跳过 5-shot 适配循环 li=1,5）。上游 test_iters=[0,5]。
  G2 跳过 metaAdapt()：零适配，直接用训练权重。上游先做 5 轮少样本适配。
  G3 跳过 MetaBO_transfer()：不评 iclr2020_MetaBO / TAF-ME 基线。
  G4 n_workers=1 串行（沙箱禁命名管道）。上游 n_workers=10。
  G5 n_episodes 由 CLI 指定，默认 20（上游 100）。
  G6 T 由 CLI 指定；论文 3D 报 25/50 步、5D 报 50/100 步，故取 T=50 可同时覆盖
     3D 的两档与 5D 的第一档；T=100 覆盖 5D 两档。
  G7 best_iter 由 CLI 指定（上游硬编码 710）。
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

sys.path.insert(0, HERE)
from run_eval_blackbox_trim import SerialBR  # 复用单进程串行 BatchRecorder

tr.BatchRecorder = SerialBR
ev.BatchRecorder = SerialBR

from fsaf.policies.policies import EI, PI, UCB, MES, NeuralAF

# 与 evaluate_fsaf_gps.py:52-60 完全一致的八个组合
DIMS = [3, 5, 3, 5, 3, 5, 3, 5]
KERNELS = ["Matern32", "Matern32", "RBF", "RBF", "SM", "SM", "SM", "SM"]
PERIODS = [[None]] * 4 + [[0.3, 0.6, 0.9]] * 2 + [[0.2, 0.4, 0.8]] * 2
LS_LOW, LS_HIGH = 0.5, 0.55
N_INIT = 10


def env_id_of(idx):
    d, k = DIMS[idx], KERNELS[idx]
    return "FSAF-{}D{}_{}-{}-v0".format(
        d, k, str(LS_HIGH).replace(".", ""), str(LS_LOW).replace(".", ""))


def build_env_spec(idx, features, pass_X_to_pi, T):
    return {
        "env_id": env_id_of(idx),
        "D": DIMS[idx],
        "f_type": "GP",
        "f_opts": {
            "periods": PERIODS[idx],
            "kernel": KERNELS[idx],
            "lengthscale_low": LS_LOW,
            "lengthscale_high": LS_HIGH,
            "noise_var_low": 0.1,
            "noise_var_high": 0.1,
            "signal_var_low": 1.0,
            "signal_var_high": 1.0,
            "min_regret": 0,
            "mix_kernel": False,
        },
        "features": features,
        "T": T,
        "T_training": None,
        "n_init_samples": N_INIT,
        "pass_X_to_pi": pass_X_to_pi,
        "kernel": KERNELS[idx],
        "kernel_lengthscale": None,
        "kernel_variance": None,
        "noise_variance": None,
        "use_prior_mean_function": False,
        "local_af_opt": True,
        "N_MS": 10000,
        "N_S": 2000,
        "N_LS": 1000,
        "k": 10,
        "reward_transformation": "none",
    }


def run_one(idx, af, logpath, load_iter, n_episodes, T, deterministic, verbose=True):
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

    env_spec = build_env_spec(idx, features, pass_X_to_pi, T)
    eid = env_spec["env_id"]
    if eid in registry.env_specs:
        del registry.env_specs[eid]
    register(id=eid, entry_point="fsaf.environment.function_gym:FSAF",
             max_episode_steps=env_spec["T"], reward_threshold=None, kwargs=env_spec)

    dummy = gym.make(eid)
    feat_order = dummy.unwrapped.feature_order_eval_envs
    pi = None
    theta = None
    if af == "FSAF":
        pi, train_params, _ = ev.load_fsaf_policy(
            logpath=logpath, load_iter=load_iter, env=dummy, device="cpu",
            deterministic=deterministic)
        th_path = os.path.join(logpath, "theta_" + str(load_iter))
        if os.path.exists(th_path):
            with open(th_path, "rb") as f:
                theta = torch.load(f, map_location="cpu").detach().cpu()
        opts = train_params["policy_options"]
        policy_fn = lambda osp, asp, det: NeuralAF(observation_space=osp, action_space=asp,
                                                   deterministic=det, options=opts)
    elif af == "MES":
        policy_fn = lambda *_: MES(dim=policy_specs["dim"])
    elif af == "EI":
        policy_fn = lambda *_: EI(feature_order=feat_order)
    elif af == "PI":
        policy_fn = lambda *_: PI(feature_order=feat_order, xi=policy_specs["xi"])
    else:
        policy_fn = lambda *_: UCB(feature_order=feat_order, kappa=policy_specs["kappa"],
                                   D=dummy.unwrapped.D, delta=policy_specs["delta"])
    dummy.close()

    t0 = time.time()
    env_seeds = [int(100 + i) for i in range(n_episodes)]
    br = SerialBR(size=T * n_episodes, env_id=eid, env_seeds=env_seeds,
                  policy_fn=policy_fn, n_workers=n_episodes, deterministic=deterministic)
    if af == "FSAF":
        br.set_worker_weights(pi=pi, theta=theta, latent=None)
    br.record_batch(gamma=1.0, lam=1.0)
    trs = Transition(*zip(*br.memory.copy()))
    rewards = list(trs.reward)
    br.cleanup()
    wall = time.time() - t0

    rew = np.array(rewards, dtype=float)
    assert len(rew) == T * n_episodes, (len(rew), T, n_episodes)
    grid = rew.reshape(n_episodes, T)          # 每行一个 episode 的 simple regret 轨迹
    out = {
        "idx": idx, "dim": DIMS[idx], "kernel": KERNELS[idx],
        "periods": PERIODS[idx], "af": af,
        "load_iter": load_iter, "T": T, "n_episodes": n_episodes,
        "deterministic": deterministic, "wall_s": round(wall, 2),
        "q50_by_step": {}, "q25_by_step": {}, "q75_by_step": {},
    }
    # 论文 3D 报 step 25 / 50，5D 报 step 50 / 100 —— 全部记下来，按需取
    for step in [25, 50, 75, 100]:
        if step <= T:
            col = grid[:, step - 1]
            out["q50_by_step"][str(step)] = float(np.median(col))
            out["q25_by_step"][str(step)] = float(np.percentile(col, 25))
            out["q75_by_step"][str(step)] = float(np.percentile(col, 75))
    out["final_regrets"] = [float(v) for v in grid[:, -1]]
    if verbose:
        print("[{}D {}|{}] iter={} eps={} T={} wall={:.1f}s  q50@25={:.6g} q50@50={:.6g}".format(
            DIMS[idx], KERNELS[idx], af, load_iter, n_episodes, T, wall,
            out["q50_by_step"].get("25", float("nan")),
            out["q50_by_step"].get("50", float("nan"))), flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--best-iter", type=int, required=True)
    ap.add_argument("--n-episodes", type=int, default=20)
    ap.add_argument("--T", type=int, default=50)
    ap.add_argument("--afs", default="FSAF,EI,PI,GP-UCB,MES")
    ap.add_argument("--gidx", default="2", help="0=Matern32-3D 2=RBF-3D 4=SM(0.3,0.6,0.9)-3D 6=SM(0.2,0.4,0.8)-3D")
    ap.add_argument("--out", required=True)
    ap.add_argument("--deterministic", type=int, default=1)
    a = ap.parse_args()
    if not os.path.isabs(a.out):      # 顶层已 chdir 到 SRC，相对路径要按脚本目录解析
        a.out = os.path.normpath(os.path.join(HERE, a.out))
    os.makedirs(os.path.dirname(a.out) or '.', exist_ok=True)

    logpath = os.path.join(SRC, "fsaf", "log", "FSAF-GP-v0", a.model)
    if not os.path.isdir(logpath):
        raise SystemExit("no such logpath: " + logpath)
    afs = [s.strip() for s in a.afs.split(",") if s.strip()]
    gidx = [int(s) for s in a.gidx.split(",")]
    det = bool(a.deterministic)

    results = []
    t_all = time.time()
    for i in gidx:
        for af in afs:
            try:
                results.append(run_one(i, af, logpath, a.best_iter, a.n_episodes, a.T, det))
            except Exception as e:
                import traceback
                traceback.print_exc()
                results.append({"idx": i, "af": af, "error": "%s: %s" % (type(e).__name__, e)})
            with open(a.out, "w", encoding="utf-8") as f:
                json.dump({"model": a.model, "best_iter": a.best_iter,
                           "n_episodes": a.n_episodes, "T": a.T,
                           "deterministic": det, "elapsed_s": round(time.time() - t_all, 1),
                           "results": results}, f, ensure_ascii=False, indent=1)
    print("DONE total {:.1f}s -> {}".format(time.time() - t_all, a.out), flush=True)


if __name__ == "__main__":
    main()
