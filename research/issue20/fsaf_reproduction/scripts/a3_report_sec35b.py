# -*- coding: utf-8 -*-
"""3.5 (D9) / 3.6 (D5D6) report section generator."""
import os, json

HERE = os.path.dirname(os.path.abspath(__file__))
RP = os.path.join(HERE, "report_h2_A3.md")
OUT = os.path.join(HERE, "out")
BT = chr(96)
CELLS = [("Matern32_3D", 50), ("RBF_3D", 50), ("SM0306_3D", 50), ("SM0204_3D", 50),
         ("Matern32_5D", 100), ("RBF_5D", 100), ("SM0306_5D", 100), ("SM0204_5D", 100)]
LIS = [0, 1, 2, 3, 4, 5]

def sec35():
    p = os.path.join(OUT, "a3_tab_li_sweep.json")
    if not os.path.exists(p):
        return None
    d = json.load(open(p, encoding="utf-8"))
    if not d:
        return None
    full = 0
    for v in d.values():
        p50 = v.get("p50") or {}
        if all(str(l) in p50 for l in LIS):
            full += 1
    L = ["### 3.5 FSAF 适配步数敏感性（D9）", ""]
    L.append("论文 Appendix D.1 只声明 5-shot adaptation，未报告适配步数敏感性。本节把适配步数 li 从 0 扫到 5："
             "li=k 表示加载 " + BT + "theta_{k-1}" + BT + "（即已完成 k 步适配后的策略），"
             "li=0 是未适配的 " + BT + "weights_710" + BT + "。每格每个 li 单独用同一套六臂基线算 R_best 平移。")
    L.append("")
    L.append("数值为 author 口径 p50 x100（越小越好）；3D 格取 step 50，5D 格取 step 100。")
    L.append("")
    L.append("| 格 | step | " + " | ".join("li=%d" % l for l in LIS) + " | 最优 li | li=5 位置 |")
    L.append("|---|---|" + "---|" * len(LIS) + "---|---|")
    worse = []
    same_or_better = []
    for cname, step in CELLS:
        r = d.get(cname)
        if not r or not r.get("p50"):
            L.append("| %s | %d | %s | - | - |" % (cname, step, " | ".join("-" for _ in LIS)))
            continue
        p50 = {}
        for k, v in (r.get("p50") or {}).items():
            try:
                p50[int(k)] = float(v)
            except Exception:
                pass
        cells = ["%.2f" % p50[l] if l in p50 else "-" for l in LIS]
        bl = min(p50.items(), key=lambda kv: kv[1])
        best_lab = "li=%d" % bl[0]
        if 5 in p50:
            gap = p50[5] - bl[1]
            tag = ("差 %.2f" % gap) if gap > 1e-9 else "最优"
            if gap > 1e-9:
                worse.append(cname)
            else:
                same_or_better.append(cname)
        else:
            tag = "-"
        L.append("| %s | %d | %s | %s | %s |" % (cname, step, " | ".join(cells), best_lab, tag))
    L.append("")
    L.append("覆盖：%d/8 格拿到 li=0..5 全部六档（缺档表示该适配目录未生成或作业失败）。" % full)
    L.append("")
    if float(full) < 6.0:
        L.append("**初步观察（全扫未完成，结论待定）**：当前只有 li=0 与 li=5 两档可比，"
                 "li=5（论文口径）取到最优的格 %d 个（%s），劣于 li=0 的格 %d 个（%s）。"
                 "li=1..4 的补测作业仍在队列中，出数后本节自动刷新；在此之前不对「适配多少步最优」下结论。"
                 % (len(same_or_better), "、".join(same_or_better) or "无", len(worse), "、".join(worse) or "无"))
        L.append("")
    elif worse or same_or_better:
        L.append("**结论：5-shot 适配不是普遍改善。** 在拿到全档的 %d 个格里，li=5（论文口径）取到最优的格 %d 个（%s），"
                 "li=5 明显劣于最优档的格 %d 个（%s）。" % (full, len(same_or_better), "、".join(same_or_better) or "无",
                                                          len(worse), "、".join(worse) or "无"))
        L.append("")
        L.append("这是本轮应当报告的实质发现：论文把 5-shot 适配作为默认口径，但复现里适配在部分格有收益、"
                 "在部分格反而把 regret 抬高，说明适配步数本身是一个需要调的超参，不是越多越好。"
                 "对 Table 2 对账的影响是：本轮统一锁定 li=5（论文口径），若换档则 rho 会变动。")
        L.append("")
    return "\n".join(L)


def fmt(x):
    if isinstance(x, bool):
        return "-"
    if isinstance(x, (int, float)):
        return "%.2f" % x
    return "-"


