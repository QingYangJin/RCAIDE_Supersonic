# -*- coding: utf-8 -*-
"""生成 Issue #21 顶层交付索引 README（A + B 两工作包）。"""
import os, io, json, time, glob

HERE = r"D:/RCAIDE/research"
FS = os.path.join(HERE, "fsaf_reproduction")
AM = os.path.join(HERE, "airborne_mission")
BENCH = os.path.join(HERE, "fsaf_benchmark_extended")
OUT = os.path.join(HERE, "issue21_readme.md")
RAW = "https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/"

def sz(p):
    try:
        return os.path.getsize(p)
    except Exception:
        return -1

def lnk(dst, label):
    return "[" + label + "](" + RAW + dst + ")"

# 统计 B 交付完成度
idx_path = os.path.join(FS, "out", "b3_index.json")
n_orig = n_ext = n_eq = 0
if os.path.exists(idx_path):
    d = json.load(io.open(idx_path, encoding="utf-8"))
    for row in d.get("rows", []):
        if row.get("original"): n_orig += 1
        if row.get("extended"): n_ext += 1
        if row.get("equal_cost"): n_eq += 1

L = []
L.append("# Issue #21 交付索引")
L.append("")
L.append("分支 `research/airborne-mission-fsaf-benchmark` ｜ 更新 " + time.strftime("%Y-%m-%d %H:%M"))
L.append("")
L.append("两个工作包：**A**（RCAIDE 737-800 空中多段任务评价器）与 **B**（FSAF 高预算复现，逐图交付 B01–B13）。")
L.append("")
L.append("## A 工作包：737-800 空中多段任务评价器")
L.append("")
L.append("| 阶段 | 报告 | 状态 |")
L.append("|---|---|---|")
A_ROWS = [
    ("A0 契约冻结", "issue21/A_reports/report_h2_A0.md"),
    ("A1 质量与推力链打通", "issue21/A_reports/report_h2_A1.md"),
    ("A2 基准算例（7 段 / 926 km）", "issue21/A_reports/report_h2_A2.md"),
    ("A3 扰动矩阵（18 算例）", "issue21/A_reports/report_h2_A3.md"),
]
for nm, dst in A_ROWS:
    p = os.path.join(HERE, dst.replace("issue21/", "issue21/"))
    L.append("| %s | %s | 已交付 |" % (nm, lnk(dst, os.path.basename(dst))))
L.append("")
L.append("图 A2-1..A2-6（6 张）与 A3-1/A3-2（2 张），均含 PNG+PDF，见 `issue21/A_figures/`；表与数据见 `issue21/A_tables/`、`issue21/A_data/`。")
L.append("")
L.append("**可调用接口**：`issue21/A_scripts/a_eval.py`，返回 `valid/feasible/objective_fuel_kg/failure_codes/constraint_margins`，每次调用追加台账 `a_eval_ledger.jsonl`。")
L.append("")
L.append("## B 工作包：FSAF 高预算复现（B01–B13 逐图）")
L.append("")
L.append("| 类型 | 完成度 |")
L.append("|---|---|")
L.append("| 原论文预算图（T=100 GP / T=80 黑盒，n=100/200 独立配对实例） | **%d/13** |" % n_orig)
L.append("| 扩展 horizon 图（GP T=200 / 黑盒 T=160） | **%d/13** |" % n_ext)
L.append("| 等总预算图（B=500 次真实调用/任务/臂） | **%d/13** |" % n_eq)
L.append("")
L.append("逐图链接见 " + lnk("research/issue21/tables/B_delivery_index.md", "B_delivery_index.md") + "。")
L.append("")
L.append("**B 报告**：" + lnk("research/issue21/B_reports/report_h2_B3_full.md", "report_h2_B3_full.md") + "（含论文 Table 2 逐格对账、paired Wilcoxon、扩展/等成本口径）。")
L.append("")
L.append("## 复现环境")
L.append("")
L.append("| 项 | 值 |")
L.append("|---|---|")
L.append("| 上游 FSAF | `pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae` |")
L.append("| 主权重 | 自训 1000 轮，`weights_999` sha256 `4b07c85eb8ff5a6d73fdc1bc981b63a7d7491310608a17ef130c4e6d49bcc50a` |")
L.append("| 评测权重 | `weights_710`（论文协议 checkpoint），5-shot 适配 |")
L.append("| Python | 3.11.17 / torch 2.8.0+cu128 / GPy 1.13.1 / gym 0.17.1 |")
L.append("| GPU | RTX 5060 8 GB（sm_120） |")
L.append("")
L.append("## 口径说明")
L.append("")
L.append("1. **三口径并存**：`raw`（上游原指标，可为负）/ `audit`（离散参考最优，保证 ≥0）/ `author`（作者 R\_best 修正，即论文 Table 2 口径）。")
L.append("2. **负 simple regret 不是 bug**：上游 `function_gym.get_reward` 的 `y_max` 只在离散候选集上取，连续域可更高。")
L.append("3. **等预算计费**：`B = n_init + 适配开销 + T`；FSAF 5-shot 适配按 250 次调用计入；MetaBO-T 的 100 轮 PPO 微调（30,000 采样）超出 500 预算，标「该预算不可执行」并另列真实成本。")
L.append("4. **配对性**：同一 `env_seed` 下所有臂任务序列与初始点完全相同，故用配对 Wilcoxon。`d = FSAF − 对手`，`d>0` 表示 FSAF 更差。")
L.append("")
txt = chr(10).join(L)
io.open(OUT, "w", encoding="utf-8").write(txt)
print("[ok]", OUT, len(txt), "chars", "| B:", n_orig, n_ext, n_eq)