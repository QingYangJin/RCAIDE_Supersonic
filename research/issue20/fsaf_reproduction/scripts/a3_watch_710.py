# -*- coding: utf-8 -*-
"""守候 stats_710/weights_710：出现后自动完成 FSAF 的完整论文口径评测。

流程（严格串行，避免抢核）：
  1) a3_adapt_all.py --kinds gp,bb  → 13 格 × 5-shot metaAdapt（约 20-30 min 串行）
  2) a3_run_jobs.py --jobs _a3jobs_fsaf710_adapt_all.json --concurrency 3
     （GP 8 格 × li{0,5} = 16 + 黑盒 5 函数 × li{0..5} = 30，共 46 个）

说明：li=0 走适配目录里的 weights_710/theta_710，与「零适配」完全等价，故不另跑零适配批。
"""
import os, sys, time, json, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "fsaf_src", "fsaf", "log", "FSAF-GP-v0", "2026-12-05-15-09-43")
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
MARK = os.path.join(HERE, "out", ".fsaf710_adapt_launched")
BEST = 710


def have(it):
    return os.path.exists(os.path.join(LOG, "stats_%d" % it)) and \
        os.path.exists(os.path.join(LOG, "weights_%d" % it)) and \
        os.path.exists(os.path.join(LOG, "theta_%d" % it)) and \
        os.path.exists(os.path.join(LOG, "params_%d" % it))


def run(cmd, logf):
    lf = open(os.path.join(HERE, logf), "a", encoding="utf-8", errors="replace")
    lf.write("\n=== %s | %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), " ".join(cmd[1:])))
    lf.flush()
    p = subprocess.Popen(cmd, cwd=HERE, stdout=lf, stderr=subprocess.STDOUT, env=env)
    print("[launch] %s pid=%d" % (logf, p.pid), flush=True)
    p.wait()
    lf.close()
    print("[finish] %s rc=%s at %s" % (logf, p.returncode, time.strftime("%H:%M:%S")), flush=True)
    return p.returncode


env = dict(os.environ)
env["MPLCONFIGDIR"] = os.path.join(HERE, "_mplcfg")
env["MPLBACKEND"] = "Agg"
env["PYTHONIOENCODING"] = "utf-8"


def main():
    print("[start] waiting for weights/theta/stats/params_%d in %s" % (BEST, LOG), flush=True)
    while not have(BEST):
        time.sleep(60)
    print("[hit] %d detected at %s" % (BEST, time.strftime("%Y-%m-%d %H:%M:%S")), flush=True)
    if os.path.exists(MARK):
        print("[skip] already launched", flush=True)
        return 0
    with open(MARK, "w", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S"))

    # 1) 适配层
    rc1 = run([PY, os.path.join(HERE, "a3_adapt_all.py"), "--kinds", "gp,bb",
               "--best-iter", str(BEST), "--shot-step", "5"], "_a3adapt.log")
    print("[step1] adapt rc=%s" % rc1, flush=True)

    # 2) 适配后评测（46 个）
    jf = os.path.join(HERE, "out", "_a3jobs_fsaf710_adapt_all.json")
    rc2 = run([PY, os.path.join(HERE, "a3_run_jobs.py"), "--jobs", jf,
               "--concurrency", "3", "--retries", "1", "--max-hours", "8"],
              "_a3fsaf710_adapt_eval.log")
    print("[done] adapt=%s eval=%s" % (rc1, rc2), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
