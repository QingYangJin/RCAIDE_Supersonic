# -*- coding: utf-8 -*-
"""A3 全臂评测（GP Table 2 / 黑盒 Figure 2）

上游协议（evaluate_fsaf_gps.py / evaluate_fsaf_blackbox.py）：
  GP  : T=100, n_episodes=100, n_workers=10, env_seed_offset=100, test_iters=[0,5]
        经典 AF(EI/PI/GP-UCB/MES/TAF-ME) 只在 li=0 评一次；FSAF 与 iclr2020_MetaBO 在 li in {0,5} 各评一次
  黑盒: T=80, n_episodes=200, n_workers=10, test_iters=[0,1,2,3,4,5]（所有臂都跑）

新增两臂：iclr2020_MetaBO（作者发布的 weights_1200 预训练权重，不做 PPO 域迁移）、TAF-ME。
额外记录审计指标：把参考最优 y_max（离散候选集上的最大值）换成「更大网格 + 局部扰动」上的最优值，
消除 simple regret 为负的定义副作用；原指标同时保留。

单进程单格单臂运行，便于外层并发调度：
  python a3_eval_all.py --kind gp --idx 0 --af FSAF --li 0 --best-iter 710 --out out/a3_gp_0_FSAF_li0.json
"""
import os, sys, time, json, argparse, shutil
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

os.environ.setdefault('MPLBACKEND', 'Agg')
os.environ.setdefault('MPLCONFIGDIR', 'D:/RCAIDE/research/fsaf_reproduction/_mplcfg')

# import 即获得：collections/numpy/torch 垫片 + SerialBR + tr/ev.BatchRecorder 替换 + os.chdir(SRC)
import run_eval_blackbox_trim as BB
SRC = BB.SRC

import torch
import gym
from gym.envs.registration import register, registry
from namedlist import namedlist
import itertools
import fsaf.RL.test_recorder as tr
import fsaf.eval.evaluate as ev
import fsaf.environment.function_gym as FG
import run_eval_gps_trim as RG
from fsaf.policies.policies import EI, PI, UCB, MES, NeuralAF, iclr2020_NeuralAF, TAF
from fsaf.policies.taf.generate_taf_data import generate_taf_data_gps, generate_taf_data_blackbox

Transition = tr.Transition
SerialBR = BB.SerialBR

# --------------------------------------------------------------------------------------
# 审计指标：patch FSAF.reset，在每个 episode 开始时记录 y_max 与「更大网格 + 局部扰动」上的最优值
# --------------------------------------------------------------------------------------
_ORIG_RESET = FG.FSAF.reset

def _audit_reference(env):
    """返回 env 当前函数在更大参考集上的最大值（>= env.y_max）。"""
    y_max = float(env.y_max)
    grid = getattr(env, 'multistart_grid', None)
    if grid is None or len(grid) == 0:
        grid = getattr(env, 'xi_t', None)
    if grid is None or len(grid) == 0:
        return y_max
    vals = np.asarray(env.f(np.asarray(grid, dtype=float)), dtype=float).ravel()
    best_i = int(np.argmax(vals))
    audit = float(vals[best_i])
    try:
        best = np.array(grid[best_i], dtype=float).ravel()
        D = int(getattr(env, 'D', best.size))
        diam = float(getattr(env, 'af_max_search_diam', 0.01) or 0.01)
        rs = np.random.RandomState(12345)
        for sc in (diam, diam * 0.3, diam * 0.1):
            pts = np.clip(best[None, :] + rs.randn(2000, D) * sc, 0.0, 1.0)
            vv = np.asarray(env.f(pts), dtype=float).ravel()
            j = int(np.argmax(vv))
            if vv[j] > audit:
                audit = float(vv[j]); best = pts[j]
    except Exception:
        pass
    return audit


def _patched_reset(self, *a, **k):
    out = _ORIG_RESET(self, *a, **k)
    try:
        if not hasattr(self, '_a3_ep_log'):
            self._a3_ep_log = []
        self._a3_ep_log.append({'y_max': float(self.y_max), 'audit_max': _audit_reference(self)})
    except Exception as e:
        if not hasattr(self, '_a3_ep_log'):
            self._a3_ep_log = []
        self._a3_ep_log.append({'y_max': None, 'audit_max': None, 'err': '%s: %s' % (type(e).__name__, e)})
    return out

FG.FSAF.reset = _patched_reset

