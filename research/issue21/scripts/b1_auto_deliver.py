# -*- coding: utf-8 -*-
"""B1 auto-delivery watcher: for each of 13 cells, when all arms are ok,
run b1_plot, push 5 artifacts to the research branch, then mark done.
Writes .b1_all_done when all 13 cells are delivered."""
import os, io, json, time, glob, subprocess, sys

HERE = r"D:/RCAIDE/research/fsaf_reproduction"
BENCH = r"D:/RCAIDE/research/fsaf_benchmark_extended"
RESEARCH = r"D:/RCAIDE/research"
RES = os.path.join(HERE, "out", "b1")
FIG = os.path.join(BENCH, "out", "fig")
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
PUSHER = os.path.join(RESEARCH, "_push_issue21.py")

CELLS = [("B01","gp",0,7),("B02","gp",1,7),("B03","gp",2,7),("B04","gp",3,7),
         ("B05","gp",6,7),("B06","gp",7,7),("B07","gp",4,7),("B08","gp",5,7),
         ("B09","bb",0,8),("B10","bb",1,8),("B11","bb",2,8),("B12","bb",3,8),("B13","bb",4,8)]
GP_ARMS = ["FSAF","iclr2020_MetaBO","MetaBO-T","EI","PI","GP-UCB","MES"]
BB_ARMS = GP_ARMS + ["TAF-ME"]

def env():
    e = dict(os.environ)
    e["MPLCONFIGDIR"] = os.path.join(HERE, "_mplcfg")
    e["MPLBACKEND"] = "Agg"
    e["PYTHONIOENCODING"] = "utf-8"
    e["OMP_NUM_THREADS"] = "1"
    return e

def have(kind, idx, arms):
    got = []
    for a in arms:
        p = os.path.join(RES, "b1_%s_%d_%s.json" % (kind, idx, a))
        if not os.path.exists(p):
            continue
        try:
            if json.load(io.open(p, encoding="utf-8")).get("ok"):
                got.append(a)
        except Exception:
            pass
    return got

def run_plot(code):
    r = subprocess.run([PY, "-u", os.path.join(BENCH, "b1_plot.py"), "--cell", code],
                       cwd=BENCH, env=env(), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "")[-400:] + (r.stderr or "")[-400:]

def build_list(code):
    E = "research/issue21"
    items = []
    for src, dst in [
        (os.path.join(FIG, code + "_original.png"), E + "/figures/" + code + "_original.png"),
        (os.path.join(FIG, code + "_original.pdf"), E + "/figures/" + code + "_original.pdf"),
        (os.path.join(RES, code + "_summary.md"), E + "/tables/" + code + "_summary.md"),
        (os.path.join(RES, code + "_summary.csv"), E + "/tables/" + code + "_summary.csv"),
        (os.path.join(RES, code + "_paired.json"), E + "/data/" + code + "_paired.json")]:
        if not os.path.exists(src):
            continue
        rel = os.path.relpath(src, "D:/RCAIDE").replace(chr(92), "/")
        items.append([rel, dst])
    return items

def push(code):
    items = build_list(code)
    if not items:
        return 1, "no artifacts"
    lp = os.path.join(RESEARCH, "_push_auto_%s.json" % code)
    json.dump(items, io.open(lp, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    r = subprocess.run([PY, "-u", PUSHER, "push", lp], cwd=RESEARCH, env=env(),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "")[-500:]

print("[start] auto-delivery watcher", flush=True)
t0 = time.time()
MAXH = float(os.environ.get("B1WATCH_HOURS", "20"))
while True:
    allok = True
    for code, kind, idx, need in CELLS:
        mark = os.path.join(HERE, "out", ".b3_pushed_%s" % code)
        arms = GP_ARMS if kind == "gp" else BB_ARMS
        got = have(kind, idx, arms)
        if len(got) < need:
            allok = False
            continue
        png = os.path.join(FIG, code + "_original.png")
        if not os.path.exists(png):
            rc, tail = run_plot(code)
            print("[fig] %s rc=%d %s" % (code, rc, tail.replace(chr(10), " | ")[-200:]), flush=True)
            if rc != 0:
                allok = False
                continue
        if not os.path.exists(mark):
            rc, tail = push(code)
            print("[push] %s rc=%d %s" % (code, rc, tail.replace(chr(10), " | ")[-200:]), flush=True)
            if rc == 0:
                io.open(mark, "w", encoding="utf-8").write("ok " + time.strftime("%Y-%m-%d %H:%M:%S") + chr(10))
            else:
                allok = False
    if allok:
        print("[ALL DONE] 13/13 delivered", flush=True)
        io.open(os.path.join(HERE, "out", ".b1_all_done"), "w", encoding="utf-8").write("ok" + chr(10))
        break
    if (time.time() - t0) > MAXH * 3600:
        print("[timeout]", flush=True)
        break
    time.sleep(120)