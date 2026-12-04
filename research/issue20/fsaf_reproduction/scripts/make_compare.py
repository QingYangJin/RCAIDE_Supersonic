# -*- coding: utf-8 -*-
"""生成论文参考值 vs 复现值 对账表（x100）。"""
import json, os
HERE = os.path.dirname(os.path.abspath(__file__))
def load(n): return json.load(open(os.path.join(HERE,"out",n),encoding="utf-8"))

# 论文 Table 2 50% 分位（x100），(dim,kernel,periods) -> af -> (step_lo, step_hi)
PAPER = {
 ("SM",(0.2,0.4,0.8),3): {"FSAF":(7.80,0.91),"EI":(4.57,1.22),"PI":(10.34,8.16),"GP-UCB":(23.83,20.70),"MES":(14.97,8.18)},
 ("SM",(0.3,0.6,0.9),3): {"FSAF":(3.28,0.12),"EI":(2.60,1.20),"PI":(8.76,6.65),"GP-UCB":(20.46,16.71),"MES":(10.69,6.42)},
 ("RBF",None,3): {"FSAF":(0.00,0.00),"EI":(0.00,0.00),"PI":(4.59,3.76),"GP-UCB":(0.00,0.00),"MES":(0.37,0.29)},
 ("Matern32",None,3): {"FSAF":(0.25,0.03),"EI":(0.36,0.00),"PI":(7.26,5.70),"GP-UCB":(13.20,5.11),"MES":(3.05,0.88)},
 ("SM",(0.2,0.4,0.8),5): {"FSAF":(46.04,12.03),"EI":(38.09,10.12),"PI":(46.90,18.52),"GP-UCB":(54.77,37.94),"MES":(42.62,19.73)},
 ("SM",(0.3,0.6,0.9),5): {"FSAF":(25.44,10.08),"EI":(27.56,8.42),"PI":(26.81,9.55),"GP-UCB":(37.17,24.71),"MES":(37.91,21.55)},
 ("RBF",None,5): {"FSAF":(0.31,0.00),"EI":(0.10,0.00),"PI":(9.76,8.80),"GP-UCB":(24.31,2.06),"MES":(4.17,3.43)},
 ("Matern32",None,5): {"FSAF":(15.40,7.47),"EI":(8.68,0.00),"PI":(17.61,9.13),"GP-UCB":(64.86,39.35),"MES":(21.72,15.95)},
}
AFS = ["FSAF","EI","PI","GP-UCB","MES"]
def label(k):
    kern, per, dim = k
    if kern=="SM": return "%dD SM%s" % (dim, list(per))
    return "%dD %s" % (dim, kern)

# 复现
g3 = load("eval_iter20_gps3D.json")
g5 = load("eval_iter20_gps5D.json"); g5s = load("eval_iter20_gps5Dsm.json")
g5["results"] = g5["results"] + g5["results".replace("results","results")]
g5["results"] = load("eval_iter20_gps5D.json")["results"] + g5s["results"]
cells = {}
for d in (g3, g5):
    for r in d["results"]:
        per = tuple(r["periods"])
        if per == (None,): per = None
        key = (r["kernel"], per, r["dim"])
        cells.setdefault(key, {})[r["af"]] = r

print("| 测试函数 | AF | 论文 step1 | 复现 step1 | 论文 step2 | 复现 step2 | 论文最优 | 复现最优 |")
print("|---|---|---|---|---|---|---|---|")
summary = {"paper_first":{a:0 for a in AFS}, "repro_first":{a:0 for a in AFS}, "n":0}
for k in sorted(PAPER.keys(), key=lambda x:(x[2],x[0],str(x[1]))):
    pp = PAPER[k]; cc = cells.get(k,{})
    lab = label(k)
    lo = 25 if k[2]==3 else 50
    hi = 50 if k[2]==3 else 100
    best_p = min(AFS, key=lambda a: pp[a][1] if False else min(pp[a]))
    best_r = min([a for a in AFS if a in cc], key=lambda a: cc[a]["q50_by_step"].get(str(hi), 1e9))
    # 论文最优按 step2（后一档）
    best_p = min(AFS, key=lambda a: pp[a][1])
    summary["paper_first"][best_p]+=1
    summary["repro_first"][best_r]+=1
    summary["n"]+=1
    for a in AFS:
        p1,p2 = pp[a]
        r = cc.get(a)
        r1 = round(r["q50_by_step"].get(str(lo),float('nan'))*100,2) if r else None
        r2 = round(r["q50_by_step"].get(str(hi),float('nan'))*100,2) if r else None
        print("| %s | %s | %.2f | %s | %.2f | %s | %s | %s |" % (
            lab if a=="FSAF" else "", a, p1, ("%.2f"%r1) if r1 is not None else "NA",
            p2, ("%.2f"%r2) if r2 is not None else "NA",
            ("★"+best_p) if a==best_p else "", ("★"+best_r) if a==best_r else ""))
print()
print("paper_first:", summary["paper_first"])
print("repro_first:", summary["repro_first"])