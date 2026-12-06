# -*- coding: utf-8 -*-
"""A3 Figure 2 / Figure 7 复现图：从 out/a3res/*.json 画收敛曲线。

两种口径分别出图：
  raw    —— 上游原指标（可负）
  author —— 作者 plot_results.py:42-87 的 R_best 同 episode 全臂共享偏移（论文口径，非负）
输出 out/fig_a3_gp.png / out/fig_a3_bb.png（raw）与 out/fig_a3_gp_author.png / out/fig_a3_bb_author.png。
"""
import os, json, glob, argparse
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "out", "a3res")

AFS = ["FSAF", "iclr2020_MetaBO", "MetaBO-T", "TAF-ME", "EI", "PI", "GP-UCB", "MES"]
LAB = {"iclr2020_MetaBO": "MetaBO"}
COL = {"FSAF": "#d62728", "iclr2020_MetaBO": "#9467bd", "MetaBO-T": "#e377c2", "TAF-ME": "#8c564b",
       "EI": "#1f77b4", "PI": "#2ca02c", "GP-UCB": "#ff7f0e", "MES": "#17becf"}
CELLS3 = [("SM [0.2,0.4,0.8] 3D", 6), ("SM [0.3,0.6,0.9] 3D", 4), ("RBF 3D", 2), ("Matern-3/2 3D", 0)]
CELLS5 = [("SM [0.2,0.4,0.8] 5D", 7), ("SM [0.3,0.6,0.9] 5D", 5), ("RBF 5D", 3), ("Matern-3/2 5D", 1)]
BB = [("STYBLINSKI-TANG 2D", 0), ("egg 2D", 1), ("ackley 2D", 2), ("DIXON-PRICE 7D", 3), ("POWELL 10D", 4)]


def load():
    out = {}
    for p in glob.glob(os.path.join(RES, "*.json")):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        if not d.get("ok"):
            continue
        k = (d["kind"], d["idx"], d["af"])
        prev = out.get(k)
        if prev is None:
            out[k] = d
        else:
            def rank(x):
                li = x.get("load_iter") or 0
                return (0 if li in (710, 1200, 0) else 1, -(x.get("load_iter") or 0))
            if rank(d) < rank(prev):
                out[k] = d
    return out


def author_fix(trajs):
    """R_best 同 episode 全臂共享偏移（作者 plot_results.py:42-87 口径）。"""
    nmax = max(len(v) for v in trajs.values())
    Rb = []
    for i in range(nmax):
        fins = [v[i][-1] for v in trajs.values() if len(v) > i]
        Rb.append(min(fins) if fins else 0.0)
    out = {}
    for af, ts in trajs.items():
        fixed = []
        for i, t in enumerate(ts):
            rb = Rb[i] if i < len(Rb) else 0.0
            sh = -rb if rb < 0 else 0.0
            fixed.append([x + sh for x in t])
        out[af] = fixed
    return out


def band(trajs):
    n = min(len(t) for t in trajs)
    A = np.array([t[:n] for t in trajs], dtype=float)
    return (np.percentile(A, 50, axis=0), np.percentile(A, 25, axis=0),
            np.percentile(A, 75, axis=0))


def panel(ax, res, kind, idx, title, mode):
    cnt = 0
    ntr = 0
    # 先把该格所有臂的轨迹取出来，author 口径需要全臂同时在场
    raw = {}
    for af in AFS:
        r = res.get((kind, idx, af))
        if not r or not r.get("trajectories"):
            continue
        tr = [t for t in r["trajectories"] if len(t) >= 5]
        if tr:
            raw[af] = tr
    if not raw:
        ax.set_title("%s (no data)" % title, fontsize=10)
        ax.axis("off")
        return 0
    src = author_fix(raw) if mode == "author" else raw
    for af in AFS:
        if af not in src:
            continue
        q50, q25, q75 = band(src[af])
        x = np.arange(1, len(q50) + 1)
        ax.plot(x, q50 * 100, label=LAB.get(af, af), color=COL.get(af), lw=1.6)
        ax.fill_between(x, q25 * 100, q75 * 100, color=COL.get(af), alpha=0.13, lw=0)
        cnt += 1
        ntr = len(src[af])
    ax.set_title("%s (n=%d)" % (title, ntr), fontsize=10)
    ax.set_xlabel("step")
    ax.set_ylabel("simple regret x100")
    ax.grid(alpha=0.25)
    return cnt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "out"))
    a = ap.parse_args()
    res = load()
    for mode in ("raw", "author"):
        for kind, cells, fn, T in (("gp", CELLS3 + CELLS5, "fig_a3_gp", 100),
                                   ("bb", BB, "fig_a3_bb", 80)):
            if kind == "gp":
                fig, axes = plt.subplots(2, 4, figsize=(19, 8.4))
            else:
                fig, axes = plt.subplots(2, 3, figsize=(15, 8.4))
            axes = np.array(axes).ravel()
            for j, (name, idx) in enumerate(cells):
                panel(axes[j], res, kind, idx, name, mode)
            for j in range(len(cells), len(axes)):
                axes[j].axis("off")
            h, l = axes[0].get_legend_handles_labels()
            if h:
                fig.legend(h, l, loc="lower center", ncol=7, frameon=False, fontsize=10)
            fig.suptitle("A3 reproduction: %s (%s metric, median with 25-75%% band)" % (
                kind.upper(), mode), fontsize=12)
            fig.tight_layout(rect=(0, 0.05, 1, 0.97))
            suffix = "" if mode == "raw" else "_author"
            p = os.path.join(a.out, fn + suffix + ".png")
            fig.savefig(p, dpi=130)
            plt.close(fig)
            print("wrote", p)


if __name__ == "__main__":
    main()
