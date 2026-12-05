# -*- coding: utf-8 -*-
"""A3 的 FSAF 5-shot 适配层（metaAdapt），严格复刻上游 evaluate_fsaf_gps.py / evaluate_fsaf_blackbox.py

上游流程（每格一次）：
  1) 建「适配用」env_spec（GP: T=50, local_af_opt=False, cardinality_domain=2000, reward=neg_log10；
     黑盒: T=50, local_af_opt=True, N_MS=10000, bound_*=0.1, reward=neg_log10）
  2) metaAdapt(best_iter, iter=5, dim, kernel, shot=5, logpath, shot_path, env_spec)
  3) copy weights/stats/params/theta_{best_iter} -> shot_path
评测时：li=0 用 weights_{best_iter}（未适配）；li=k 用 theta_{k-1}（第 k 步适配后的 theta）。
论文 Table 2 / Figure 2 的 FSAF 行对应 li=5。

本文件只做 1)-3)，评测仍由 a3_eval_all.py 完成（--adapt 1 自动指向 shot 目录）。
"""
import os, sys, time, json, argparse, shutil
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

os.environ.setdefault('MPLBACKEND', 'Agg')
os.environ.setdefault('MPLCONFIGDIR', 'D:/RCAIDE/research/fsaf_reproduction/_mplcfg')

# 复用 A2 已跑通的补丁层：collections/numpy/torch 垫片 + SerialBR + tr/ev.BatchRecorder + _ma.plot noop
import run_metaadapt_trim as R

SRC = R.SRC
_ma = R._ma

import torch
import gym
from gym.envs.registration import register, registry

GP_DIMS = [3, 5, 3, 5, 3, 5, 3, 5]
GP_KERNELS = ["Matern32", "Matern32", "RBF", "RBF", "SM", "SM", "SM", "SM"]
GP_PERIODS = [[None]] * 4 + [[0.3, 0.6, 0.9]] * 2 + [[0.2, 0.4, 0.8]] * 2
LS_LOW, LS_HIGH = 0.5, 0.55
GP_N_INIT = 10

BB_F_TYPES = ["STYBLINSKI_TANG", "egg", "ackley", "DIXON_PRICE", "POWELL"]
BB_DIMS = [2, 2, 2, 7, 10]
BB_N_INITS = [5, 5, 0, 0, 10]
BB_LENGTH_SCALES = R.LENGTH_SCALES

SHOT_STEP = 5
SHOT = 5


def adapt_shot_dir(kind, idx, logpath, suffix=""):
    """与 a3_eval_all.py 共用的 shot 目录命名（两边必须一致）。"""
    if kind == "gp":
        tag = "shota3_gp%d_%s%d" % (idx, GP_KERNELS[idx], GP_DIMS[idx])
    else:
        tag = "shota3_bb%d_%s%d" % (idx, BB_F_TYPES[idx], BB_DIMS[idx])
    return os.path.join(logpath, tag + suffix)


def gp_adapt_env_spec(idx, T=50):
    """evaluate_fsaf_gps.py:62-86 的适配 env_spec（注意 local_af_opt=False / cardinality_domain=2000）。"""
    ker, dim, per = GP_KERNELS[idx], GP_DIMS[idx], GP_PERIODS[idx]
    return {
        "env_id": "FSAF-{}D{}_{}-{}-v0".format(dim, ker, str(LS_HIGH).replace(".", ""), str(LS_LOW).replace(".", "")),
        "D": dim,
        "f_type": "GP",
        "f_opts": {
            "kernel": ker,
            "periods": per,
            "lengthscale_low": LS_LOW,
            "lengthscale_high": LS_HIGH,
            "noise_var_low": 0.1,
            "noise_var_high": 0.1,
            "signal_var_low": 1.0,
            "signal_var_high": 1.0,
            "min_regret": 1e-20,
            "mix_kernel": False,
            "metaTrainShot": SHOT,
        },
        "features": ["posterior_mean", "posterior_std", "incumbent", "timestep_perc"],
        "T": T,
        "n_init_samples": GP_N_INIT,
        "pass_X_to_pi": False,
        "kernel": ker,
        "kernel_lengthscale": None,
        "kernel_variance": None,
        "noise_variance": None,
        "use_prior_mean_function": False,
        "local_af_opt": False,
        "cardinality_domain": 2000,
        "reward_transformation": "neg_log10",
    }


