# -*- coding: utf-8 -*-
"""按作者 plot_results.py 的 "R_best 近似最优修正" 口径重算 simple regret，再与论文 Table 2 逐格对账。

作者修正（fsaf/eval/plot_results.py:42-87）:
  R_best[i] = min over 所有算法 result 的 final_regret[episode i]
  if R_best[i] < 0: 该 episode 的整条轨迹每个时刻都加 -R_best[i]
=> 同一 episode 所有算法共享同一偏移，相对排名不变，只把负值平移为非负。
输出 out/a3_table2_author.md / .json / a3_rank_corr_author.json
"""
import os, json, glob, argparse

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "out", "a3res")
CELLS = ["SM0204_3D", "SM0306_3D", "RBF_3D", "Matern32_3D",
         "SM0204_5D", "SM0306_5D", "RBF_5D", "Matern32_5D"]
IDX_OF = {"Matern32_3D": 0, "RBF_3D": 2, "SM0204_3D": 6, "SM0306_3D": 4,
          "Matern32_5D": 1, "RBF_5D": 3, "SM0204_5D": 7, "SM0306_5D": 5}
AFS = ["FSAF", "iclr2020_MetaBO", "MetaBO-T", "EI", "PI", "GP-UCB", "MES"]
AF_LABEL = {"iclr2020_MetaBO": "MetaBO"}
AF_ALIAS = {"FSAF": "FSAF", "MetaBO": "iclr2020_MetaBO", "MetaBO-T": "MetaBO-T",
            "EI": "EI", "PI": "PI", "GP-UCB": "GP-UCB", "MES": "MES"}


