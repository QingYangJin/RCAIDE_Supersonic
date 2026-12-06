# -*- coding: utf-8 -*-
"""A3 论文断言核对：把论文正文（:500-528 GP/黑盒段、:1104-1128 Appendix D）的定性断言
逐条对账成可核验的表格，供 report_h2_A3.md 引用。

产物：out/a3_claims.md + out/a3_claims.json
"""
import os, json, glob

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "out", "a3res")
OUT = os.path.join(HERE, "out")

AFS = ["FSAF", "iclr2020_MetaBO", "MetaBO-T", "TAF-ME", "EI", "PI", "GP-UCB", "MES"]
AF_LABEL = {"iclr2020_MetaBO": "MetaBO"}
BB_CELLS = [("STYBLINSKI_TANG_2D", 0, "smooth"), ("egg_2D", 1, "many_local"),
            ("ackley_2D", 2, "many_local"), ("DIXON_PRICE_7D", 3, "valley"),
            ("POWELL_10D", 4, "smooth")]
GP_CELLS = [("Matern32_3D", 0), ("Matern32_5D", 1), ("RBF_3D", 2), ("RBF_5D", 3),
            ("SM0306_3D", 4), ("SM0306_5D", 5), ("SM0204_3D", 6), ("SM0204_5D", 7)]


def load():
    out = {}
    for p in glob.glob(os.path.join(RES, "*.json")):
        if os.path.basename(p).startswith("a3b1000_") or os.path.basename(p).startswith("a3_d56_"):
            continue
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        if not d.get("ok"):
            continue
        key = (d["kind"], d["idx"], d["af"])
        prev = out.get(key)
        if prev is None:
            out[key] = d
            continue

        def rank(x):
            if x.get("af") == "FSAF":
                # 论文 Figure 2 / 7 的 FSAF 是 5-shot 适配结果（li=5 -> theta_4），
                # li=0（weights_best 未适配）只作对照，排在所有 li>0 之后。
                li = int(x.get("li") or 0)
                return (0 if li > 0 else 1, -li, -(x.get("load_iter") or 0))
            li = x.get("load_iter") or 0
            return (0 if li in (710, 1200, 0) else 1, -(x.get("load_iter") or 0))

        if rank(d) < rank(prev):
            out[key] = d
    return out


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


BASE_ARMS = ["FSAF", "iclr2020_MetaBO", "MetaBO-T", "EI", "PI", "GP-UCB", "MES"]


def author_fix(trajs, base=None):
    """R_best 只由论文中的六个臂决定（额外基线 TAF-ME 只受同一平移、不参与 min）。

    重要：R_best 平移在同一 episode 内对所有臂相同（逐 episode 相对排名不变），
    但不同 episode 的平移量不同，因此跨 episode 聚合出的 p50 会变；
    所以 R_best 的臂集必须与论文口径一致，否则额外基线会污染分位数。
    """
    if not trajs:
        return {}, []
    base = [af for af in (base or BASE_ARMS) if af in trajs]
    if not base:
        base = list(trajs.keys())
    nmax = max(len(v) for v in trajs.values())
    Rb = []
    for i in range(nmax):
        fins = [trajs[af][i][-1] for af in base if len(trajs[af]) > i]
        if not fins:
            fins = [v[i][-1] for v in trajs.values() if len(v) > i]
        Rb.append(min(fins) if fins else 0.0)
    out = {}
    for af, ts in trajs.items():
        fixed = []
        for i, t in enumerate(ts):
            rb = Rb[i] if i < len(Rb) else 0.0
            sh = -rb if rb < 0 else 0.0
            fixed.append([x + sh for x in t])
        out[af] = fixed
    return out, Rb


def cell_trajs(res, kind, idx):
    d = {}
    for af in AFS:
        r = res.get((kind, idx, af))
        if r and r.get("trajectories"):
            d[af] = [list(t) for t in r["trajectories"]]
    return d


def rank_at(fixed, step):
    rows = []
    for af, ts in fixed.items():
        vals = [t[step - 1] for t in ts if len(t) >= step]
        if len(vals) < 20:
            continue
        rows.append((af, pct(vals, 50)))
    rows.sort(key=lambda x: x[1])
    return rows


