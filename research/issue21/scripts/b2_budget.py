# -*- coding: utf-8 -*-
"""B2 预算矩阵：每格每臂运行数 / 最大评价次数 / 预估墙钟 / 存储。"""
import os, io, json, glob, time

HERE = r"D:/RCAIDE/research/fsaf_reproduction"
OUT = os.path.join(HERE, "out", "B2_budget_matrix.md")
B1 = os.path.join(HERE, "out", "b1")
CONCUR = {"_b2x_gp.json": 10, "_b2x_bb.json": 8, "_b2e_gp.json": 10, "_b2e_bb.json": 8}

CELLS = [("B01","gp",0),("B02","gp",1),("B03","gp",2),("B04","gp",3),
         ("B05","gp",6),("B06","gp",7),("B07","gp",4),("B08","gp",5),
         ("B09","bb",0),("B10","bb",1),("B11","bb",2),("B12","bb",3),("B13","bb",4)]

rates = {}
for p in glob.glob(os.path.join(B1, "b1_*.json")):
    try:
        d = json.load(io.open(p, encoding="utf-8"))
    except Exception:
        continue
    if not d.get("ok"):
        continue
    unit = d["n_episodes"] * d["T"]
    rates.setdefault((d["kind"], d["af"]), []).append(float(d["wall_s"]) / max(1, unit))

def rate(kind, arm):
    v = rates.get((kind, arm))
    if not v:
        v = [x for k, vv in rates.items() if k[0] == kind for x in vv]
    return (sum(v) / len(v)) if v else 0.05

def jobs(f):
    return json.load(io.open(os.path.join(HERE, "out", f), encoding="utf-8"))

def nargs(a, opt):
    return int(a[a.index(opt) + 1]) if opt in a else None

def batch_stats(f, kind):
    js = jobs(f)
    steps = 0
    wall = 0.0
    for j in js:
        a = j["args"]
        t_ = nargs(a, "--T")
        n_ = nargs(a, "--n-episodes")
        steps += t_ * n_
        wall += t_ * n_ * rate(kind, a[a.index("--af") + 1])
    return len(js), steps, wall

L = []
L.append("# B2 预算矩阵")
L.append("")
L.append("生成 " + time.strftime("%Y-%m-%d %H:%M") + " ｜ 数据源 out/_b2x_gp.json / _b2x_bb.json / _b2e_gp.json / _b2e_bb.json / _b2e_ledger.json")
L.append("")
L.append("## 1 四批作业总览")
L.append("")
L.append("| 批次 | 文件 | 作业数 | 类型 | n_episodes | T | 总 episode-step | 串行墙钟 h | 冻结并发 | 折算墙钟 h | 预估存储 MB |")
L.append("|---|---|---|---|---|---|---|---|---|---|---|")
BATCH = [("原协议 GP","_b2x_gp.json","gp"),("原协议黑盒","_b2x_bb.json","bb"),
         ("等成本 GP","_b2e_gp.json","gp"),("等成本黑盒","_b2e_bb.json","bb")]
tot_wall = 0.0; tot_step = 0; tot_conc = 0.0
for label, f, kind in BATCH:
    js = jobs(f)
    ne = nargs(js[0]["args"], "--n-episodes")
    tvals = [nargs(j["args"], "--T") for j in js]
    n, steps, wall = batch_stats(f, kind)
    c = CONCUR[f]
    tot_wall += wall; tot_step += steps; tot_conc += wall / c
    tv = ("%d" % tvals[0]) if len(set(tvals)) == 1 else "%d-%d" % (min(tvals), max(tvals))
    L.append("| %s | %s | %d | %s | %d | %s | %d | %.1f | %d | %.1f | %.0f |" % (
        label, f, n, kind, ne, tv, steps, wall / 3600.0, c, wall / c / 3600.0, steps * 0.00068))
L.append("")
L.append("合计 %d episode-step：串行等价 **%.1f h**，按冻结并发（GP 10 / 黑盒 8）折算 **%.1f h**；预估存储 %.0f MB。" % (
    tot_step, tot_wall / 3600.0, tot_conc / 3600.0, tot_step * 0.00068))
L.append("")
L.append("速率标定：由 B1 已完成作业实测 `wall_s / (n_episodes * T)` 按 (kind, af) 分组求均值；缺失臂回退到该 kind 全体均值。")
L.append("")
L.append("## 2 逐格逐臂明细（13 格）")
L.append("")
L.append("| 图号 | 臂 | 原协议 T | 原协议真实调用 | 扩展 T | 等成本 T | 等成本真实调用 | 原协议预估 s | 等成本预估 s | 存储 MB |")
L.append("|---|---|---|---|---|---|---|---|---|---|")
XGP = {(j["args"][j["args"].index("--idx")+1], j["args"][j["args"].index("--af")+1]): j for j in jobs("_b2x_gp.json")}
XBB = {(j["args"][j["args"].index("--idx")+1], j["args"][j["args"].index("--af")+1]): j for j in jobs("_b2x_bb.json")}
EGP = {(j["args"][j["args"].index("--idx")+1], j["args"][j["args"].index("--af")+1]): j for j in jobs("_b2e_gp.json")}
EBB = {(j["args"][j["args"].index("--idx")+1], j["args"][j["args"].index("--af")+1]): j for j in jobs("_b2e_bb.json")}
GP_ARMS = ["FSAF","iclr2020_MetaBO","MetaBO-T","EI","PI","GP-UCB","MES"]
BB_ARMS = ["FSAF","iclr2020_MetaBO","MetaBO-T","EI","PI","GP-UCB","MES","TAF-ME"]
N_INIT_BB = [5, 5, 0, 0, 10]
nep = {"gp": 100, "bb": 200}
for code, kind, idx in CELLS:
    for arm in (GP_ARMS if kind == "gp" else BB_ARMS):
        key = (str(idx), arm)
        x = (XGP if kind == "gp" else XBB).get(key)
        e = (EGP if kind == "gp" else EBB).get(key)
        if not x:
            continue
        xT = nargs(x["args"], "--T")
        eT = nargs(e["args"], "--T") if e else None
        n0 = 10 if kind == "gp" else N_INIT_BB[idx]
        real_x = (xT or 0) + n0
        real_e = (eT + n0 + (250 if arm == "FSAF" else 0)) if eT else None
        w1 = xT * nep[kind] * rate(kind, arm)
        w3 = eT * nep[kind] * rate(kind, arm) if eT else 0.0
        L.append("| %s | %s | %s | %s | 200/160 | %s | %s | %.0f | %.0f | %.1f |" % (
            code, arm, xT, real_x, eT if eT else "-", real_e if real_e else "-", w1, w3,
            (xT + (200 if kind == "gp" else 160)) * nep[kind] * 0.00068))
L.append("")
L.append("注 1：原协议真实调用 = T + n_init（初始点计费）。")
L.append("注 2：等成本真实调用 = n_init + 适配 250（仅 FSAF）+ T；台账 out/_b2e_ledger.json 逐项**恒等于 500**。")
L.append("注 3：MetaBO-T 在等成本口径下不可执行 —— 其官方 100 轮 PPO 微调 batch 300 × 100 iter = 30,000 次采样 ≫ 500，故不列入等成本批次（_b2e_* 清单仅 7/8 臂）。")
L.append("")
txt = chr(10).join(L)
io.open(OUT, "w", encoding="utf-8").write(txt)
print("[ok]", OUT, len(txt))