# --------------------------------------------------------------------------------------
# 协议常量
# --------------------------------------------------------------------------------------
GP_DIMS = RG.DIMS
GP_KERNELS = RG.KERNELS
GP_PERIODS = RG.PERIODS
GP_LS_LOW, GP_LS_HIGH = RG.LS_LOW, RG.LS_HIGH
GP_N_INIT = RG.N_INIT
BB_F_TYPES = BB.F_TYPES
BB_DIMS = BB.DIMS
BB_LENGTH_SCALES = BB.LENGTH_SCALES
BB_N_INITS = BB.N_INITS

META_ALPHA = ["posterior_mean", "posterior_std", "incumbent", "timestep_perc", "timestep", "budget"]
TAF_FEATURES = ["posterior_mean", "posterior_std", "incumbent", "timestep", "x"]
MES_FEATURES = ["posterior_mean", "posterior_std"]
STD_FEATURES = ["posterior_mean", "posterior_std", "incumbent", "timestep_perc"]

ALL_AFS = ["FSAF", "iclr2020_MetaBO", "MetaBO-T", "EI", "PI", "GP-UCB", "MES", "TAF-ME"]


def gp_env_spec(idx, features, pass_X_to_pi, T):
    return RG.build_env_spec(idx, features, pass_X_to_pi, T)


def bb_env_spec(idx, features, pass_X_to_pi, T):
    return BB.build_env_spec(idx, "EI", features, pass_X_to_pi, T)


def af_features(af):
    """AF -> (features, pass_X_to_pi)。必须在建 dummy env 之前决定，否则网络输入维度不对。"""
    if af in ("iclr2020_MetaBO", "MetaBO-T"):
        return META_ALPHA, False
    if af == "MES":
        return MES_FEATURES, True
    if af == "TAF-ME":
        return TAF_FEATURES, True
    return STD_FEATURES, False


def af_setup(af, idx, kind, dummy, logpath, load_iter, deterministic):
    """返回 (policy_fn, pi, theta, policy_specs)。"""
    feat_order = dummy.unwrapped.feature_order_eval_envs
    D = dummy.unwrapped.D
    pi = None; theta = None; policy_specs = {}

    features, pass_x = af_features(af)
    if af == "FSAF":
        policy_specs = {}
        pi, train_params, _ = ev.load_fsaf_policy(logpath=logpath, load_iter=load_iter,
                                                  env=dummy, device="cpu", deterministic=deterministic)
        th = os.path.join(logpath, "theta_" + str(load_iter))
        if os.path.exists(th):
            with open(th, "rb") as f:
                theta = torch.load(f, map_location="cpu").detach().cpu()
        opts = train_params["policy_options"]
        policy_fn = lambda osp, asp, det: NeuralAF(observation_space=osp, action_space=asp,
                                                   deterministic=det, options=opts)
    elif af == "iclr2020_MetaBO":
        policy_specs = {}
        wdir = os.path.join("iclr2020_weight", dummy.spec.id)
        pi, policy_specs, _ = ev.load_iclr2020_metabo_policy(logpath=wdir, load_iter=load_iter,
                                                             env=dummy, device="cpu", deterministic=False)
        policy_fn = lambda osp, asp, det: iclr2020_NeuralAF(observation_space=osp, action_space=asp,
                                                            deterministic=det,
                                                            options=policy_specs["policy_options"])
    elif af == "MetaBO-T":
        policy_specs = {}
        wdir = os.path.join("iclr2020_weight", _metabot_tag(idx, kind, dummy.spec.id))
        best = _metabot_best(wdir)
        pi, policy_specs, _ = ev.load_iclr2020_metabo_policy(logpath=wdir, load_iter=best,
                                                             env=dummy, device="cpu", deterministic=False)
        policy_specs["metabot_best"] = best
        policy_fn = lambda osp, asp, det: iclr2020_NeuralAF(observation_space=osp, action_space=asp,
                                                            deterministic=det,
                                                            options=policy_specs["policy_options"])
    elif af == "MES":
        policy_specs = {"dim": D}
        policy_fn = lambda *_: MES(dim=D)
    elif af == "EI":
        policy_specs = {}
        policy_fn = lambda *_: EI(feature_order=feat_order)
    elif af == "PI":
        policy_specs = {"xi": 0.5}
        policy_fn = lambda *_: PI(feature_order=feat_order, xi=0.5)
    elif af == "GP-UCB":
        policy_specs = {"kappa": "gp_ucb", "delta": 0.0001}
        policy_fn = lambda *_: UCB(feature_order=feat_order, kappa="gp_ucb", D=D, delta=0.0001)
    elif af == "TAF-ME":
        if kind == "gp":
            kern, dim, per = GP_KERNELS[idx], GP_DIMS[idx], GP_PERIODS[idx]
            f = os.path.join(SRC, "fsaf", "policies", "taf", "taf_{}{}D.pkl".format(kern, dim))
            if not os.path.exists(f):
                generate_taf_data_gps(M=5, kernel=kern, ls=[GP_LS_LOW, GP_LS_HIGH], D=dim, periods=per)
        else:
            ft, dim = BB_F_TYPES[idx], BB_DIMS[idx]
            f = os.path.join(SRC, "fsaf", "policies", "taf", "taf_{}.pkl".format(ft))
            if not os.path.exists(f):
                generate_taf_data_blackbox(M=5, f_type=ft, ls=BB_LENGTH_SCALES[idx], D=dim)
        policy_specs = {"TAF_datafile": f}
        policy_fn = lambda *_: TAF(datafile=f, mode="me")
    else:
        raise ValueError("unknown af " + af)

    return policy_fn, pi, theta, policy_specs, features, pass_x


