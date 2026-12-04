# Issue #20 执行产物（分支 `research/issue20-fsaf-737`）

本目录是 GitHub Issue #20 两个工作包的全部交付物。所有数值均来自本轮实机运行，非历史摘要。

## 目录结构

```
research/issue20/
├── fsaf_reproduction/        # 第一步：FSAF 作者基准复刻
│   ├── report.md             # 《FSAF 基准复现报告》（含论文参考值/复现值/偏差/解释对账表）
│   ├── environment.txt       # 环境快照（版本、硬件、上游固定点、获取方式）
│   ├── scripts/              # 可复跑脚本（训练 / 黑盒评测 / GP 评测 / 5-shot 适配 / 出图 / 对账）
│   ├── data/                 # 原始 JSON + 逐种子轨迹 CSV + 汇总表
│   └── figures/              # 收敛曲线、训练曲线
└── boeing737_check/          # 第二步：RCAIDE 波音 737-800 全任务剖面校核
    ├── report.md             # 《RCAIDE 波音 737-800 全任务剖面分析可行性校核报告》
    ├── scripts/              # 基准运行 / 数据提取 / 指标计算 / 出图 / 重复与扰动
    ├── data/                 # 逐段状态点 CSV、总账、质量分解、诊断、重复与扰动 diff
    └── figures/              # 高度-航程、质量-航程、累积油耗-航程、逐段耗油
```

## 两步结论（摘要）

### 第一步：FSAF 复刻 → **部分复现**

- 上游固定点 `pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae`；独立 venv（`env2`）记录全部版本与 P1–P6 兼容补丁。
- 自行训练 59 轮（论文 1000 轮）得到 `weights_59`；仓库内**没有**作者发布的 FSAF 权重，故「作者权重推理」路线不可行，只走自行训练复现。
- 论文 Table 2 八格对账：论文里 FSAF 夺冠 4 格（EI 4 格），复现中 FSAF 夺冠 **0 格**（EI 6、PI 1、MES 1）；平均 Spearman ρ = **0.500**。黑盒五函数 FSAF 平均排名 4.20/5。
- 归因（有对照实验支撑）：训练量 20→59 轮，STYBLINSKI 中位 regret 改善 **129×**；5-shot 适配后 STYBLINSKI 改善 **118–298×**、ackley 23.6×。⇒ 差距主因是「训练不足（35×）+ 适配缺失 + 单进程降级」，而非算法方向错误。
- 未覆盖：MetaBO / MetaBO-T / TAF-ME 基线、`HPO_data/` 的 5 个真实任务（198 个 pkl 未下载）、论文 100–200 seeds（本机 10–20）。

### 第二步：737-800 全任务剖面校核 → **不能直接作为单目标油耗优化评价器**

- 固定 `tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py @ ec65e5a9`，实际调用 `missions.base_mission.evaluate()`，11 段全部返回，单次 146–150 s。
- 总账：起始 79000.00 kg → 落地 47706.11 kg；耗油 **31293.89 kg**；总航程 **9088.35 km**（4907.32 nmi，含地面滑跑）；时长 40752.66 s；逐段闭合误差 0.0。
- 三条硬伤：① 质量账缺口 **14468.37 kg**（Weights 分析覆盖了 vehicle_setup 的 OEW/燃油）；② 燃油账差 **−13647.81 kg（−43.61%）**；③ Breguet 可飞 6565.11 km vs 设定 7370 km（缺 **804.89 km / 10.92%**，缺油 1800.75 kg）。
- Landing 段**必报不收敛**（806 s / 48.5 km / 12 次速度变号，理论减速时间 31×）；payload 与 max_takeoff 是死参数；RCAIDE 1.5.0 无储备燃油建模。
- 结论：**不能直接使用**；按报告 13.3 的三项改造（切断 Weights 覆盖、剔除/修复 Landing、重选优化变量）后可作相对比较型评价器，不可作绝对值型。

## 复跑方式

两个工作包的完整命令、参数与环境变量见各自 `report.md` 的「附录 A：复现命令」。
注意：FSAF 侧任何导入 GPy/matplotlib 的命令都必须前置
`MPLCONFIGDIR=D:/RCAIDE/research/fsaf_reproduction/_mplcfg`。

## 数据可信度

- FSAF：所有 JSON 为脚本直接落盘，逐种子轨迹 CSV 由同一 JSON 导出；未做任何人工改写。
- 737：`baseline_segments.json` 为 `evaluate()` 返回值序列化；重复运行 bit-identical。
- 两份报告均在「未覆盖 / 未核实」处显式标注，不从历史摘要补数字。
