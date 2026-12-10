# -*- coding: utf-8 -*-
"""按当前实际已有臂数出图：不要求臂齐，有几臂画几臂（并在图上注明）。"""
import subprocess, os, sys, json, io

HERE = r"D:/RCAIDE/research/fsaf_reproduction"
BENCH = r"D:/RCAIDE/research/fsaf_benchmark_extended"
PY = os.path.join(HERE, "env2", "Scripts", "python.exe")
OUT = os.path.join(HERE, "out")
FIGD = os.path.join(BENCH, "out", "fig")
ENV = dict(os.environ, MPLBACKEND="Agg",
           MPLCONFIGDIR=os.path.join(HERE, "_mplcfg"), PYTHONIOENCODING="utf-8")

CELLS = ["B%02d" % i for i in range(1, 14)]
MODES = ["extended", "equal_cost"]


def ok_of(p):
    try:
        return bool(json.load(io.open(p, encoding="utf-8")).get("ok"))
    except Exception:
        return False


def n_arms(code, mode):
    # 直接用 b2_plot 的命名规则统计
    import glob
    pre = ("b2x" if mode == "extended" else "b2e") + "_"
    d = os.path.join(OUT, "b2")
    n = 0
    for fn in os.listdir(d):
        if not fn.startswith(pre) or not fn.endswith(".json"):
            continue
        if fn.endswith("_paired.json") or "_summary" in fn:
            continue
        if ok_of(os.path.join(d, fn)):
            n += 1
    return n


def plot(mode, code):
    r = subprocess.run([PY, "-u", "b2_plot.py", "--mode", mode, "--cell", code],
                       cwd=BENCH, env=ENV, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    log = (r.stdout or "") + (r.stderr or "")
    loaded = ""
    for line in log.split("\n"):
        if "loaded=" in line:
            loaded = line.strip()
    return r.returncode, loaded, log


def main():
    results = []
    for mode in MODES:
        for code in CELLS:
            rc, loaded, log = plot(mode, code)
            png = os.path.join(FIGD, "%s_%s.png" % (code, mode))
            results.append((mode, code, rc, os.path.exists(png), loaded))
            print("[%s %s] rc=%d png=%s %s" % (mode, code, rc, "Y" if os.path.exists(png) else "N", loaded[:130]), flush=True)
    print()
    for m in MODES:
        c = sum(1 for r in results if r[0] == m and r[3])
        print("%s: %d/13 png" % (m, c))
    return 0


if __name__ == "__main__":
    sys.exit(main())
