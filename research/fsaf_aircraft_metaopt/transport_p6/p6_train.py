"""P6: independent v0.3 (8 tasks x 80 designs) TC-FSAF / FSAF-4 / FSAF-5 reference runner.

Reuses P4/P5 inner loop, SVGD direction, TD target and reward definitions.
The v0.3 pool is loaded ONLY from p6_data (fixed H001-032, G001-016, K001-032).
"""
import os
for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ[_k] = "1"
import argparse, copy, hashlib, json, math, time
from pathlib import Path
import numpy as np
import torch
from design import T, SEED, ROOT, read, values, verify, manifest, XB
from policy import Ensemble
from p4_train import inner_loop as _inner_loop, td, direction, encvec
from p5_train import state as state5, reward as reward5, one_task as _p5_one_task, rollout as _p5_rollout
from p6_data import load_pool, TASKS, DESIGN_IDS, EXPECTED_INDEX_SHA

HERE = Path(__file__).resolve().parent
DATA_VERSION = "p6-v0.3-8x80"
VARIANTS = {
    "tc": dict(features=5, latent=8, model="tc", label="TC-FSAF 5-feature + task encoder (8 latent)"),
    "fsaf4": dict(features=4, latent=0, model="fsaf", label="original FSAF 4-feature, no task encoder"),
    "fsaf5": dict(features=5, latent=0, model="fsaf", label="#29-style 5-feature unconditional (no encoder)"),
}


def sha_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def pool_audit():
    p = HERE / "validation" / "p6_data_audit.json"
    a = json.loads(p.read_text(encoding="utf-8"))
    if a["actual_index_sha"] != EXPECTED_INDEX_SHA or a["errors"]:
        raise ValueError("v0.3 pool audit is not clean")
    if a.get("n_requests") != 640 or a.get("n_feasible") != 438:
        raise ValueError("unexpected v0.3 pool totals")
    npz = HERE / "p6_v03_pool.npz"
    if sha_file(npz) != a.get("pool_npz_sha256"):
        raise ValueError("p6_v03_pool.npz changed since audit")
    return a


def rollout80(net, target, item, seed, steps, adapted=True):
    """v0.3 rollout: 80 candidates, seeded permutation, 32 initial + 16 support + 16 query."""
    task, raw, y, v = item
    n = len(raw)
    if n != 80:
        raise ValueError("v0.3 pool requires exactly 80 designs")
    features = net.features
    x = (raw - XB[:, 0]) / np.ptp(XB, axis=1)
    order = np.random.default_rng(seed).permutation(n).tolist()
    seen, pool = order[:32], order[32:]
    support, query = [], []
    current = state5(x, y, v, seen, pool, 64)
    if features == 4:
        current = current[:, :4].copy()
    fast = None
    while len(seen) < 64:
        if len(seen) == 48:
            fast = _inner_loop(net, target, support, task, steps) if adapted else net.theta.detach()
        a = 0 if fast is None else int(net.scores(current, task, fast).argmax())
        j = pool.pop(a)
        r = reward5(y, v, seen, j)
        seen.append(j)
        done = len(seen) == 64
        if done:
            nxt = np.zeros((1, features), dtype="float32")
        else:
            nxt = state5(x, y, v, seen, pool, 64)
            if features == 4:
                nxt = nxt[:, :4].copy()
        (support if fast is None else query).append((current, a, r, nxt, done))
        current = nxt
    return support, query, fast, seen


def one_task(net, target, item, seed, inner_steps):
    task, _, y, v = item
    support, query, fast, seen = rollout80(net, target, item, seed, inner_steps)
    chase = (net.theta - fast).square().sum() / net.particles
    q = td(net, target, fast, query, task)[0].mean()
    good = [i for i, j in enumerate(seen) if np.isfinite(y[j])]
    info = dict(seed=seed, charged=len(seen), unique=len(set(seen)), order=seen,
                first_feasible=good[0] + 1 if good else None, feasible=len(good),
                min_violation=float(v[seen].min()),
                best_kg=float(np.nanmin(y[seen])) if good else None,
                chaser=chase.detach().item(), query_td=q.detach().item())
    return chase + q, info


def cfg_for(variant, theta_path, data):
    v = VARIANTS[variant]
    return dict(mode="p6_v03_8x80", model=v["model"], variant=variant,
                features=v["features"], latent=v["latent"], pool="H001-032+G001-016+K001-032",
                source_sha=EXPECTED_INDEX_SHA, data_version=DATA_VERSION, seed=SEED, inner=5,
                tasks=list(data), init=sha_file(theta_path),
                tables=manifest(),
                files={f: sha_file(HERE / f) for f in
                       ["p6_train.py", "p6_data.py", "p6_eval.py", "p4_train.py", "p5_train.py",
                        "policy.py", "meta.py", "design.py"]})


def train_to(variant, theta_path, out, steps):
    """Train (or resume) to an absolute step count using the untouched P4 trainer."""
    from p4_train import train as p4train
    data = load_pool()
    cfg = cfg_for(variant, theta_path, data)
    v = VARIANTS[variant]
    net, target = p4train(data, cfg, out, steps, theta_path, task_fn=one_task,
                          features=v["features"])
    return net, target, cfg


def snapshot(out, step):
    """Copy latest.pt to an immutable per-step snapshot (bytes identical)."""
    src = Path(out) / "latest.pt"
    dst = Path(out) / ("snapshot_%04d.pt" % step)
    raw = src.read_bytes()
    if dst.exists() and dst.read_bytes() != raw:
        raise ValueError("snapshot exists with different content: " + str(dst))
    if not dst.exists():
        dst.write_bytes(raw)
    return dst, hashlib.sha256(raw).hexdigest()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--variant", choices=list(VARIANTS), required=True)
    p.add_argument("--theta710", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--steps", type=int, required=True)
    p.add_argument("--snapshot", action="store_true")
    a = p.parse_args()
    verify()
    if a.steps < 1:
        p.error("positive steps required")
    pool_audit()
    t0 = time.perf_counter()
    net, target, cfg = train_to(a.variant, a.theta710, a.output, a.steps)
    snap = None
    if a.snapshot:
        dst, h = snapshot(a.output, a.steps)
        snap = dict(path=str(dst), sha256=h)
    print(json.dumps(dict(variant=a.variant, steps=a.steps, seconds=time.perf_counter() - t0,
                          snapshot=snap), ensure_ascii=False))
