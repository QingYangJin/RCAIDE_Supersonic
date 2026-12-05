# -*- coding: utf-8 -*-
"""1000 轮档守候器（v1）：等 weights_1000 四件套齐 + 710 全流程收敛后，
串行跑 ①a3_adapt_all.py --best-iter 1000 --suffix _b1000 ②a3_run_jobs.py 1000 清单 ③refresh_all.py。
心跳写 _a3watch1000.log（仅状态变化时写）。"""
import io, json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
LOG = os.path.join(HERE, "fsaf_src", "fsaf", "log", "FSAF-GP-v0", "2026-12-05-15-09-43")
HB = os.path.join(HERE, "_a3watch1000.log")
LOCK = os.path.join(HERE, "out", ".a3watch1000.lock")
MARK = os.path.join(HERE, "out", ".fsaf1000_done")
JOBS = os.path.join(HERE, "out", "_a3jobs_fsaf1000_adapt_all.json")
ENV = dict(os.environ)
ENV["MPLBACKEND"] = "Agg"
ENV["MPLCONFIGDIR"] = os.path.join(HERE, "_mplcfg")
ENV["PYTHONIOENCODING"] = "utf-8"


def hb(msg):
    line = "[hb1000] %s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    with io.open(HB, "a", encoding="utf-8") as f:
        f.write(line)
    print(line.strip(), flush=True)


def have(it):
    return all(os.path.exists(os.path.join(LOG, "%s_%d" % (k, it)))
               for k in ("stats", "weights", "theta", "params"))


def n_done_710():
    try:
        jobs = json.load(io.open(JOBS.replace("fsaf1000", "fsaf710"), encoding="utf-8"))
    except Exception:
        return 0, 0
    n = 0
    for j in jobs:
        p = os.path.join(HERE, j["out"]) if not os.path.isabs(j["out"]) else j["out"]
        if os.path.exists(p):
            try:
                if json.load(io.open(p, encoding="utf-8")).get("ok"):
                    n += 1
            except Exception:
                pass
    return n, len(jobs)


def run(cmd, logname):
    lp = os.path.join(HERE, logname)
    hb("run %s > %s" % (os.path.basename(cmd[1]), logname))
    with io.open(lp, "a", encoding="utf-8") as f:
        f.write("\n===== %s %s =====\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), cmd))
        rc = subprocess.call(cmd, cwd=HERE, env=ENV, stdout=f, stderr=subprocess.STDOUT)
    hb("rc=%d %s" % (rc, os.path.basename(cmd[1])))
    return rc


def main():
    os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        print("[hb1000] another instance holds %s, exit" % LOCK, flush=True)
        return 0
    if os.path.exists(MARK):
        hb("marker exists, exit")
        return 0
    hb("start pid=%d" % os.getpid())
    last = None
    while True:
        try:
            fn = sorted(os.listdir(LOG))
            its = [int(x.split("_")[1]) for x in fn if x.startswith("stats_")]
            mx = max(its) if its else 0
        except Exception:
            mx = 0
        d, n = n_done_710()
        st = "max_stat=%d a710=%d/%d w1000=%s" % (mx, d, n, have(1000))
        if st != last:
            hb(st)
            last = st
        if have(1000) and n > 0 and d >= n:
            hb("conditions met -> adapt b1000")
            break
        time.sleep(60)
    time.sleep(60)
    run([PY, os.path.join(HERE, "a3_adapt_all.py"), "--model", "2026-12-05-15-09-43",
         "--best-iter", "1000", "--shot-step", "5", "--kinds", "gp,bb",
         "--suffix", "_b1000"], "_a3adapt1000.log")
    run([PY, os.path.join(HERE, "a3_run_jobs.py"), "--jobs", JOBS, "--concurrency", "3",
         "--retries", "1", "--max-hours", "6"], "_a3fsaf1000_eval.log")
    run([PY, os.path.join(HERE, "refresh_all.py")], "_a3refresh1000.log")
    with io.open(MARK, "w", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S"))
    hb("DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