def parse_paper(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    tab = {}
    for blk_start, blk_end, blk_cells in ((1181, 1209, CELLS[:4]),
                                          (1210, 1240, CELLS[4:])):
        cur_af = None
        for ln in lines[blk_start:blk_end]:
            s = ln.strip()
            if not s:
                continue
            toks = s.split()
            pct_v = None
            if toks[0] in AF_ALIAS:
                cur_af = AF_ALIAS[toks[0]]
                if len(toks) > 1 and toks[1].endswith("%"):
                    pct_v = int(toks[1].rstrip("%"))
                    rest = toks[2:]
                else:
                    continue
            elif toks[0].endswith("%") and cur_af:
                pct_v = int(toks[0].rstrip("%"))
                rest = toks[1:]
            else:
                continue
            if pct_v is None or not cur_af:
                continue
            nums = []
            for t in rest:
                t2 = t.rstrip(",")
                try:
                    nums.append(float(t2))
                except ValueError:
                    pass
            if len(nums) != 2 * len(blk_cells):
                continue
            for j, cname in enumerate(blk_cells):
                tab.setdefault((cname, cur_af), {})[pct_v] = [nums[2 * j], nums[2 * j + 1]]
    return tab


def _rank_fsaf(d):
    """FSAF 同格多档时的优先级。

    论文 Table 2 / Figure 2 / Figure 7 全部是 **5-shot 适配后**的结果（Appendix D.1：
    "we consider 5-shot adaptation for FSAF"），因此 li>0（theta_{li-1} 适配档，本轮 li=5
    即 theta_4）才是论文口径，必须优先于 li=0（weights_best 未适配）。
    同 li 下取训练轮数大者（710 优于 300）。
    """
    li = int(d.get("li") or 0)
    return (0 if li > 0 else 1, -li, -int(d.get("load_iter") or 0), 0 if d.get("adapt") else 1)


def load_res():
    """收集 GP li=0 的结果；同格同臂多档时按 _rank_fsaf 取优（FSAF 710 档会覆盖 300 档）。"""
    out, best = {}, {}
    for p in glob.glob(os.path.join(RES, "*.json")):
        if os.path.basename(p).startswith("a3b1000_") or os.path.basename(p).startswith("a3_d56_"):
            continue  # 1000 轮档单独进 a3_trainbudget，不参与 710 主对账
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        if not (d.get("ok") and d.get("kind") == "gp"):
            continue
        # 论文 Table 2 / Figure 7 的 FSAF 是 5-shot 适配结果，li=5（theta_4）才是论文口径；
        # li=0（weights_best 未适配）只作对照，由 _rank_fsaf 排在 li>0 之后。
        if d.get("af") not in ("FSAF", "MetaBO-T") and int(d.get("li") or 0) != 0:
            continue
        k = (d["idx"], d["af"])
        r = _rank_fsaf(d)
        if k not in out or r < best[k]:
            out[k], best[k] = d, r
    return out


def pctile(arr, q):
    if not arr:
        return None
    a = sorted(arr)
    n = len(a)
    if n == 1:
        return a[0]
    pos = (n - 1) * q / 100.0
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return a[lo] + (a[hi] - a[lo]) * (pos - lo)


def author_corrected(res_by_idx, idx):
    """返回 ({af: 修正后轨迹列表}, R_best)"""
    trajs = {}
    for af in AFS:
        d = res_by_idx.get((idx, af))
        if d:
            trajs[af] = [list(t) for t in d["trajectories"]]
    if not trajs:
        return trajs, []
    nmax = max(len(t) for t in trajs.values())
    R_best = []
    for i in range(nmax):
        fins = [t[i][-1] for t in trajs.values() if len(t) > i]
        R_best.append(min(fins) if fins else 0.0)
    out = {}
    for af, ts in trajs.items():
        fixed = []
        for i, t in enumerate(ts):
            rb = R_best[i] if i < len(R_best) else 0.0
            shift = -rb if rb < 0 else 0.0
            fixed.append([v + shift for v in t])
        out[af] = fixed
    return out, R_best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper", default=os.path.join(HERE, "paper", "fsaf_text.txt"))
    ap.add_argument("--min-trajs", type=int, default=20)
    a = ap.parse_args()
    papers = parse_paper(a.paper)
    res = load_res()
    md = ["# Table 2 对账（作者 R_best 修正口径 = 论文口径）", "",
          "格式：论文 / 复现(R_best修正)；同格两列 = 两个 step（3D: 25,50；5D: 50,100）；数值 x100。 - 表示未跑或样本不足。",
          ""]
    js = {}
    for cell in CELLS:
        idx = IDX_OF[cell]
        s1, s2 = (25, 50) if cell.endswith("_3D") else (50, 100)
        fixed, R_best = author_corrected(res, idx)
        md.append("## %s（steps %d / %d）" % (cell, s1, s2))
        md.append("")
        md.append("| AF | 25% | 50% | 75% | 90% | n |")
        md.append("|---|---|---|---|---|---|")
        for af in AFS:
            ts = fixed.get(af) or []
            paper = papers.get((cell, af))
            out_c, nmin = [], 10 ** 9
            for q in (25, 50, 75, 90):
                if not ts:
                    out_c.append("-")
                    continue
                v1 = pctile([t[s1 - 1] for t in ts if len(t) >= s1], q)
                v2 = pctile([t[s2 - 1] for t in ts if len(t) >= s2], q)
                n1 = len([t for t in ts if len(t) >= s1])
                n2 = len([t for t in ts if len(t) >= s2])
                nmin = min(nmin, n1, n2)
                if v1 is None or v2 is None:
                    out_c.append("-")
                    continue
                rep = "%.2f,%.2f" % (v1 * 100, v2 * 100)
                p = paper.get(q) if paper else None
                if p and n1 >= a.min_trajs:
                    out_c.append("%.2f,%.2f / %s" % (p[0], p[1], rep))
                else:
                    out_c.append("- / %s" % rep)
            n_disp = nmin if nmin < 10 ** 9 else 0
            lbl = AF_LABEL.get(af, af)
            md.append("| %s | %s | %s | %s | %s | %d |" % (lbl, out_c[0], out_c[1], out_c[2], out_c[3], n_disp))
            js["%s|%s" % (cell, af)] = {"cells": out_c, "n": n_disp, "steps": [s1, s2]}
        md.append("")
    md.append("## 逐格排名相关（论文 vs 复现，step2 的 50% 分位）")
    md.append("")
    md.append("复现 p50 在 1e-9 内相等的臂视为并列，按平均名次计 tied 排名；同时给出未处理并列的 strict 名次顺序，以及并列结构是否与论文一致。")
    md.append("")
    md.append("| 格 | 论文排名(好到差) | 复现排名(好到差) | rho_tied | rho_strict | 并列结构 | 臂数 |")
    md.append("|---|---|---|---|---|---|---|")
    rank_js = {}
    for cell in CELLS:
        idx = IDX_OF[cell]
        s2 = 50 if cell.endswith("_3D") else 100
        fixed, _ = author_corrected(res, idx)
        pv, rv = [], []
        for af in AFS:
            ts = fixed.get(af) or []
            p = papers.get((cell, af))
            if not ts or not p or 50 not in p:
                continue
            v = pctile([t[s2 - 1] for t in ts if len(t) >= s2], 50)
            if v is None or len(ts) < a.min_trajs:
                continue
            pv.append((af, round(p[50][1], 6)))
            rv.append((af, round(v * 100, 6)))
        if len(pv) >= 3:
            po = [af for af, _ in sorted(pv, key=lambda t: t[1])]
            ro = [af for af, _ in sorted(rv, key=lambda t: t[1])]
            n = len(po)

            def groups_of(pairs):
                gs, cur, last = [], [], None
                for af, v in sorted(pairs, key=lambda t: t[1]):
                    if last is not None and abs(v - last) < 1e-9:
                        cur.append(af)
                    else:
                        if cur:
                            gs.append(cur)
                        cur = [af]
                    last = v
                if cur:
                    gs.append(cur)
                return gs

            def tied_rank(pairs):
                gs = groups_of(pairs)
                rk, i = {}, 0
                for g in gs:
                    avg = i + (len(g) + 1) / 2.0
                    for af in g:
                        rk[af] = avg
                    i += len(g)
                return rk, gs

            pr, gp_ = tied_rank(pv)
            rr, gr = tied_rank(rv)
            d2 = sum((pr[af] - rr[af]) ** 2 for af in pr)
            rho_t = 1 - 6 * d2 / (n * (n * n - 1)) if n > 1 else None
            ps = {af: i + 1 for i, af in enumerate(po)}
            rs = {af: i + 1 for i, af in enumerate(ro)}
            d2s = sum((ps[af] - rs[af]) ** 2 for af in ps)
            rho_s = 1 - 6 * d2s / (n * (n * n - 1)) if n > 1 else None
            sig_p = frozenset(frozenset(g) for g in gp_ if len(g) > 1)
            sig_r = frozenset(frozenset(g) for g in gr if len(g) > 1)
            tie_eq = (sig_p == sig_r)
            tie_txt = ("一致" if tie_eq else "不一致") + (
                ("：" + " / ".join("=".join(AF_LABEL.get(x, x) for x in sorted(g)) for g in [sorted(x) for x in gr if len(x) > 1])) if sig_r else "（无并列）")
            md.append("| %s | %s | %s | %s | %s | %s | %d |" % (
                cell, " > ".join(AF_LABEL.get(x, x) for x in po),
                " > ".join(AF_LABEL.get(x, x) for x in ro),
                ("%.3f" % rho_t) if rho_t is not None else "-",
                ("%.3f" % rho_s) if rho_s is not None else "-",
                tie_txt, n))
            rank_js[cell] = {"paper": po, "repro": ro, "rho": rho_t,
                             "rho_tied": rho_t, "rho_strict": rho_s,
                             "ties_repro": [list(g) for g in gr if len(g) > 1],
                             "ties_paper": [list(g) for g in gp_ if len(g) > 1],
                             "tie_struct_equal": tie_eq}
        else:
            md.append("| %s | - | - | 样本不足 | - | - | %d |" % (cell, len(pv)))
            rank_js[cell] = {"paper": [], "repro": [], "rho": None,
                             "rho_tied": None, "rho_strict": None,
                             "ties_repro": [], "ties_paper": [], "tie_struct_equal": None}

    open(os.path.join(HERE, "out", "a3_table2_author.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    json.dump(js, open(os.path.join(HERE, "out", "a3_table2_author.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    json.dump(rank_js, open(os.path.join(HERE, "out", "a3_rank_corr_author.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("\n".join(md))


if __name__ == "__main__":
    main()
