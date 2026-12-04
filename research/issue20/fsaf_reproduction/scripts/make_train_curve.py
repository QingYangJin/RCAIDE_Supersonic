# -*- coding: utf-8 -*-
"""解析 FSAF 训练 log 目录下的 stats_N（pickle），画宏观收敛曲线 + 导出 CSV。

说明：stats_N 里的 avg_step_rews / avg_init_rews / ... 是**该轮 24 次采样**的序列，
不是跨轮累积曲线；跨轮可比的是 batch_stats 里的宏观量（avg_ep_reward 等）与 t_train。
"""
import os, sys, glob, pickle, csv
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import rcParams

rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
LOGROOT = os.path.join(HERE, "fsaf_src", "fsaf", "log", "FSAF-GP-v0")


def load_stats(logdir):
    items = []
    for f in glob.glob(os.path.join(logdir, "stats_*")):
        n = int(os.path.basename(f).split("_")[1])
        with open(f, "rb") as fh:
            try:
                d = pickle.load(fh, encoding="latin1")
            except Exception:
                fh.seek(0)
                d = pickle.load(fh)
        items.append((n, d))
    items.sort()
    return items


def main(model):
    logdir = os.path.join(LOGROOT, model)
    items = load_stats(logdir)
    print("iters:", [n for n, _ in items])

    rows = []
    for n, d in items:
        bs = d.get("batch_stats", {})
        rows.append([n, int(d["n_timesteps"]), int(d["n_optsteps"]), float(d["t_train"]),
                     bs.get("size"), bs.get("avg_step_reward"), bs.get("avg_initial_reward"),
                     bs.get("avg_terminal_reward"),
                     float(np.asarray(bs.get("avg_ep_reward", np.nan)).ravel()[0])
                        if bs.get("avg_ep_reward") is not None else None,
                     float(bs.get("avg_ep_len", np.nan)), bs.get("n_new")])
    p = os.path.join(OUT, "train_macro_%s.csv" % model.replace(":", "-"))
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["iter", "n_timesteps", "n_optsteps", "t_train_s", "batch_size",
                    "avg_step_reward", "avg_initial_reward", "avg_terminal_reward",
                    "avg_ep_reward", "avg_ep_len", "n_new"])
        w.writerows(rows)
    print("saved", p)

    it = [r[0] for r in rows]
    fig, axes = plt.subplots(2, 2, figsize=(11.5, 7.4))

    ax = axes[0][0]
    ax.plot(it, [r[8] for r in rows], "o-", color="#d62728", label="avg_ep_reward")
    ax.set_xlabel("训练轮次 iter"); ax.set_ylabel("avg_ep_reward")
    ax.set_title("(a) 每轮平均 episode 回报（neg_log10 变换）")
    ax.grid(alpha=0.3)
    ax2 = ax.twinx()
    ax2.plot(it, [r[5] for r in rows], "s--", color="#1f77b4", label="avg_step_reward")
    ax2.set_ylabel("avg_step_reward", color="#1f77b4")
    ax.legend(loc="upper left", fontsize=8); ax2.legend(loc="upper right", fontsize=8)

    ax = axes[0][1]
    ax.plot(it, [r[3] / 60.0 for r in rows], "o-", color="#2ca02c")
    ax.set_xlabel("训练轮次 iter"); ax.set_ylabel("累计训练时间 [min]")
    ax.set_title("(b) 累计训练时间（%.1f min/轮）" % (rows[-1][3] / 60.0 / max(1, it[-1])))
    ax.grid(alpha=0.3)

    ax = axes[1][0]
    # 最近一轮的 24 次采样序列
    n_last, d_last = items[-1]
    a = np.array(d_last["avg_ep_rews"], dtype=float).ravel()
    b = np.array(d_last["avg_step_rews"], dtype=float).ravel()
    ax.plot(np.arange(len(a)), a, "o-", color="#d62728", label="avg_ep_rews")
    ax.set_xlabel("该轮内采样段序号（9 次 task + 15 次粒子）")
    ax.set_ylabel("avg_ep_rews", color="#d62728")
    ax.set_title("(c) iter %d 内 24 次采样的回报分布" % n_last)
    ax.grid(alpha=0.3)
    ax3 = ax.twinx()
    ax3.plot(np.arange(len(b)), b, "s--", color="#1f77b4", label="avg_step_rews")
    ax3.set_ylabel("avg_step_rews", color="#1f77b4")

    ax = axes[1][1]
    ax.plot(it, [r[1] for r in rows], "o-", color="#9467bd")
    ax.set_xlabel("训练轮次 iter"); ax.set_ylabel("n_timesteps")
    ax.set_title("(d) 训练进度（batch_size=128，每轮 +128 步）")
    ax.grid(alpha=0.3)

    plt.tight_layout()
    p2 = os.path.join(OUT, "fig_train_curve_%s.png" % model.replace(":", "-"))
    fig.savefig(p2, dpi=150); plt.close(fig)
    print("saved", p2)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "2026-12-05-00-43-00")
