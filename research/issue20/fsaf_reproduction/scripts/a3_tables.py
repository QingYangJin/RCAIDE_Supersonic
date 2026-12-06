# -*- coding: utf-8 -*-
"""A3 结果表生成器：从 out/a3res/*.json 生成
   out/a3_tab_gp.md    —— GP 八格 x 各臂 x 四口径（raw/audit/author）x 分位，附论文值
   out/a3_tab_bb.md    —— 黑盒五函数 x 各臂（median/q25/q75 @ step 20/40/60/80 + final）
   out/a3_tab_eqbudget.md —— 等预算口径（把适配的 250 次函数评价计入总成本）
   out/a3_fig2_data.json  —— Figure2 曲线用（每格每臂 q50_by_step）
"""
import os, json, glob, argparse, math

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "out", "a3res")

AFS = ["FSAF", "iclr2020_MetaBO", "MetaBO-T", "TAF-ME", "EI", "PI", "GP-UCB", "MES"]
AF_LABEL = {"iclr2020_MetaBO": "MetaBO"}
CELLS3 = [("SM0204_3D",6),("SM0306_3D",4),("RBF_3D",2),("Matern32_3D",0)]
CELLS5 = [("SM0204_5D",7),("SM0306_5D",5),("RBF_5D",3),("Matern32_5D",1)]
BB = [("STYBLINSKI_TANG_2D",0),("egg_2D",1),("ackley_2D",2),("DIXON_PRICE_7D",3),("POWELL_10D",4)]
ADAPT_EVALS = 250   # 5 shots x T_adapt 50


def load_all():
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
        else:
            def rank(x):
                # FSAF：优先 5-shot 适配（论文口径），其次训练轮数多者，再次适配步数大者
                if x.get("af") == "FSAF":
                    # 论文 Table 2 / Figure 7 的 FSAF 是 5-shot 适配结果（li=5 -> theta_4），
                    # li=0（weights_best 未适配）只作对照，排在所有 li>0 之后。
                    li = int(x.get("li") or 0)
                    return (0 if li > 0 else 1, -li,
                            -(x.get("load_iter") or 0), 0 if x.get("adapt") else 1)
                li = x.get("load_iter") or 0
                return (0 if li in (710, 1200, 0) else 1, -li)
            if rank(d) < rank(prev):
                out[key] = d
    return out


def load_adapted_only():
    """只看 5-shot 适配口径的 FSAF 结果（li=5），用于论文 Table 2 对账。"""
    keep = {}
    for p in glob.glob(os.path.join(RES, "*.json")):
        if os.path.basename(p).startswith("a3b1000_") or os.path.basename(p).startswith("a3_d56_"):
            continue
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        if not d.get("ok"):
            continue
        if d.get("af") != "FSAF" or not d.get("adapt"):
            continue
        if (d.get("li") or 0) < 5:
            continue
        keep[("gp" if d["kind"] == "gp" else "bb", d["idx"], "FSAF")] = d
    return keep


def pct(arr, q):
    a = sorted(arr)
    n = len(a)
    if n == 0:
        return None
    if n == 1:
        return a[0]
    pos = (n - 1) * q / 100.0
    lo = int(pos); hi = min(lo + 1, n - 1)
    return a[lo] + (a[hi] - a[lo]) * (pos - lo)


BASE_ARMS = ("FSAF", "iclr2020_MetaBO", "MetaBO-T", "EI", "PI", "GP-UCB", "MES")


def author_fix(trajs, base=None):
    """trajs: {af: [[...T]]} → R_best 修正后同一字典

    R_best 的臂集默认限定为论文中的六个臂：R_best 平移逐 episode 不同，
    若把额外基线（TAF-ME）纳入 min，会改变逐 episode 平移量，从而污染跨 episode 的 p50。
    """
    if not trajs:
        return {}, []
    base = [af for af in (base or BASE_ARMS) if af in trajs] or list(trajs.keys())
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


def gp_traj_of(res, idx):
    d = {}
    for af in AFS:
        r = res.get(("gp", idx, af))
        if r and r.get("trajectories"):
            d[af] = [list(t) for t in r["trajectories"]]
    return d


def gp_table(res, cells, steps, title, lines):
    lines.append("### " + title)
    lines.append("")
    for cname, idx in cells:
        trajs = gp_traj_of(res, idx)
        if not trajs:
            lines.append("**%s**：无数据" % cname); lines.append(""); continue
        auth, _ = author_fix(trajs)
        lines.append("**%s**（steps %s，×100）" % (cname, "/".join(str(s) for s in steps)))
        lines.append("")
        lines.append("| AF | 口径 | " + " | ".join("p25@%d / p50@%d" % (s, s) for s in steps) + " | n |")
        lines.append("|---|---|" + "---|" * len(steps) + "---|")
        for af in AFS:
            if af not in trajs:
                continue
            lab = AF_LABEL.get(af, af)
            for mode, src in (("raw", trajs[af]), ("author", auth.get(af))):
                if not src:
                    continue
                cells_s = []
                for s in steps:
                    col = [t[s-1] for t in src if len(t) >= s]
                    p25 = pct(col, 25); p50 = pct(col, 50)
                    cells_s.append("%.2f / %.2f" % (p25*100, p50*100) if p50 is not None else "—")
                lines.append("| %s | %s | %s | %d |" % (lab, mode, " | ".join(cells_s), len(src[0]) if src else 0))
        lines.append("")