def main():
    res = load()
    md = ["# A3 论文断言核对", "",
          "口径：author（R_best 同 episode 全臂共享偏移，论文 Table 2 / Figure 2 口径），p50，x100。",
          "排名只统计轨迹数 >=20 的臂；FSAF 优先取 5-shot 适配结果（论文口径）。", ""]
    js = {}

    md.append("## C1/C2/C3 黑盒五函数（T=80，step 80 的 p50）")
    md.append("")
    md.append("| 函数 | 类型 | 排名（好→差，p50@80 x100） | 最优 AF | FSAF 名次/臂数 |")
    md.append("|---|---|---|---|---|")
    for cname, idx, typ in BB_CELLS:
        tr = cell_trajs(res, "bb", idx)
        if not tr:
            md.append("| %s | %s | 无数据 | - | - |" % (cname, typ))
            continue
        fx, _ = author_fix(tr)
        rows = rank_at(fx, 80)
        if not rows:
            md.append("| %s | %s | 无数据 | - | - |" % (cname, typ))
            continue
        desc = " > ".join("%s(%.2f)" % (AF_LABEL.get(a, a), v * 100) for a, v in rows)
        best = AF_LABEL.get(rows[0][0], rows[0][0])
        fs = [i for i, (a, v) in enumerate(rows) if a == "FSAF"]
        fsr = ("%d/%d" % (fs[0] + 1, len(rows))) if fs else "-"
        md.append("| %s | %s | %s | %s | %s |" % (cname, typ, desc, best, fsr))
        js["bb:%s" % cname] = {"type": typ, "rank": [[a, v] for a, v in rows],
                               "best": rows[0][0], "fsaf_rank": (fs[0] + 1) if fs else None,
                               "n_arms": len(rows)}
    md.append("")

    md.append("## C4/C5 GP 八格（T=100，3D step 50 / 5D step 100 的 p50）")
    md.append("")
    md.append("| 格 | 排名（好→差，p50 x100） | 最优 AF | FSAF 名次/臂数 |")
    md.append("|---|---|---|---|")
    for cname, idx in GP_CELLS:
        tr = cell_trajs(res, "gp", idx)
        if not tr:
            md.append("| %s | 无数据 | - | - |" % cname)
            continue
        fx, _ = author_fix(tr)
        step = 50 if cname.endswith("_3D") else 100
        rows = rank_at(fx, step)
        if not rows:
            md.append("| %s | 无数据 | - | - |" % cname)
            continue
        desc = " > ".join("%s(%.2f)" % (AF_LABEL.get(a, a), v * 100) for a, v in rows)
        best = AF_LABEL.get(rows[0][0], rows[0][0])
        fs = [i for i, (a, v) in enumerate(rows) if a == "FSAF"]
        fsr = ("%d/%d" % (fs[0] + 1, len(rows))) if fs else "-"
        md.append("| %s | %s | %s | %s |" % (cname, desc, best, fsr))
        js["gp:%s" % cname] = {"rank": [[a, v] for a, v in rows], "best": rows[0][0],
                               "fsaf_rank": (fs[0] + 1) if fs else None,
                               "n_arms": len(rows), "step": step}
    md.append("")

    md.append("## C5 专项：Matern32_5D 的 FSAF vs EI（p50 逐 step，x100）")
    md.append("")
    tr = cell_trajs(res, "gp", 1)
    if tr and "FSAF" in tr and "EI" in tr:
        fx, _ = author_fix(tr)
        ss = (40, 50, 60, 80, 100)
        md.append("| AF | " + " | ".join("step %d" % s for s in ss) + " |")
        md.append("|---|" + "---|" * len(ss))
        for af in ("FSAF", "EI"):
            vals = []
            for s in ss:
                arr = [t[s - 1] for t in fx.get(af, []) if len(t) >= s]
                vals.append("%.2f" % (pct(arr, 50) * 100) if arr else "-")
            md.append("| %s | %s |" % (af, " | ".join(vals)))
        gap = []
        for s in ss:
            a = [t[s - 1] for t in fx.get("FSAF", []) if len(t) >= s]
            b = [t[s - 1] for t in fx.get("EI", []) if len(t) >= s]
            gap.append((pct(a, 50) - pct(b, 50)) * 100 if a and b else None)
        md.append("| 差(FSAF-EI) | " +
                  " | ".join("%+.2f" % g if g is not None else "-" for g in gap) + " |")
        js["c5_gap"] = gap
        md.append("")
        md.append("论文断言：FSAF 在 40 样本后追不上 EI ⇒ 差应为正且随 step 增大。")
    else:
        md.append("（FSAF 或 EI 数据缺失，跳过）")
    md.append("")

    open(os.path.join(OUT, "a3_claims.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    json.dump(js, open(os.path.join(OUT, "a3_claims.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("\n".join(md))


if __name__ == "__main__":
    main()
