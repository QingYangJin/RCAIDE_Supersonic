# -*- coding: utf-8 -*-
"""汇总三个评测 JSON 为报告用表格（markdown / csv）。"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))

def load(n):
    return json.load(open(os.path.join(HERE, "out", n), encoding="utf-8"))

def fmt(v):
    return "%.4f" % (v * 100) if v is not None else "NA"

def gps_table(d, steps=(25, 50, 75, 100)):
    rows = []
    cells = {}
    for r in d["results"]:
        key = (r["idx"], r["dim"], r["kernel"], tuple(r["periods"]))
        cells.setdefault(key, {})[r["af"]] = r
    order = sorted(cells.keys())
    afs = ["FSAF", "EI", "PI", "GP-UCB", "MES"]
    for key in order:
        idx, dim, kernel, periods = key
        name = "%dD %s" % (dim, kernel)
        if kernel == "SM":
            name = "%dD SM%s" % (dim, list(periods))
        for step in steps:
            line = [name, str(step)]
            for af in afs:
                r = cells[key].get(af)
                line.append(fmt(r["q50_by_step"].get(str(step))) if r else "NA")
            rows.append(line)
    return rows

def bb_table(d):
    rows = []
    cells = {}
    for r in d["results"]:
        cells.setdefault((r["f_type"], r["dim"]), {})[r["af"]] = r
    afs = ["FSAF", "EI", "PI", "GP-UCB", "MES"]
    for key in sorted(cells.keys()):
        f_type, dim = key
        line = ["%s %dD" % (f_type, dim)]
        for af in afs:
            r = cells[key].get(af)
            if r is None:
                line.append("NA")
            else:
                line.append("%s (%s/%s)" % (fmt(r["final_regret_median"]), fmt(r["final_regret_q25"]), fmt(r["final_regret_q75"])))
        rows.append(line)
    return rows

if __name__ == "__main__":
    g3 = load("eval_iter20_gps3D.json")
    g5 = load("eval_iter20_gps5D.json")
    g5s = load("eval_iter20_gps5Dsm.json")
    g5["results"] = g5["results"] + g5s["results"]
    bb = load("eval_iter20_bb5.json")
    hdr = ["case", "step", "FSAF", "EI", "PI", "GP-UCB", "MES"]
    print("### GP 3D (T=50, eps=20, best_iter=20) x100")
    print("| " + " | ".join(hdr) + " |")
    print("|" + "---|" * len(hdr))
    for row in gps_table(g3, steps=(25, 50)):
        print("| " + " | ".join(row) + " |")
    print()
    print("### GP 5D (T=100, eps=10, best_iter=20) x100")
    print("| " + " | ".join(hdr) + " |")
    print("|" + "---|" * len(hdr))
    for row in gps_table(g5, steps=(50, 100)):
        print("| " + " | ".join(row) + " |")
    print()
    print("### blackbox 2D/7D/10D (T=%s, eps=%s) x100 median(q25/q75)" % (bb.get("T"), bb.get("n_episodes")))
    hdr2 = ["case", "FSAF", "EI", "PI", "GP-UCB", "MES"]
    print("| " + " | ".join(hdr2) + " |")
    print("|" + "---|" * len(hdr2))
    for row in bb_table(bb):
        print("| " + " | ".join(row) + " |")
    print()
    print("bb n_results=", len(bb["results"]), "elapsed=", bb.get("elapsed_s"))
