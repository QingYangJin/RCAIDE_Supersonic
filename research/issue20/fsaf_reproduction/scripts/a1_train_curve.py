# -*- coding: utf-8 -*-
"""A1 训练曲线 + checkpoint 快照（100/300/710/末轮）。

用法:
  python a1_train_curve.py --logdir <LOG> --out out/a1_train_curve
"""
import os, sys, glob, json, pickle, argparse

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
SNAP_ITERS = [100, 300, 500, 710, 1000]


def load_stats(logdir):
    files = glob.glob(os.path.join(logdir, "stats_*"))
    rows = []
    for f in files:
        it = int(os.path.basename(f).split("_")[1])
        try:
            with open(f, "rb") as fh:
                d = pickle.load(fh, encoding="latin1")
        except Exception:
            continue
        bs = d.get("batch_stats", {}) or {}
        n = int(d.get("n_iters", it))
        rows.append(dict(
            iter=n,
            n_timesteps=int(d.get("n_timesteps", 0)),
            n_optsteps=int(d.get("n_optsteps", 0)),
            t_train=float(d.get("t_train", 0.0)),
            avg_step_reward=float(bs.get("avg_step_reward", np.nan)),
            avg_initial_reward=float(bs.get("avg_initial_reward", np.nan)),
            avg_terminal_reward=float(bs.get("avg_terminal_reward", np.nan)),
            avg_ep_reward=float(bs.get("avg_ep_reward", np.nan)),
            avg_ep_len=float(bs.get("avg_ep_len", np.nan)),
            n_new=int(bs.get("n_new", 0)),
            size=int(bs.get("size", 0)),
            t_batch=float(bs.get("t_batch", np.nan)),
            sps=float(bs.get("sps", np.nan)),
        ))
    rows.sort(key=lambda r: r["iter"])
    return rows


def export_csv(rows, path):
    import csv
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def plot(rows, path, title):
    if not rows:
        print("no data")
        return
    it = [r["iter"] for r in rows]
    fig, ax = plt.subplots(2, 2, figsize=(13, 8))
    a = ax[0, 0]
    a.plot(it, [r["avg_ep_reward"] for r in rows], "b-o", ms=2.5, label="avg_ep_reward")
    a.set_xlabel("iteration"); a.set_ylabel("avg episode reward")
    a.set_yscale("symlog")
    a.grid(alpha=.3); a.legend(fontsize=8)
    a2 = a.twinx()
    a2.plot(it, [r["avg_step_reward"] for r in rows], "r--", lw=1, label="avg_step_reward")
    a2.set_ylabel("avg step reward"); a2.legend(fontsize=8, loc="lower right")

    b = ax[0, 1]
    b.plot(it, [r["t_train"] / 3600.0 for r in rows], "g-o", ms=2.5)
    b.set_xlabel("iteration"); b.set_ylabel("cumulative train time (h)")
    b.grid(alpha=.3)

    c = ax[1, 0]
    c.plot(it, [r["n_timesteps"] for r in rows], "m-o", ms=2.5, label="n_timesteps")
    c.set_xlabel("iteration"); c.set_ylabel("n_timesteps")
    c.grid(alpha=.3); c.legend(fontsize=8)

    d = ax[1, 1]
    d.plot(it, [r["avg_ep_len"] for r in rows], "c-o", ms=2.5)
    d.set_xlabel("iteration"); d.set_ylabel("avg episode length")
    d.grid(alpha=.3)

    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--logdir", required=True)
    ap.add_argument("--out", default=os.path.join(HERE, "out", "a1_train_curve"), help="输出前缀，会写成 <out>.csv / <out>.png")
    ap.add_argument("--snapshot-root", default=os.path.join(HERE, "checkpoints"))
    a = ap.parse_args()
    os.makedirs(os.path.dirname(a.out), exist_ok=True)

    rows = load_stats(a.logdir)
    print("stats loaded: %d rows, iters %s .. %s" % (
        len(rows), rows[0]["iter"] if rows else None, rows[-1]["iter"] if rows else None))
    export_csv(rows, a.out + ".csv")
    plot(rows, a.out + ".png", "FSAF 1000-iteration training (%s)" % os.path.basename(a.logdir))

    # 快照
    have = [int(os.path.basename(p).split("_")[1]) for p in glob.glob(os.path.join(a.logdir, "weights_*"))]
    have = sorted(have)
    print("checkpoints available: %d (%s .. %s)" % (len(have), have[0] if have else None, have[-1] if have else None))
    last = have[-1] if have else None
    want = [i for i in SNAP_ITERS if i in have]
    if last is not None and last not in want:
        want.append(last)
    os.makedirs(a.snapshot_root, exist_ok=True)
    manifest = []
    import hashlib, shutil
    for i in want:
        dst = os.path.join(a.snapshot_root, "iter_%04d" % i)
        os.makedirs(dst, exist_ok=True)
        for pre in ("weights", "theta", "stats", "params"):
            src = os.path.join(a.logdir, "%s_%d" % (pre, i))
            if os.path.exists(src):
                shutil.copy2(src, os.path.join(dst, os.path.basename(src)))
        h = {}
        for fn in sorted(os.listdir(dst)):
            fp = os.path.join(dst, fn)
            hh = hashlib.sha256()
            with open(fp, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    hh.update(chunk)
            h[fn] = {"sha256": hh.hexdigest(), "bytes": os.path.getsize(fp)}
        manifest.append({"iter": i, "dir": dst, "files": h})
        print("snapshot iter_%04d (%d files)" % (i, len(h)))
    with open(os.path.join(a.snapshot_root, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    print("manifest ->", os.path.join(a.snapshot_root, "manifest.json"))


if __name__ == "__main__":
    main()
