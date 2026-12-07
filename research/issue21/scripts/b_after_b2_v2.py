# -*- coding: utf-8 -*-
"""B2 完成后刷新全部 B 产物并生成最终回执草稿（v2：按 b2_pipeline2 标记）。"""
import os, sys, time, subprocess, io

HERE = r"D:/RCAIDE/research/fsaf_reproduction"
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
OUT = os.path.join(HERE, "out")
MARK_B2 = os.path.join(OUT, ".b2v2_done")
MARK = os.path.join(OUT, ".b_after_b2_done")

def env():
    e = dict(os.environ)
    e["MPLCONFIGDIR"] = os.path.join(HERE, "_mplcfg")
    e["MPLBACKEND"] = "Agg"
    e["PYTHONIOENCODING"] = "utf-8"
    e["OMP_NUM_THREADS"] = "1"
    return e

def run(args):
    print("[run]", " ".join(args), flush=True)
    r = subprocess.run([PY, "-u"] + args, cwd=HERE, env=env(),
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    txt = (r.stdout or b"").decode("utf-8", "replace")
    print(txt[-1200:], flush=True)
    print("[rc]", r.returncode, flush=True)
    return r.returncode

print("[start] waiting for", MARK_B2, flush=True)
t0 = time.time()
while not os.path.exists(MARK_B2):
    if time.time() - t0 > 30 * 3600:
        print("[timeout]", flush=True); sys.exit(2)
    time.sleep(180)
print("[hit] b2 v2 done, refreshing ...", flush=True)
time.sleep(20)
steps = [
    ["b1_paper_cmp.py"],
    ["b3_index.py"],
    ["b_status.py"],
    ["b3_traj_export.py"],
    ["b_deliver_index.py"],
    ["b2_budget.py"],
    ["b_report.py"],
]
rcs = []
for s in steps:
    rcs.append(run(s))
print("[all] rcs =", rcs, flush=True)
if all(r == 0 for r in rcs):
    io.open(MARK, "w", encoding="utf-8").write("ok %s" % time.strftime("%Y-%m-%d %H:%M:%S") + chr(10))
    print("[done] b_after_b2 v2", flush=True)
else:
    print("[warn] some steps failed", flush=True)