def bb_adapt_env_spec(idx, T=50):
    """evaluate_fsaf_blackbox.py:57-83 的适配 env_spec（bound_*=0.1）。"""
    return {
        "env_id": "FSAF-{}D{}-v0".format(BB_DIMS[idx], BB_F_TYPES[idx]),
        "D": BB_DIMS[idx],
        "f_type": BB_F_TYPES[idx],
        "f_opts": {
            "bound_translation": 0.1,
            "bound_scaling": 0.1,
            "kernel": "RBF",
            "min_regret": 1e-20,
            "mix_kernel": False,
            "metaTrainShot": SHOT,
        },
        "features": ["posterior_mean", "posterior_std", "incumbent", "timestep_perc"],
        "T": T,
        "n_init_samples": BB_N_INITS[idx],
        "pass_X_to_pi": False,
        "kernel": "RBF",
        "kernel_lengthscale": BB_LENGTH_SCALES[idx],
        "kernel_variance": 1,
        "noise_variance": 8.9e-16,
        "use_prior_mean_function": False,
        "local_af_opt": True,
        "N_MS": 10000,
        "N_S": 2000,
        "N_LS": 1000,
        "k": 10,
        "reward_transformation": "neg_log10",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", required=True, choices=["gp", "bb"])
    ap.add_argument("--idx", type=int, required=True)
    ap.add_argument("--model", default="2026-12-05-15-09-43")
    ap.add_argument("--best-iter", type=int, default=710)
    ap.add_argument("--shot-step", type=int, default=SHOT_STEP)
    ap.add_argument("--out", required=True)
    ap.add_argument("--force", type=int, default=0)
    ap.add_argument("--suffix", default="", help="只用于冒烟，正式跑必须为空")
    a = ap.parse_args()

    if not os.path.isabs(a.out):
        a.out = os.path.normpath(os.path.join(HERE, a.out))
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)

    logpath = os.path.join(SRC, "fsaf", "log", "FSAF-GP-v0", a.model)
    shot_path = adapt_shot_dir(a.kind, a.idx, logpath, a.suffix)
    dim = GP_DIMS[a.idx] if a.kind == "gp" else BB_DIMS[a.idx]

    # 必需源文件
    need = ["weights_%d" % a.best_iter, "theta_%d" % a.best_iter,
            "stats_%d" % a.best_iter, "params_%d" % a.best_iter]
    miss = [k for k in need if not os.path.exists(os.path.join(logpath, k))]
    if miss:
        out = {"ok": False, "kind": a.kind, "idx": a.idx, "best_iter": a.best_iter,
               "error": "missing source " + ",".join(miss), "shot_path": shot_path}
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("[A3ADAPT|%s|idx=%d] FAIL missing %s" % (a.kind, a.idx, ",".join(miss)), flush=True)
        return 2

    done = all(os.path.exists(os.path.join(shot_path, k)) for k in
               ["theta_%d" % i for i in range(a.shot_step)] + ["weights_%d" % a.best_iter])
    if done and not a.force:
        out = {"ok": True, "skipped": True, "kind": a.kind, "idx": a.idx,
               "best_iter": a.best_iter, "shot_path": shot_path, "shot_step": a.shot_step,
               "wall_s": 0.0}
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("[A3ADAPT|%s|idx=%d] skip (already done)" % (a.kind, a.idx), flush=True)
        return 0

    env_spec = gp_adapt_env_spec(a.idx) if a.kind == "gp" else bb_adapt_env_spec(a.idx)

    t0 = time.time()
    err = None
    try:
        _ma.metaAdapt(best_iter=a.best_iter, iter=a.shot_step, dim=dim, kernel=env_spec["kernel"],
                      shot=SHOT, logpath=logpath, shot_path=shot_path, env_spec=env_spec)
    except Exception as e:
        import traceback
        traceback.print_exc()
        err = "%s: %s" % (type(e).__name__, e)
    wall = round(time.time() - t0, 1)

    copied = []
    if err is None:
        os.makedirs(shot_path, exist_ok=True)
        for k in need:
            shutil.copy(os.path.join(logpath, k), os.path.join(shot_path, k))
            copied.append(k)
        files = sorted(os.listdir(shot_path))
    else:
        files = sorted(os.listdir(shot_path)) if os.path.isdir(shot_path) else []

    out = {"ok": err is None, "kind": a.kind, "idx": a.idx, "dim": dim,
           "kernel": env_spec["kernel"], "best_iter": a.best_iter, "shot_step": a.shot_step,
           "shot_path": shot_path, "wall_s": wall, "copied": copied,
           "n_files": len(files), "files": files, "error": err}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("[A3ADAPT|%s|idx=%d|dim=%d] best_iter=%d wall=%.1fs ok=%s files=%d" % (
        a.kind, a.idx, dim, a.best_iter, wall, err is None, len(files)), flush=True)
    return 0 if err is None else 1


if __name__ == "__main__":
    sys.exit(main())