def _metabot_tag(idx, kind, env_id):
    """与 run_metabo_t.py 的 shot_dir_of 保持一致的目录名（SM 格加 periods 后缀）。"""
    if kind == "gp" and GP_KERNELS[idx] == "SM":
        per = GP_PERIODS[idx]
        return env_id + "_p" + "".join(str(int(round(v * 10))) for v in per)
    return env_id


def _metabot_best(wdir):
    """取微调目录里 reward 最优的迭代号（上游 get_best_iter_idx_reward 口径）。"""
    from fsaf.RL.util import get_best_iter_idx_reward
    try:
        return int(get_best_iter_idx_reward(wdir, 99, init_iter=1))
    except Exception:
        return 99


def _prepare_metabo_weights(env_id):
    """复刻 MetaBO_transfer.py 的 copy 步骤（跳过 PPO 训练）：把 1200 轮预训练权重复制到 env 目录。"""
    root = os.path.join(SRC, "iclr2020_weight")
    dst = os.path.join(root, env_id)
    os.makedirs(dst, exist_ok=True)
    for k in ("weights_1200", "stats_1200", "params_1200"):
        s = os.path.join(root, k); d = os.path.join(dst, k)
        if not os.path.exists(d):
            shutil.copy(s, d)
    return dst


def split_episodes(memory):
    eps, cur = [], []
    for t in memory:
        if bool(t.new):
            if cur:
                eps.append(cur)
            cur = [t]
        else:
            cur.append(t)
    if cur:
        eps.append(cur)
    return eps