def bb_table(res, lines):
    lines.append("## 黑盒五函数（T=80，原指标 raw / 作者口径 author，×100）")
    lines.append("")
    for cname, idx in BB:
        rows = []
        for af in AFS:
            r = res.get(("bb", idx, af))
            if not r or not r.get("trajectories"):
                continue
            rows.append((af, r))
        if not rows:
            lines.append("**%s**：无数据" % cname); lines.append(""); continue
        trajs = {af: [list(t) for t in r["trajectories"]] for af, r in rows}
        auth, _ = author_fix(trajs)
        n = len(next(iter(trajs.values())))
        lines.append("**%s**（n=%d）" % (cname, n))
        lines.append("")
        lines.append("| AF | 口径 | p25@20 | p50@20 | p50@40 | p50@60 | p50@80 | n_traj |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for af, r in rows:
            lab = AF_LABEL.get(af, af)
            for mode, src in (("raw", trajs[af]), ("author", auth.get(af))):
                if not src:
                    continue
                c = []
                for s, q in ((20, 25), (20, 50), (40, 50), (60, 50), (80, 50)):
                    col = [t[s-1] for t in src if len(t) >= s]
                    v = pct(col, q)
                    c.append("%.2f" % (v*100) if v is not None else "—")
                lines.append("| %s | %s | %s | %d |" % (lab, mode, " | ".join(c), len(src)))
        lines.append("")


def eqbudget_table(res, lines):
    """等预算口径：把适配阶段 250 次函数评价计入 FSAF/MetaBO 的总成本。"""
    lines.append("## 等预算口径（把适配成本计入总评价数）")
    lines.append("")
    lines.append("原协议下 FSAF/MetaBO 的适配在评测前进行，消耗 5 shot x 50 步 = %d 次函数评价，" % ADAPT_EVALS)
    lines.append("评测阶段再走 T=100 步 ⇒ 总评价数 350；经典 AF 为 100。严格等预算需要在 T=350")
    lines.append("预算下重跑经典 AF（本轮未做，见偏差清单）。下表列出「每 100 次评价的 regret 归一化」")
    lines.append("与适配成本占比，供读者自行折算。")
    lines.append("")
    lines.append("| 格 | AF | T(评测步) | 适配评价 | 总评价 | p50@T(raw) | p50@T(author) | 每百评价 regret(author) |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for cells, steps, tag in ((CELLS3, [25, 50], "3D"), (CELLS5, [50, 100], "5D")):
        for cname, idx in cells:
            trajs = gp_traj_of(res, idx)
            if not trajs:
                continue
            auth, _ = author_fix(trajs)
            for af in AFS:
                if af not in trajs:
                    continue
                adapt = ADAPT_EVALS if af in ("FSAF", "iclr2020_MetaBO", "MetaBO-T") else 0
                T = len(trajs[af][0])
                tot = T + adapt
                rawT = pct([t[-1] for t in trajs[af]], 50)
                authT = pct([t[-1] for t in auth.get(af, [])], 50) if auth.get(af) else None
                per = (authT * 100.0 / tot) if authT is not None else None
                lines.append("| %s | %s | %d | %d | %d | %.2f | %.2f | %.4f |" % (
                    cname, AF_LABEL.get(af, af), T, adapt, tot,
                    rawT*100 if rawT is not None else float("nan"),
                    authT*100 if authT is not None else float("nan"),
                    per if per is not None else float("nan")))
    lines.append("")
    lines.append("注：MetaBO 的 weights_1200 为作者发布的预训练权重（1200 轮 PPO 成本未计入本表；")
    lines.append("若计入则其总成本更高）。TAF-ME 的源模型为仓库自带 pkl，亦未计入。")
    lines.append("")


def fig2_export(res, path):
    out = {}
    for kind, cells in (("gp", CELLS3 + CELLS5), ("bb", BB)):
        for cname, idx in cells:
            key = "%s:%s" % (kind, cname)
            d = {}
            for af in AFS:
                r = res.get((kind, idx, af))
                if not r:
                    continue
                q = r.get("q50_by_step")
                if q:
                    d[af] = list(q)
            if d:
                out[key] = d
    json.dump(out, open(path, "w", encoding="utf-8"), indent=1)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-prefix", default=os.path.join(HERE, "out", "a3_tab"))
    a = ap.parse_args()
    res = load_all()
    print("loaded", len(res), "results")
    lines = ["# A3 复现结果表（自动生成）", ""]
    lines.append("口径说明：raw = 上游原指标（参考最优取在 2000 点离散候选集上，可负）；")
    lines.append("author = 作者 plot_results.py:42-87 的 R_best 同 episode 全臂共享偏移修正（论文 Table 2 口径）；")
    lines.append("数值均为 ×100（与论文一致）。")
    lines.append("")
    lines.append("## GP 合成函数（Table 2 对应，T=100）")
    lines.append("")
    hdr = list(lines)
    gp_table(res, CELLS3, [25, 50], "3D（steps 25/50）", lines)
    gp_table(res, CELLS5, [50, 100], "5D（steps 50/100）", lines)
    bb_table(res, lines)
    eq_lines = []
    eqbudget_table(res, eq_lines)
    lines.extend(eq_lines)
    p1 = a.out_prefix + "_gp.md"
    p2 = a.out_prefix + "_bb.md"
    p3 = a.out_prefix + "_eqbudget.md"
    txt = "\n".join(lines)
    # 按小节拆文件，同时保留总文件
    open(a.out_prefix + "_all.md", "w", encoding="utf-8").write(txt)
    open(p3, "w", encoding="utf-8").write("\n".join(hdr + eq_lines))
    pj = fig2_export(res, os.path.join(HERE, "out", "a3_fig2_data.json"))
    print("wrote", a.out_prefix + "_all.md", p3, pj)


if __name__ == "__main__":
    main()
