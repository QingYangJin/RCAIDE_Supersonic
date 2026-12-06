# -*- coding: utf-8 -*-
"""A1 multi-seed sweep, PARALLEL version (one subprocess per seed).

Usage:
  ./env2/Scripts/python.exe a1_seed_sweep_par.py --iters 300 --seeds 1,2,3 --concurrency 3
Output:
  out/a1_seed_sweep_<iters>.json
"""
import argparse, json, os, re, shutil, subprocess, sys, time, hashlib, threading
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
RUNNER = os.path.join(HERE, "run_train_fsaf_parallel.py")
SNAP = os.path.join(HERE, "checkpoints")
LOGPAT = re.compile(r"Find logs, weights, and learning curve at (.+)")
_LOCK = threading.Lock()


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(logpath, tag, it):
    d = os.path.join(SNAP, tag)
    os.makedirs(d, exist_ok=True)
    man = {"tag": tag, "iter": it, "source_log": logpath, "files": {}}
    for kind in ("weights", "theta", "stats", "params"):
        src = os.path.join(logpath, "%s_%d" % (kind, it))
        if not os.path.exists(src):
            print("[warn] missing %s" % src, flush=True)
            continue
        dst = os.path.join(d, os.path.basename(src))
        shutil.copy2(src, dst)
        man["files"][os.path.basename(src)] = {
            "bytes": os.path.getsize(dst), "sha256": sha256(dst)}
    with open(os.path.join(d, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, indent=1, ensure_ascii=False)
    print("[snap] %s -> %s (%d files)" % (tag, d, len(man["files"])), flush=True)
    return man


def run_one(seed, iters, out_p, results):
    tag = "seed%d_%04d" % (seed, iters)
    env = dict(os.environ)
    env["FSAF_ITER"] = str(iters)
    env["FSAF_SEED"] = str(seed)
    env["MPLBACKEND"] = "Agg"
    env["MPLCONFIGDIR"] = os.path.join(HERE, "_mplcfg")
    env["PYTHONIOENCODING"] = "utf-8"
    env["FSAF_WLOG"] = os.path.join(HERE, "_parallel_worker_seed%d.log" % seed)
    logf = os.path.join(HERE, "_train_%s.log" % tag)
    t0 = time.time()
    rec = {"seed": seed, "iters": iters, "tag": tag, "log": logf, "ok": False}
    with open(logf, "wb") as fh:
        p = subprocess.Popen([PY, RUNNER], cwd=HERE, env=env,
                             stdout=fh, stderr=subprocess.STDOUT)
        rc = p.wait()
    rec["rc"] = rc
    rec["wall_s"] = round(time.time() - t0, 1)
    logpath = None
    try:
        txt = open(logf, encoding="utf-8", errors="replace").read()
        m = LOGPAT.search(txt)
        if m:
            logpath = m.group(1).strip()
        rec["p8"] = "[patch P8]" in txt
    except Exception as e:
        rec["parse_err"] = repr(e)
    rec["logpath"] = logpath
    if rc == 0 and logpath and os.path.isdir(logpath):
        rec["ok"] = True
        rec["manifest"] = snapshot(logpath, tag, iters - 1)
    else:
        rec["err"] = "rc=%s logpath=%s" % (rc, logpath)
    with _LOCK:
        results.append(rec)
        with open(out_p, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=1, ensure_ascii=False)
    print("[done] seed %d rc=%s wall=%.0fs ok=%s" % (seed, rc, rec["wall_s"], rec["ok"]), flush=True)
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iters", type=int, default=300)
    ap.add_argument("--seeds", default="1,2,3")
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    seeds = [int(s) for s in a.seeds.split(",") if s.strip()]
    out_p = a.out or os.path.join(HERE, "out", "a1_seed_sweep_%d.json" % a.iters)
    results = []
    if os.path.exists(out_p):
        try:
            results = json.load(open(out_p, encoding="utf-8"))
        except Exception:
            results = []
    done = {r["seed"] for r in results if r.get("ok") and r.get("iters") == a.iters}
    todo = [s for s in seeds if s not in done]
    print("[start] iters=%d todo=%s done=%s concurrency=%d"
          % (a.iters, todo, sorted(done), a.concurrency), flush=True)
    if not todo:
        print("[all] nothing to do", flush=True)
        return 0
    with ThreadPoolExecutor(max_workers=a.concurrency) as ex:
        futs = [ex.submit(run_one, s, a.iters, out_p, results) for s in todo]
        for f in futs:
            f.result()
    print("[all] %s" % json.dumps([{"seed": r["seed"], "ok": r["ok"]} for r in results],
                                  ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
