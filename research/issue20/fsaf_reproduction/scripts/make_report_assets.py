# -*- coding: utf-8 -*-
"""把评测 JSON 导出为逐种子轨迹 CSV + 收敛曲线图（Issue #20 要求）。"""
import json, os, csv, glob
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import rcParams

rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")


def dump_traj_csv(js_path):
    """逐种子轨迹 CSV。黑盒脚本有 trajectories 字段（n_episodes × T）。"""
    d = json.load(open(js_path, encoding="utf-8"))
    base = os.path.splitext(os.path.basename(js_path))[0]
    rows = []
    for r in d["results"]:
        if "error" in r or "trajectories" not in r:
            continue
        for ep, traj in enumerate(r["trajectories"]):
            for t, v in enumerate(traj, start=1):
                rows.append([r["f_type"], r["dim"], r["af"], r["load_iter"],
                             r["n_episodes"], r["T"], ep, 100 + ep, t, v])
    if not rows:
        return None
    p = os.path.join(OUT, "traj_%s.csv" % base)
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["f_type", "dim", "af", "load_iter", "n_episodes", "T",
                    "episode_idx", "env_seed", "step", "simple_regret"])
        w.writerows(rows)
    return p


def dump_final_csv(js_path):
    """逐种子最终 regret CSV（即使没有 trajectories 也能导出）。"""
    d = json.load(open(js_path, encoding="utf-8"))
    base = os.path.splitext(os.path.basename(js_path))[0]
    rows = []
    for r in d["results"]:
        if "error" in r or "final_regrets" not in r:
            continue
        for i, v in enumerate(r["final_regrets"]):
            rows.append([r.get("f_type", ""), r.get("dim", ""), r["af"], r["load_iter"],
                         i, 100 + i, r["T"], v])
    if not rows:
        return None
    p = os.path.join(OUT, "final_%s.csv" % base)
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["f_type", "dim", "af", "load_iter", "episode_idx", "env_seed", "T", "final_simple_regret"])
        w.writerows(rows)
    return p


def plot_blackbox(js_path):
    d = json.load(open(js_path, encoding="utf-8"))
    ftypes = []
    for r in d["results"]:
        if "error" not in r and r["f_type"] not in ftypes:
            ftypes.append(r["f_type"])
    afs = ["FSAF", "EI", "PI", "GP-UCB", "MES"]
    colors = {"FSAF": "#d62728", "EI": "#1f77b4", "PI": "#2ca02c",
              "GP-UCB": "#ff7f0e", "MES": "#9467bd"}
    fig, axes = plt.subplots(1, len(ftypes), figsize=(5.2 * len(ftypes), 4.3))
    if len(ftypes) == 1:
        axes = [axes]
    for ax, ft in zip(axes, ftypes):
        for af in afs:
            cand = [r for r in d["results"] if r.get("f_type") == ft and r["af"] == af and "q50_by_step" in r]
            if not cand:
                continue
            r = cand[0]
            x = np.arange(1, len(r["q50_by_step"]) + 1)
            ax.plot(x, r["q50_by_step"], "-", color=colors[af], lw=1.6, label=af)
            ax.fill_between(x, r["q25_by_step"], r["q75_by_step"], color=colors[af], alpha=0.13)
        ax.set_yscale("symlog", linthresh=1e-3)
        ax.set_xlabel("函数评价次数 (T)")
        ax.set_ylabel("simple regret（中位数，阴影为 25–75%）")
        ax.set_title("%s (%dD)，weights_%d 零适配" % (ft, d["results"][0]["dim"], d["best_iter"]), fontsize=10)
        ax.grid(alpha=0.3); ax.legend(fontsize=8)
    plt.tight_layout()
    base = os.path.splitext(os.path.basename(js_path))[0]
    p = os.path.join(OUT, "fig_conv_%s.png" % base)
    fig.savefig(p, dpi=150); plt.close(fig)
    return p


def plot_gps(js_path):
    d = json.load(open(js_path, encoding="utf-8"))
    groups = []
    for r in d["results"]:
        if "error" in r or "q50_by_step" not in r:
            continue
        key = "%dD %s" % (r["dim"], r["kernel"])
        if key not in groups:
            groups.append(key)
    afs = ["FSAF", "EI", "PI", "GP-UCB", "MES"]
    colors = {"FSAF": "#d62728", "EI": "#1f77b4", "PI": "#2ca02c",
              "GP-UCB": "#ff7f0e", "MES": "#9467bd"}
    fig, axes = plt.subplots(1, len(groups), figsize=(5.2 * len(groups), 4.3), squeeze=False)
    axes = axes[0]
    for ax, g in zip(axes, groups):
        dim, ker = g.split(" ", 1)
        for af in afs:
            cand = [r for r in d["results"]
                    if "%dD %s" % (r["dim"], r["kernel"]) == g and r["af"] == af and "q50_by_step" in r]
            if not cand:
                continue
            r = cand[0]
            steps = sorted(int(k) for k in r["q50_by_step"])
            y = [r["q50_by_step"][str(s)] for s in steps]
            ax.plot(steps, y, "o-", color=colors[af], lw=1.6, ms=5, label=af)
        ax.set_xlabel("函数评价次数")
        ax.set_ylabel("simple regret（中位数）")
        ax.set_title("合成 GP：%s" % g, fontsize=10)
        ax.grid(alpha=0.3); ax.legend(fontsize=8)
    plt.tight_layout()
    base = os.path.splitext(os.path.basename(js_path))[0]
    p = os.path.join(OUT, "fig_conv_%s.png" % base)
    fig.savefig(p, dpi=150); plt.close(fig)
    return p


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for f in sorted(glob.glob(os.path.join(OUT, "eval_*.json"))):
        print("==", os.path.basename(f))
        try:
            print("  traj :", dump_traj_csv(f))
        except Exception as e:
            print("  traj FAIL", e)
        try:
            print("  final:", dump_final_csv(f))
        except Exception as e:
            print("  final FAIL", e)
        try:
            if "gps" in os.path.basename(f):
                print("  fig  :", plot_gps(f))
            else:
                print("  fig  :", plot_blackbox(f))
        except Exception as e:
            import traceback; traceback.print_exc()
