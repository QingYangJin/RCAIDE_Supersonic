# -*- coding: utf-8 -*-
"""B2 串行流水线 v2：与旧流水线共用清单，但按安全并发（GP 6 / BB 5）执行。
旧流水线（b2_pipeline.py）默认并发 10/8 会撑爆 31 GB 内存，故把四份清单改名，
使旧流水线全部 [skip] missing，由本脚本统一执行。
"""
import os, sys, time, json, io, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
OUT = os.path.join(HERE, "out")
EXT = os.path.dirname(HERE)
PLOT = os.path.join(EXT, "fsaf_benchmark_extended", "b2_plot.py")
ENV = dict(os.environ)
ENV["MPLBACKEND"] = "Agg"
ENV["MPLCONFIGDIR"] = "D:/RCAIDE/research/fsaf_reproduction/_mplcfg"
ENV["PYTHONIOENCODING"] = "utf-8"
ENV["OMP_NUM_THREADS"] = "1"
CELLS = ["B%02d" % i for i in range(1, 14)]

def log(m):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), m), flush=True)

def wait_b1(max_hours=24):
    mk = os.path.join(OUT, ".b1_all_done")
    t0 = time.time()
    while not os.path.exists(mk):
        if time.time() - t0 > max_hours * 3600:
            log("[warn] wait b1 timeout"); return False
        log("waiting for .b1_all_done ...")
        time.sleep(300)
    log("B1 done marker found"); return True

def run_jobs(jobs, conc, tag, max_hours=40):
    p = os.path.join(OUT, jobs)
    if not os.path.exists(p):
        log("[skip] missing %s" % jobs); return 1
    cmd = [PY, "-u", os.path.join(HERE, "a3_run_jobs.py"), "--jobs", p,
           "--concurrency", str(conc), "--retries", "2", "--max-hours", str(max_hours)]
    lg = os.path.join(HERE, "_b2r_%s.log" % tag)
    log("start batch %s (conc=%d) -> %s" % (tag, conc, lg))
    with io.open(lg, "w", encoding="utf-8") as f:
        rc = subprocess.call(cmd, cwd=HERE, env=ENV, stdout=f, stderr=subprocess.STDOUT)
    log("batch %s rc=%d" % (tag, rc))
    return rc

def make_figs(mode, tag):
    ok = 0
    for c in CELLS:
        rc = subprocess.call([PY, "-u", PLOT, "--mode", mode, "--cell", c],
                             cwd=os.path.dirname(PLOT), env=ENV,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if rc == 0:
            ok += 1
    log("[fig] mode=%s cells ok=%d/13 (tag=%s)" % (mode, ok, tag))
    return ok

def main():
    a = sys.argv[1:]
    cg = int(a[a.index("--conc-gp") + 1]) if "--conc-gp" in a else 6
    cb = int(a[a.index("--conc-bb") + 1]) if "--conc-bb" in a else 5
    if "--skip-wait" not in a:
        wait_b1()
    t0 = time.time()
    run_jobs("_b2r_x_gp.json", cg, "xgp")
    make_figs("extended", "xgp")
    run_jobs("_b2r_x_bb.json", cb, "xbb")
    make_figs("extended", "xbb")
    log("=== extended stage done, elapsed %.1f h ===" % ((time.time() - t0) / 3600))
    run_jobs("_b2r_e_gp.json", cg, "egp")
    make_figs("equal_cost", "egp")
    run_jobs("_b2r_e_bb.json", cb, "ebb")
    make_figs("equal_cost", "ebb")
    log("=== ALL B2 DONE elapsed %.1f h ===" % ((time.time() - t0) / 3600))
    io.open(os.path.join(OUT, ".b2_all_done"), "w").write(time.strftime("%Y-%m-%dT%H:%M:%S"))
    io.open(os.path.join(OUT, ".b2v2_done"), "w").write(time.strftime("%Y-%m-%dT%H:%M:%S"))

    return 0

if __name__ == "__main__":
    sys.exit(main())