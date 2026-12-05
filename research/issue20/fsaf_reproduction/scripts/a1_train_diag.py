# -*- coding: utf-8 -*-
"""A1 训练过程诊断：解析 stats_N，检查元损失/梯度/数值异常、采样步与优化步节奏。
输出 out/a1_train_diag.json + out/a1_train_diag.md
"""
import os, glob, pickle, json, math
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "fsaf_src", "fsaf", "log", "FSAF-GP-v0", "2026-12-05-15-09-43")


def load(p):
    with open(p, "rb") as f:
        try:
            return pickle.load(f)
        except Exception:
            f.seek(0)
            return pickle.load(f, encoding="latin1")


def arr(v):
    if v is None:
        return np.array([])
    if isinstance(v, np.ndarray):
        return v.ravel()
    try:
        return np.asarray(list(v), dtype=float).ravel()
    except Exception:
        return np.array([])


rows = []
files = []
for p in glob.glob(os.path.join(LOG, "stats_*")):
    b = os.path.basename(p).split("_")[1]
    if b.isdigit():
        files.append((int(b), p))
files.sort()

nan_hits = []
for it, p in files:
    d = load(p)
    lv = arr(d.get("losses"))
    n_bad = int(np.sum(~np.isfinite(lv))) if lv.size else 0
    if n_bad:
        nan_hits.append((it, n_bad, int(lv.size)))
    bs = d.get("batch_stats") or {}
    rows.append({
        "iter": it,
        "n_timesteps": int(d.get("n_timesteps", 0)),
        "n_optsteps": int(d.get("n_optsteps", 0)),
        "t_train": float(d.get("t_train", 0.0)),
        "t_optim": float(d.get("t_optim", 0.0)),
        "n_losses": int(lv.size),
        "loss_min": (float(np.nanmin(lv)) if lv.size else None),
        "loss_max": (float(np.nanmax(lv)) if lv.size else None),
        "loss_last": (float(lv[-1]) if lv.size else None),
        "n_bad": n_bad,
        "batch_size": bs.get("size"),
        "avg_step_reward": bs.get("avg_step_reward"),
        "avg_ep_reward": bs.get("avg_ep_reward"),
        "avg_ep_len": bs.get("avg_ep_len"),
        "n_new": bs.get("n_new"),
        "t_batch": bs.get("t_batch"),
    })

first = rows[0] if rows else {}
last = rows[-1] if rows else {}
out = {
    "n_checkpoints": len(rows),
    "iter_first": first.get("iter"),
    "iter_last": last.get("iter"),
    "n_timesteps_last": last.get("n_timesteps"),
    "n_optsteps_last": last.get("n_optsteps"),
    "t_train_last_s": last.get("t_train"),
    "nan_inf_hits": nan_hits[:20],
    "n_nan_inf_checkpoints": len(nan_hits),
    "rows": rows,
}
with open(os.path.join(HERE, "out", "a1_train_diag.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)


def f(x, fmt="%.4g"):
    return (fmt % x) if isinstance(x, (int, float)) else "—"


md = ["# A1 训练过程诊断", ""]
md.append("| 项 | 值 |")
md.append("|---|---|")
md.append("| checkpoint 数 | %d |" % len(rows))
md.append("| 覆盖迭代 | %s – %s |" % (first.get("iter"), last.get("iter")))
md.append("| n_timesteps（末） | %s / 128000（目标） |" % last.get("n_timesteps"))
md.append("| n_optsteps（末） | %s |" % last.get("n_optsteps"))
md.append("| t_train（末，s） | %.1f |" % (last.get("t_train") or 0))
md.append("| NaN/Inf 命中 checkpoint 数 | %d |" % len(nan_hits))
md.append("")
md.append("## 逐 checkpoint")
md.append("")
md.append("| iter | n_timesteps | n_optsteps | t_train_s | t_batch_s | n_new | avg_step_rew | avg_ep_rew | avg_ep_len | loss_last | n_losses | n_bad |")
md.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
for r in rows:
    md.append("| %d | %d | %d | %.1f | %s | %s | %s | %s | %s | %s | %d | %d |" % (
        r["iter"], r["n_timesteps"], r["n_optsteps"], r["t_train"],
        f(r["t_batch"], "%.3f"), f(r["n_new"], "%.0f"),
        f(r["avg_step_reward"]), f(r["avg_ep_reward"]),
        f(r["avg_ep_len"], "%.2f"), f(r["loss_last"]),
        r["n_losses"], r["n_bad"]))
with open(os.path.join(HERE, "out", "a1_train_diag.md"), "w", encoding="utf-8") as fh:
    fh.write("\n".join(md) + "\n")
print("ok rows=%d nan_ckpts=%d" % (len(rows), len(nan_hits)))
print("last:", json.dumps(last, ensure_ascii=False))
