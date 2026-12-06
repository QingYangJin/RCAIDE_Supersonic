# -*- coding: utf-8 -*-
"""A1 多 seed 汇总：读 out/a1_seed_sweep.json + 各 seed 的 log 目录，输出稳定性统计。

用法：python a1_seed_summary.py [--iters 300] [--out out/a1_seed_summary]
产物：out/a1_seed_summary.md + out/a1_seed_summary.json
"""
import os, sys, json, glob, re, argparse, statistics, pickle

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_ROOT = os.path.join(HERE, "fsaf_src", "fsaf", "log", "FSAF-GP-v0")
OUT = os.path.join(HERE, "out")


def load_stats_dir(d):
    """读一个 log 目录下所有 stats_N，返回 [(iter, dict)] 按 iter 升序。"""
    rows = []
    for p in glob.glob(os.path.join(d, "stats_*")):
        m = re.search(r"stats_(\d+)$", p)
        if not m:
            continue
        it = int(m.group(1))
        try:
            with open(p, "rb") as f:
                try:
                    st = pickle.load(f)
                except Exception:
                    f.seek(0)
                    st = pickle.load(f, encoding="latin1")
        except Exception as e:
            print("  [warn] cannot load", p, e)
            continue
        bs = st.get("batch_stats", {}) if isinstance(st, dict) else {}
        # 字段名随上游版本有两套写法：batch_stats 内是 avg_ep_reward（单数），旧版是 avg_ep_rewards
        def pick(d, *names):
            for n in names:
                if isinstance(d, dict) and d.get(n) is not None:
                    return d.get(n)
            return None
        rows.append((it, {
            "iter": it,
            "n_timesteps": st.get("n_timesteps"),
            "n_optsteps": st.get("n_optsteps"),
            "t_train_s": st.get("t_train"),
            "avg_step_reward": pick(bs, "avg_step_reward", "avg_step_rewards"),
            "avg_initial_reward": pick(bs, "avg_initial_reward", "avg_initial_rewards"),
            "avg_terminal_reward": pick(bs, "avg_terminal_reward", "avg_terminal_rewards"),
            "avg_ep_reward": pick(bs, "avg_ep_reward", "avg_ep_rewards"),
            "avg_ep_len": pick(bs, "avg_ep_len", "avg_ep_lens"),
            "n_new": bs.get("n_new") if isinstance(bs, dict) else None,
            "batch_size": bs.get("size") if isinstance(bs, dict) else None,
        }))
    rows.sort(key=lambda x: x[0])
    return rows


