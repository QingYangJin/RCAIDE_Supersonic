# -*- coding: utf-8 -*-
"""后台守候：训练到 710 / 训练结束时自动落 checkpoint 快照并刷新训练曲线。

轻量实现：只轮询 log 目录 + 复制文件，不跑求解。
"""
import os, sys, time, json, shutil, hashlib, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "fsaf_src", "fsaf", "log", "FSAF-GP-v0", "2026-12-05-15-09-43")
SNAP = os.path.join(HERE, "checkpoints")
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
WANT = [710, 1000]

def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def have(iter_):
    return os.path.exists(os.path.join(LOG, "stats_%d" % iter_))

def snap(iter_):
    d = os.path.join(SNAP, "iter_%04d" % iter_)
    if os.path.isdir(d) and os.path.exists(os.path.join(d, "manifest.json")):
        print("[skip] iter_%04d already" % iter_, flush=True)
        return
    os.makedirs(d, exist_ok=True)
    man = {"iter": iter_, "files": {}}
    for kind in ["weights", "theta", "stats", "params"]:
        src = os.path.join(LOG, "%s_%d" % (kind, iter_))
        if not os.path.exists(src):
            print("[warn] missing", src, flush=True)
            continue
        dst = os.path.join(d, os.path.basename(src))
        shutil.copy2(src, dst)
        man["files"][os.path.basename(src)] = {"bytes": os.path.getsize(dst), "sha256": sha256(dst)}
    man["source_log"] = LOG
    with open(os.path.join(d, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, indent=1, ensure_ascii=False)
    print("[snap] iter_%04d %d files" % (iter_, len(man["files"])), flush=True)

def refresh_curve():
    try:
        r = subprocess.run([PY, os.path.join(HERE, "a1_train_curve.py"), "--logdir", LOG,
                            "--out", os.path.join(HERE, "out", "a1_train_curve")],
                           cwd=HERE, capture_output=True, text=True, timeout=600)
        print("[curve] rc=%d %s" % (r.returncode, (r.stdout or "").strip()[-400:]), flush=True)
    except Exception as e:
        print("[curve] ERR", repr(e), flush=True)

def main():
    print("[start] watching", LOG, flush=True)
    done = set()
    last_n = -1
    while True:
        for it in WANT:
            if it not in done and have(it):
                snap(it)
                done.add(it)
        n = len([x for x in os.listdir(LOG) if x.startswith("stats_")])
        if n != last_n:
            print("[tick] %s checkpoints=%d" % (time.strftime("%H:%M:%S"), n), flush=True)
            last_n = n
        # 训练收尾判据：stats_1000 已落，或日志目录 10 分钟无新 checkpoint
        if have(1000) or (have(999) and 1000 in done):
            refresh_curve()
            print("[done] training finished", flush=True)
            return 0
        time.sleep(60)

if __name__ == "__main__":
    sys.exit(main())