def run_one(kind, idx, af, logpath, load_iter, n_episodes, T, n_workers,
            deterministic=True, verbose=True):
    if kind == "gp":
        dim, kern = GP_DIMS[idx], GP_KERNELS[idx]
    else:
        dim, ft = BB_DIMS[idx], BB_F_TYPES[idx]

    # 先探测 features/pass_X_to_pi（需要 dummy env）
    # 用占位 spec 建 dummy 以拿 feature_order；臂相关的 features 由 af_setup 决定
    pre_features, pre_pass_x = af_features(af)
    if kind == "gp":
        probe_spec = gp_env_spec(idx, pre_features, pre_pass_x, T)
    else:
        probe_spec = bb_env_spec(idx, pre_features, pre_pass_x, T)
    eid = probe_spec["env_id"]
    if af == "iclr2020_MetaBO":
        _prepare_metabo_weights(eid)

    if eid in registry.env_specs:
        del registry.env_specs[eid]
    register(id=eid, entry_point="fsaf.environment.function_gym:FSAF",
             max_episode_steps=T, reward_threshold=None, kwargs=probe_spec)
    dummy = gym.make(eid)

    policy_fn, pi, theta, policy_specs, features, pass_x = af_setup(
        af, idx, kind, dummy, logpath, load_iter, deterministic)
    dummy.close()

    # 用真实 features/pass_X_to_pi 重建 env_spec 并 register
    if kind == "gp":
        env_spec = gp_env_spec(idx, features, pass_x, T)
    else:
        env_spec = bb_env_spec(idx, features, pass_x, T)
    assert env_spec["env_id"] == eid, (env_spec["env_id"], eid)
    if eid in registry.env_specs:
        del registry.env_specs[eid]
    register(id=eid, entry_point="fsaf.environment.function_gym:FSAF",
             max_episode_steps=T, reward_threshold=None, kwargs=env_spec)

    n_workers = int(min(n_workers, n_episodes))
    assert (T * n_episodes) % n_workers == 0
    env_seeds = [int(100 + i) for i in range(n_workers)]

    t0 = time.time()
    br = SerialBR(size=T * n_episodes, env_id=eid, env_seeds=env_seeds,
                  policy_fn=policy_fn, n_workers=n_workers, deterministic=deterministic)
    if af == "FSAF":
        br.set_worker_weights(pi=pi, theta=theta, latent=None)
    elif af in ("iclr2020_MetaBO", "MetaBO-T"):
        br.set_worker_weights(pi=pi)
    br.record_batch(gamma=1.0, lam=1.0)
    memory = br.memory.copy()
    wall = time.time() - t0

    # 从各 worker 收集 reset 时的参考值日志
    ep_logs = []
    for w in br.workers:
        lg = list(getattr(w.env.unwrapped, '_a3_ep_log', []))
        ep_logs.append(lg)
    br.cleanup()

    eps = split_episodes(memory)
    # SerialBR 顺序跑 worker 0..n-1，memory 拼接顺序即 worker 分组顺序
    eps_per_worker = n_episodes // n_workers
    trajs, ymaxs, audits, lens, seeds_order = [], [], [], [], []
    pos = 0
    for wi in range(n_workers):
        for k in range(eps_per_worker):
            if pos >= len(eps):
                break
            e = eps[pos]; pos += 1
            trajs.append([float(t.reward) for t in e])
            lens.append(len(e))
            # ep_logs[wi] 的第 k 条对应该 worker 第 k 个 episode（reset 次数可能多 1 次）
            lg = ep_logs[wi][k] if k < len(ep_logs[wi]) else {}
            ymaxs.append(lg.get('y_max'))
            audits.append(lg.get('audit_max'))
            seeds_order.append(int(env_seeds[wi]))

    real_li = load_iter
    if af == "MetaBO-T" and isinstance(policy_specs, dict) and "metabot_best" in policy_specs:
        real_li = int(policy_specs["metabot_best"])

    trail = [t for e in trajs for t in e]
    rew = np.array(trail, dtype=float)
    out = {
        "kind": kind, "idx": idx, "af": af, "load_iter": real_li,
        "T": T, "n_episodes": n_episodes, "n_workers": n_workers,
        "deterministic": deterministic, "wall_s": round(wall, 2),
        "n_trajectories": len(trajs),
        "traj_lengths": lens,
        "seeds": seeds_order,
        "q50_by_step": [], "q25_by_step": [], "q75_by_step": [],
        "final_regrets": [t[-1] for t in trajs],
        "reference_y_max": ymaxs,
        "reference_audit_max": audits,
        "audit_final_regrets": [],
        "audit_q50_by_step": [],
        "trajectories": trajs,
    }
    if kind == "gp":
        out.update({"dim": dim, "kernel": kern, "periods": GP_PERIODS[idx]})
    else:
        out.update({"dim": dim, "f_type": ft})

    # 只统计完整长度 T 的轨迹（防止 done 提前打断）
    good = [t for t in trajs if len(t) == T]
    if good:
        G = np.array(good, dtype=float)
        for j in range(T):
            out["q50_by_step"].append(float(np.median(G[:, j])))
            out["q25_by_step"].append(float(np.percentile(G[:, j], 25)))
            out["q75_by_step"].append(float(np.percentile(G[:, j], 75)))
    # 审计指标：regret_audit(t) = reward(t) + (audit_max - y_max)
    audit_trajs = []
    for i, t in enumerate(trajs):
        y, a = ymaxs[i], audits[i]
        if y is None or a is None:
            continue
        d = max(0.0, float(a) - float(y))
        audit_trajs.append([v + d for v in t])
    out["n_audit_trajectories"] = len(audit_trajs)
    if audit_trajs:
        A = np.array([r for r in audit_trajs if len(r) == T], dtype=float)
        if A.size:
            out["audit_final_regrets"] = [float(v) for v in A[:, -1]]
            out["audit_q50_by_step"] = [float(np.median(A[:, j])) for j in range(T)]

    if verbose:
        print("[A3|{}|idx={}|{}|li={}] eps={} T={} nw={} wall={:.1f}s  med_final={:.6g}  audit_med={:.6g}  trajs={}".format(
            kind, idx, af, load_iter, n_episodes, T, n_workers, wall,
            float(np.median(out["final_regrets"])) if out["final_regrets"] else float("nan"),
            float(np.median(out["audit_final_regrets"])) if out["audit_final_regrets"] else float("nan"),
            len(trajs)), flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", required=True, choices=["gp", "bb"])
    ap.add_argument("--idx", type=int, required=True)
    ap.add_argument("--af", required=True, choices=ALL_AFS)
    ap.add_argument("--li", type=int, default=0)
    ap.add_argument("--model", default="2026-12-05-15-09-43")
    ap.add_argument("--best-iter", type=int, default=710)
    ap.add_argument("--load-iter", type=int, default=None, help="覆盖：FSAF/MetaBO 各自默认")
    ap.add_argument("--n-episodes", type=int, default=None)
    ap.add_argument("--n-workers", type=int, default=10)
    ap.add_argument("--T", type=int, default=None)
    ap.add_argument("--deterministic", type=int, default=1)
    ap.add_argument("--adapt", type=int, default=0,
                    help="FSAF 走 5-shot metaAdapt 适配目录（论文口径）；li=0 用 weights_best，li>0 用 theta_{li-1}")
    ap.add_argument("--shot-dir", default=None, help="显式指定适配目录，覆盖 --adapt 自动命名")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    if not os.path.isabs(a.out):
        a.out = os.path.normpath(os.path.join(HERE, a.out))
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)

    if a.kind == "gp":
        T = a.T or 100
        n_eps = a.n_episodes or 100
    else:
        T = a.T or 80
        n_eps = a.n_episodes or 200

    logpath = os.path.join(SRC, "fsaf", "log", "FSAF-GP-v0", a.model)
    if a.af in ("FSAF", "iclr2020_MetaBO", "MetaBO-T"):
        if a.af == "FSAF":
            li = a.load_iter if a.load_iter is not None else (a.best_iter if a.li == 0 else a.li - 1)
        elif a.af == "MetaBO-T":
            li = a.load_iter if a.load_iter is not None else -1  # -1 = 自动取 best
        else:
            li = a.load_iter if a.load_iter is not None else 1200
    else:
        li = 0

    # FSAF 论文口径：先做 5-shot metaAdapt，再在适配目录上评测
    # （li=0 -> 未适配的 weights_{best_iter}；li=k -> 第 k 步适配后的 theta_{k-1}）
    # 目录命名必须与 a3_adapt.py 的 adapt_shot_dir() 完全一致
    if a.af == "FSAF" and (a.adapt or a.shot_dir):
        if a.shot_dir:
            shot = a.shot_dir
            if not os.path.isabs(shot):
                shot = os.path.join(logpath, shot)
        elif a.kind == "gp":
            shot = os.path.join(logpath, "shota3_gp%d_%s%d" % (a.idx, GP_KERNELS[a.idx], GP_DIMS[a.idx]))
        else:
            shot = os.path.join(logpath, "shota3_bb%d_%s%d" % (a.idx, BB_F_TYPES[a.idx], BB_DIMS[a.idx]))
        if a.li > 0:
            need = ["weights_%d" % li, "params_%d" % li]
        else:
            need = ["weights_%d" % a.best_iter, "params_%d" % a.best_iter]
        miss = [k for k in need if not os.path.exists(os.path.join(shot, k))]
        if miss:
            out = {"kind": a.kind, "idx": a.idx, "af": a.af, "li": a.li, "ok": False,
                   "error": "adapt dir missing %s (dir=%s)" % (",".join(miss), shot),
                   "shot_path": shot, "elapsed_s": 0.0}
            with open(a.out, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=1)
            print("[A3|%s|idx=%d|%s|li=%d] FAIL missing adapt ckpt %s -> %s" % (
                a.kind, a.idx, a.af, a.li, ",".join(miss), shot), flush=True)
            return
        logpath = shot
        print("[A3|%s|idx=%d|%s|li=%d] using adapt dir %s (load_iter=%d)" % (
            a.kind, a.idx, a.af, a.li, shot, li), flush=True)

    t_all = time.time()
    try:
        out = run_one(a.kind, a.idx, a.af, logpath, li, n_eps, T, a.n_workers,
                      deterministic=bool(a.deterministic))
        out.update({"model": a.model, "best_iter": a.best_iter, "li": a.li,
                    "adapt": int(bool(a.adapt or a.shot_dir)),
                    "shot_path": os.path.basename(logpath) if (a.af == "FSAF" and (a.adapt or a.shot_dir)) else None,
                    "elapsed_s": round(time.time() - t_all, 1), "ok": True})
    except Exception as e:
        import traceback
        traceback.print_exc()
        out = {"kind": a.kind, "idx": a.idx, "af": a.af, "li": a.li, "ok": False,
               "error": "%s: %s" % (type(e).__name__, e),
               "elapsed_s": round(time.time() - t_all, 1)}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("DONE -> %s  ok=%s" % (a.out, out.get("ok")), flush=True)


if __name__ == "__main__":
    main()