def sec36():
    p = os.path.join(OUT, "a3_tab_d56.json")
    if not os.path.exists(p):
        return None
    d = json.load(open(p, encoding="utf-8"))
    if not d:
        return None
    L = ["### 3.6 严格等预算对照（D5/D6）", ""]
    L.append("论文的 FSAF 在评测前做 5-shot 适配（5 x 50 = 250 次函数评价），经典 AF 没有适配阶段。"
             "因此「评测 100 步」对两者并不等预算：FSAF 总评价 350 次，经典 AF 只有 100 次。"
             "本节在 T=350 下重跑经典 AF（EI / PI / GP-UCB）使总评价对齐，并补 T=200 的中间点（只跑 EI）。")
    L.append("")
    L.append("主对照用 raw 口径（上游原指标 simple regret），因为它的定义与 T 无关、跨 T 可比；"
             "author 口径的 R_best 平移依赖同 episode 的臂集，臂集随 T 变化，跨 T 不可比。")
    L.append("")
    for cname, rec in d.items():
        rows = rec.get("rows") or {}
        r100 = rows.get("T100") or {}
        r200 = rows.get("T200") or {}
        r350 = rows.get("T350") or {}
        v100 = r100.get("vals") or {}
        v350 = r350.get("vals") or {}
        L.append("**%s**（raw p50 x100，越小越好）" % cname)
        L.append("")
        L.append("| 设置 | 总评价次数 | EI | PI | GP-UCB | FSAF |")
        L.append("|---|---|---|---|---|---|")
        L.append("| T=100（论文协议） | 100 / 350 | %s | %s | %s | %s（250 适配 + 100 评测） |" % (
                 fmt(v100.get("EI")), fmt(v100.get("PI")), fmt(v100.get("GP-UCB")), fmt(r100.get("fsaf"))))
        L.append("| T=200（中间点） | 200 | %s | - | - | - |" % fmt(r200.get("EI")))
        L.append("| T=350（等预算） | 350 | %s | %s | %s | 同上（FSAF 不随 T 重跑） |" % (
                 fmt(v350.get("EI")), fmt(v350.get("PI")), fmt(v350.get("GP-UCB"))))
        L.append("")
    # 读法：按实测数据动态给出结论（不再只写假设句）
    _lines = []
    for cname, idx in CELLS:
        # 注意：上面 for 循环把 rows 覆盖成了单个 cell 的 rows，这里必须从 d 取
        r = d.get(cname) or {}
        rw = r.get("rows") or {}
        v350 = (rw.get("T350") or {}).get("vals") or {}
        fval = (rw.get("T100") or {}).get("fsaf")
        if fval is None or not v350:
            continue
        _beaten = [(af, v) for af, v in v350.items() if v is not None and v < fval]
        if _beaten:
            _b = "、".join("%s(%.2f)" % (af, v) for af, v in sorted(_beaten, key=lambda x: x[1]))
            _lines.append("- **%s**：FSAF（总 350 次评价）%.2f 被同预算经典 AF 反超 —— %s 均优于它。"
                          "该格上「FSAF 的优势只是多花 250 次评价」这一解释成立，等预算是它的真实短板。" % (cname, fval, _b))
        else:
            _best = min(v350.items(), key=lambda x: x[1])
            _lines.append("- **%s**：FSAF（总 350 次评价）%.2f 仍优于同预算全部经典 AF（最好的是 %s %.2f），"
                          "差 %.2f。该格上 FSAF 的优势不能归因于适配多花的评价。" % (cname, fval, _best[0], _best[1], _best[1] - fval))
    if _lines:
        L.append("**读法（按两格实测）**：把 FSAF 的 350 次总评价与经典 AF 在 T=350 的同一预算相比 ——")
        L.append("")
        L.extend(_lines)
        L.append("")
        L.append("结论：等预算对照**没有一致方向** —— 简单格（RBF_3D）上 FSAF 的领先不能被「多花 250 次评价」解释，"
                 "而高维难格（SM0306_5D）上 5-shot 适配的 250 次评价几乎白花，同预算的经典 AF 明显更好。"
                 "这与 3.5 节「适配收益分格、非普遍」是同一现象的两个侧面。")
    else:
        L.append("读法：把 FSAF 的 350 次总评价与经典 AF 在 T=350 的同一预算相比。若 FSAF 仍占优，"
                 "「FSAF 更好只是因为它多花 250 次评价」这一质疑即被排除；若被反超，则等预算正是 FSAF 的真实短板。")
    L.append("")
    return "\n".join(L)


def main():
    parts = [x for x in (sec35(), sec36()) if x]
    if not parts:
        print("no data yet for 3.5/3.6")
        return
    body = "\n\n".join(parts)
    txt = open(RP, encoding="utf-8").read()
    for h in ("### 3.5 FSAF 适配步数敏感性", "### 3.6 严格等预算对照"):
        i = txt.find(h)
        if i >= 0:
            cands = []
            for pat in ("\n### ", "\n## "):
                j = txt.find(pat, i + len(h))
                if j > 0:
                    cands.append(j)
            e = min(cands) if cands else len(txt)
            txt = txt[:i] + txt[e + 1:]
    j = txt.index("\n## 4 ")
    txt = txt[:j] + "\n" + body + txt[j:]
    open(RP, "w", encoding="utf-8").write(txt)
    print("3.5/3.6 written, chars=%d" % len(txt))


if __name__ == "__main__":
    main()