def agg(vals):
    vals = [v for v in vals if isinstance(v, (int, float))]
    if not vals:
        return None
    return {
        "n": len(vals),
        "mean": statistics.fmean(vals),
        "median": statistics.median(vals),
        "min": min(vals),
        "max": max(vals),
        "stdev": statistics.stdev(vals) if len(vals) > 1 else 0.0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iters", type=int, default=300)
    ap.add_argument("--sweep", default=None, help="sweep json path; default out/a1_seed_sweep.json")
    ap.add_argument("--out", default=os.path.join(OUT, "a1_seed_summary"))
    a = ap.parse_args()

    sweep_p = a.sweep or os.path.join(OUT, "a1_seed_sweep.json")
    sweep = []
    if os.path.exists(sweep_p):
        sweep = json.load(open(sweep_p, encoding="utf-8"))

    seed2dir = {}
    for r in sweep:
        if r.get("iters") not in (None, a.iters):
            continue
        if r.get("ok") is False:
            continue
        lp = r.get("logpath")
        if lp and os.path.isdir(lp):
            seed2dir[int(r["seed"])] = lp
        elif r.get("log"):
            seed2dir[int(r["seed"])] = r["log"]

    res = {"iters": a.iters, "seeds": {}, "main": None}

    main_dir = os.path.join(LOG_ROOT, "2026-12-05-15-09-43")
    if os.path.isdir(main_dir):
        rows = load_stats_dir(main_dir)
        res["main"] = {"dir": main_dir, "n_ckpt": len(rows),
                       "iters": [rows[0][0], rows[-1][0]] if rows else None,
                       "last": rows[-1][1] if rows else None}

    for seed in sorted(seed2dir):
        d = seed2dir[seed]
        rows = load_stats_dir(d)
        if not rows:
            res["seeds"][str(seed)] = {"dir": d, "n_ckpt": 0, "error": "no stats"}
            continue
        tail = rows[-10:]
        res["seeds"][str(seed)] = {
            "dir": d,
            "n_ckpt": len(rows),
            "iters": [rows[0][0], rows[-1][0]],
            "tail_n": len(tail),
            "avg_ep_reward_tail": agg([r[1]["avg_ep_reward"] for r in tail]),
            "avg_step_reward_tail": agg([r[1]["avg_step_reward"] for r in tail]),
            "avg_ep_len_tail": agg([r[1]["avg_ep_len"] for r in tail]),
            "t_train_s_end": rows[-1][1]["t_train_s"],
            "rows": [r[1] for r in rows],
        }

    xs = [v["avg_ep_reward_tail"]["mean"] for v in res["seeds"].values()
          if v.get("avg_ep_reward_tail")]
    res["cross_seed"] = {
        "n": len(xs),
        "mean": statistics.fmean(xs) if xs else None,
        "stdev": statistics.stdev(xs) if len(xs) > 1 else None,
        "cv": (statistics.stdev(xs) / abs(statistics.fmean(xs)))
        if len(xs) > 1 and statistics.fmean(xs) != 0 else None,
        "min": min(xs) if xs else None,
        "max": max(xs) if xs else None,
    }

    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out + ".json", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)

    L = ["# A1 多 seed 复验汇总（%d 轮/seed）" % a.iters, ""]
    L.append("数据源：%s" % os.path.basename(sweep_p))
    L.append("")
    L.append("## 跨 seed 末段一致性（末 10 个 checkpoint 的 avg_ep_reward 均值）")
    L.append("")
    L.append("| seed | ckpt 范围 | n | avg_ep_reward(末段 mean±sd) | avg_step_reward | avg_ep_len | t_train(s) |")
    L.append("|---|---|---|---|---|---|---|")
    for seed in sorted(res["seeds"], key=lambda s: int(s)):
        v = res["seeds"][seed]
        if v.get("error") or not v.get("avg_ep_reward_tail"):
            L.append("| %s | - | 0 | - | - | - | - |" % seed)
            continue
        e = v["avg_ep_reward_tail"]; s = v["avg_step_reward_tail"]; l = v["avg_ep_len_tail"]
        L.append("| %s | %d-%d | %d | %.2f ± %.2f | %.3f | %.1f | %.0f |" % (
            seed, v["iters"][0], v["iters"][1], v["n_ckpt"],
            e["mean"], e["stdev"], s["mean"], l["mean"], v["t_train_s_end"] or -1))
    cs = res["cross_seed"]
    L.append("")
    if cs["n"] > 1:
        L.append("跨 seed：mean=%.2f  sd=%.2f  CV=%.1f%%  range=[%.2f, %.2f]" % (
            cs["mean"], cs["stdev"], (cs["cv"] or 0) * 100, cs["min"], cs["max"]))
    else:
        L.append("跨 seed：样本不足（n=%d）" % cs["n"])
    if res["main"]:
        m = res["main"]
        L.append("")
        L.append("## 主训练（1000 轮）")
        L.append("")
        L.append("目录 %s，共 %d 个 checkpoint（%d..%d）。" % (
            os.path.basename(m["dir"]), m["n_ckpt"], m["iters"][0], m["iters"][1]))
        if m["last"]:
            la = m["last"]
            L.append("末个 checkpoint：avg_ep_reward=%.2f avg_step_reward=%.3f avg_ep_len=%.1f "
                     "n_timesteps=%s t_train=%.0f s" % (
                         la["avg_ep_reward"] or -1, la["avg_step_reward"] or -1,
                         la["avg_ep_len"] or -1, la["n_timesteps"], la["t_train_s"] or -1))
    L.append("")
    L.append("> 说明：avg_ep_reward 在训练中存在强震荡（见 a1_train_curve.png 面板 a/d），"
             "单点不可作为收敛判据；本表用末 10 个 checkpoint 的均值与标准差刻画该 seed 的近期水平。")
    open(a.out + ".md", "w", encoding="utf-8").write("\n".join(L) + "\n")
    print("[OK] wrote", a.out + ".json", "/", a.out + ".md")
    print("\n".join(L))


if __name__ == "__main__":
    main()
