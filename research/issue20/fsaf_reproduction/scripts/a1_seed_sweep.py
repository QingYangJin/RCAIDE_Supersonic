# -*- coding: utf-8 -*-
"""A1 多 seed 复验调度器：串行跑若干独立训练 seed，落 checkpoint 快照并汇总。

用法:
  ./env2/Scripts/python.exe a1_seed_sweep.py --iters 300 --seeds 1,2,3 [--dry-run]

设计:
  - 每次调用 {env2 python} run_train_fsaf_parallel.py，环境变量 FSAF_ITER / FSAF_SEED。
  - run_train_fsaf_parallel.py 的 P8 补丁同时偏移 DQN.params["seed"]（策略/元参数 RNG）
    与 env_seeds（各 worker 环境 RNG），二者必须一起变，见 A0 报告 5.1 与 A1 报告 P8。
  - 训练日志目录由 train_fsaf.py:121 用 datetime.now() 生成，脚本从 stdout 的
    "Find logs, weights, and learning curve at <path>" 行解析后落盘登记。
  - 每个 seed 完成后把 weights/theta/stats/params_<T-1> 复制到 checkpoints/seed<N>_<iter>/，
    并算 sha256，写 manifest。
"""
import argparse, json, os, re, shutil, subprocess, sys, time, hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
RUNNER = os.path.join(HERE, "run_train_fsaf_parallel.py")
SNAP = os.path.join(HERE, "checkpoints")
OUT = os.path.join(HERE, "out", "a1_seed_sweep.json")
LOGPAT = re.compile(r"Find logs, weights, and learning curve at (.+)")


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iters", type=int, default=300)
    ap.add_argument("--seeds", default="1,2,3")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    seeds = [int(s) for s in a.seeds.split(",") if s.strip()]

    env = dict(os.environ)
    env["FSAF_ITER"] = str(a.iters)
    env["MPLBACKEND"] = "Agg"
    env["MPLCONFIGDIR"] = os.path.join(HERE, "_mplcfg")
    env["PYTHONIOENCODING"] = "utf-8"

    results = []
    if os.path.exists(OUT):
        try:
            results = json.load(open(OUT, encoding="utf-8"))
        except Exception:
            results = []
    done_seeds = {r["seed"] for r in results if r.get("ok") and r.get("iters") == a.iters}
    print("[start] iters=%d seeds=%s already_done=%s" % (a.iters, seeds, sorted(done_seeds)), flush=True)

    for sd in seeds:
        if sd in done_seeds:
            print("[skip] seed %d already done" % sd, flush=True)
            continue
        tag = "seed%d_%04d" % (sd, a.iters)
        if a.dry_run:
            print("[dry] would run seed %d iters %d -> %s" % (sd, a.iters, tag), flush=True)
            continue
        env["FSAF_SEED"] = str(sd)
        logf = os.path.join(HERE, "_train_%s.log" % tag)
        t0 = time.time()
        rec = {"seed": sd, "iters": a.iters, "tag": tag, "log": logf, "ok": False}
        with open(logf, "wb") as fh:
            p = subprocess.Popen([PY, RUNNER], cwd=HERE, env=env,
                                 stdout=fh, stderr=subprocess.STDOUT)
            rc = p.wait()
        wall = time.time() - t0
        rec["rc"] = rc
        rec["wall_s"] = round(wall, 1)
        # 解析日志目录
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
            rec["manifest"] = snapshot(logpath, tag, a.iters - 1)  # n_iters 0..iters-1，末轮编号 iters-1
        else:
            rec["err"] = "rc=%s logpath=%s" % (rc, logpath)
        results.append(rec)
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=1, ensure_ascii=False)
        print("[done] seed %d rc=%s wall=%.0fs ok=%s" % (sd, rc, wall, rec["ok"]), flush=True)

    print("[all] %s" % json.dumps([{"seed": r["seed"], "ok": r["ok"]} for r in results],
                                  ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
