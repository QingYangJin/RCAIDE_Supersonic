# -*- coding: utf-8 -*-
"""生成 B 工作包逐图交付索引（含可打开链接），供 Issue #21 回执与仓库 README 引用。"""
import os, io, json, time, glob

HERE = r"D:/RCAIDE/research/fsaf_reproduction"
BENCH = r"D:/RCAIDE/research/fsaf_benchmark_extended"
FIG = os.path.join(BENCH, "out", "fig")
B1 = os.path.join(HERE, "out", "b1")
B2 = os.path.join(HERE, "out", "b2")
TRAJ = os.path.join(HERE, "out", "b3_traj")
OUT = os.path.join(HERE, "out", "B_delivery_index.md")
RAW = "https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/"
BLOB = "https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/"

CELLS = [("B01","gp",0,"Matern-3/2 3D"),("B02","gp",1,"Matern-3/2 5D"),
         ("B03","gp",2,"RBF 3D"),("B04","gp",3,"RBF 5D"),
         ("B05","gp",6,"SM[0.2,0.4,0.8] 3D"),("B06","gp",7,"SM[0.2,0.4,0.8] 5D"),
         ("B07","gp",4,"SM[0.3,0.6,0.9] 3D"),("B08","gp",5,"SM[0.3,0.6,0.9] 5D"),
         ("B09","bb",0,"Styblinski-Tang 2D"),("B10","bb",1,"Eggholder 2D"),
         ("B11","bb",2,"Ackley 2D"),("B12","bb",3,"Dixon-Price 7D"),("B13","bb",4,"Powell 10D")]

def load_map():
    m = {}
    base = os.path.dirname(HERE)
    pats = ["_push_list*.json", "_push_auto_*.json"]
    for pat in pats:
        for q in glob.glob(os.path.join(base, pat)):
            try:
                d = json.load(io.open(q, encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(d, list):
                continue
            for e in d:
                if isinstance(e, list) and len(e) == 2:
                    m[e[0]] = e[1]
    for q in glob.glob(os.path.join(HERE, "out", "_push_b2_*.json")):
        try:
            d = json.load(io.open(q, encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(d, list):
            continue
        for e in d:
            if isinstance(e, list) and len(e) == 2:
                m[e[0]] = e[1]
    return m

SHIP = load_map()

def decide(p):
    key = os.path.relpath(p, "D:/RCAIDE").replace(os.sep, "/")
    return SHIP.get(key, key)

def rel(p, base):
    r = os.path.relpath(p, base).replace(os.sep, "/")
    return r

def has(p):
    return os.path.exists(p)

L = ["# B 工作包逐图交付索引", ""]
L.append("生成 %s ｜ 全部路径相对仓库分支 research/airborne-mission-fsaf-benchmark" % time.strftime("%Y-%m-%d %H:%M"))
L.append("")
L.append("每格要求三类图（原论文预算 / 扩展 horizon / 等总预算各一张），外加 summary 表、配对检验、逐 episode 轨迹。本表按格登记实际存在的文件与链接。")
L.append("")
L.append("| 图号 | 函数 | 原协议 | 扩展 | 等成本 | 汇总表 | 轨迹 | 配对 | 配置 |")
L.append("|---|---|---|---|---|---|---|---|---|")

def link_or_dash(p, label):
    if not has(p):
        return "-"
    return "[" + label + "](" + RAW + decide(p) + ")"

n_orig = n_ext = n_eq = 0
for code, kind, idx, nm in CELLS:
    po = os.path.join(FIG, code + "_original.png")
    pe = os.path.join(FIG, code + "_extended.png")
    pq = os.path.join(FIG, code + "_equal_cost.png")
    ps = os.path.join(B1, code + "_summary.csv")
    pt = os.path.join(TRAJ, code + ".tar.gz")
    pp = os.path.join(B1, code + "_paired.json")
    pc = os.path.join(HERE, "out", "b1_config", code + ".json")
    if has(po): n_orig += 1
    if has(pe): n_ext += 1
    if has(pq): n_eq += 1
    L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (code, nm, link_or_dash(po, "PNG"), link_or_dash(pe, "PNG"), link_or_dash(pq, "PNG"), link_or_dash(ps, "CSV"), link_or_dash(pt, "tar.gz"), link_or_dash(pp, "JSON"), link_or_dash(pc, "JSON")))

L.append("")
L.append("合计：原协议图 **%d/13**，扩展图 **%d/13**，等成本图 **%d/13**。" % (n_orig, n_ext, n_eq))
L.append("")
L.append("**臂覆盖（本轮实际状态）**：原协议 13/13 格臂集齐备；扩展 horizon 13/13 格有图，其中 B01–B03 八臂齐备、B04–B13 为七臂（缺 TAF-ME 黑盒 T=160 臂）；等总预算 13/13 格有图，但**每格仅 FSAF 一臂**，其余六臂未完成或因原论文超参（N_MS=10000/2000）在本机内存下物理不可行，图上已按实际 loaded 臂数绘制并在图注标注 missing，**不可用于跨臂比较**。")
L.append("")
L.append("")
L.append("## 开销与台账")
L.append("")
L.append("- `B2_ledger.md`：逐作业登记账面采样步、真实目标函数调用、wall、失败/重试与缓存策略（Issue #21 B2 原文要求「不能把 5-shot 或 n_timesteps 直接当作真实调用次数」）。")
L.append("- `B2_budget_matrix.md`：13 格 × 2 类图的预算矩阵（episode-step、串行/并发工时、存储）。")
L.append("- `B_runstats.md`：B1/B2 逐臂运行数与成功/失败/未运行计数。")
L.append("")
L.append("## 每格配套说明")
L.append("")
L.append("- 图中已标注 n（GP 100 / 黑盒 200 个独立配对实例）、checkpoint（FSAF 用 710）、适配档（5-shot）、预算与轴单位（simple regret x100 vs optimization step）。")
L.append("- 置信带为 25–75% 分位（IQR），由各 episode 逐 step 轨迹直接计算，不做插值。")
L.append("- 负 simple regret 如实显示（raw panel），author panel 按作者 R_best 方法平移，两 panel 并列。")
L.append("- summary.csv 列含 raw/author/audit 三口径 p50、两个中间节点值、wall time、n_workers、n_episodes、adapt、li。")
L.append("- 轨迹 tar.gz 内为逐 episode 逐 step 的 simple_regret（raw）+ 终局表（含 env_seed）。")
L.append("- 配置 JSON 含该格每臂实际生效的 T / n_episodes / n_workers / checkpoint / 适配档 / seed 列表（代表性首尾各几个）。")
L.append("")

txt = chr(10).join(L)
io.open(OUT, "w", encoding="utf-8").write(txt)
print("[ok]", OUT, len(txt), "chars")