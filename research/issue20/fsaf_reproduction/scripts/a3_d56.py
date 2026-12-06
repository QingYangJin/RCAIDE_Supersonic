# -*- coding: utf-8 -*-
"""D5/D6 严格等预算对照：在 T=350 预算下重跑经典 AF，与 FSAF(250 适配 + 100 评测 = 350) 同预算比较。

口径说明：
  - 用 raw（上游原指标 simple regret，可负）做主对照 —— raw 的定义与 T 无关，跨 T 可比。
  - author（R_best 平移）依赖同 episode 全臂 final 最小值，跨 T 不可比，仅作列内参考。
  - 等预算的「总评价次数」：FSAF = 250（5-shot x 50 步适配）+ 100（评测）= 350；
    经典 AF = T（评测步数，无适配阶段）。
输出 out/a3_tab_d56.md / .json
"""
import os, json, glob

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "out", "a3res")
CELLS = [("RBF_3D", 2), ("SM0306_5D", 5)]
CLASSIC = ["EI", "PI", "GP-UCB"]
FNAME = {"GP-UCB": "GPUCB", "TAF-ME": "TAFME"}
ADAPT_EVALS = 250


def pct(arr, q):
    a = sorted(arr)
    n = len(a)
    if n == 0:
        return None
    if n == 1:
        return a[0]
    pos = (n - 1) * q / 100.0
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return a[lo] + (a[hi] - a[lo]) * (pos - lo)


def load(name):
    p = os.path.join(RES, name)
    if not os.path.exists(p):
        return None
    try:
        d = json.load(open(p, encoding="utf-8"))
    except Exception:
        return None
    return d if d.get("ok") else None


def main():
    md = ["# D5/D6 严格等预算对照（T=350）", "",
          "FSAF 的评测前要做 5-shot 适配（5 x 50 = %d 次函数评价），因此其「总评价次数」= 250 + 100 = 350。" % ADAPT_EVALS,
           "本表在 T=350 预算下重跑经典 AF（无适配阶段，评测即全部成本），使两者总评价次数对齐。",
           "",
           "主对照用 **raw**（上游原指标，定义与 T 无关，跨 T 可比）；author 口径的 R_best 平移依赖同 episode 全臂",
           "final 最小值，跨 T 不可比，仅在列内作参考。数值 x100，越小越好。", ""]
    js = {}
    for cname, idx in CELLS:
        md.append("## %s" % cname)
        md.append("")
        md.append("| 预算设置 | 总评价次数 | EI p50 | PI p50 | GP-UCB p50 | FSAF p50（raw） |")
        md.append("|---|---|---|---|---|---|")
        rec = {"idx": idx, "rows": {}}
        # T=100 基准行
        row = {"T": 100, "total": 100, "vals": {}}
        for af in CLASSIC:
            d = load("a3_gp_%d_%s_li0.json" % (idx, FNAME.get(af, af)))
            row["vals"][af] = (pct([t[-1] for t in d["trajectories"]], 50) * 100) if d else None
        f = load("a3_gp_%d_FSAF_adapt_li5.json" % idx) or load("a3_gp_%d_FSAF_adapt_li0.json" % idx)
        fraw = (pct([t[-1] for t in f["trajectories"]], 50) * 100) if f else None
        md.append("| T=100（论文协议） | 100 | %s | %s | %s | %s（+250 适配 = 350） |" % (
            *["%.2f" % row["vals"][af] if row["vals"][af] is not None else "-" for af in CLASSIC],
            "%.2f" % fraw if fraw is not None else "-"))
        rec["rows"]["T100"] = {"vals": row["vals"], "fsaf": fraw}
        # T=200 中间点（只有 EI）
        d200 = load("a3_d56_gp%d_EI_T200.json" % idx)
        v200 = (pct([t[-1] for t in d200["trajectories"]], 50) * 100) if d200 else None
        md.append("| T=200（中间点，仅 EI） | 200 | %s | - | - | - |" % ("%.2f" % v200 if v200 is not None else "-"))
        rec["rows"]["T200"] = {"EI": v200}
        # T=350 等预算行
        vals350 = {}
        for af in CLASSIC:
            d = load("a3_d56_gp%d_%s_T350.json" % (idx, af))
            vals350[af] = (pct([t[-1] for t in d["trajectories"]], 50) * 100) if d else None
        md.append("| T=350（等预算） | 350 | %s | %s | %s | %s |" % (
            *["%.2f" % vals350[af] if vals350[af] is not None else "-" for af in CLASSIC],
            "%.2f（同 350，不重复）" % fraw if fraw is not None else "-"))
        rec["rows"]["T350"] = {"vals": vals350}
        md.append("")
        js[cname] = rec
    open(os.path.join(HERE, "out", "a3_tab_d56.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    json.dump(js, open(os.path.join(HERE, "out", "a3_tab_d56.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("\n".join(md))


if __name__ == "__main__":
    main()