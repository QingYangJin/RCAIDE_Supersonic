# Issue #20 执行产物（分支 `research/issue20-fsaf-737`）

本目录是 GitHub Issue #20 两个工作包的全部交付物，覆盖**四轮**执行：

- **第一轮**（issuecomment-7421098305 / 7421101309 / 7421103852）：FSAF 部分复现（59 轮）+ 737 全任务剖面校核初版。产物见 `fsaf_reproduction/report.md`、`boeing737_check/report.md`。
- **第二轮 ISSUE20-H2**（issuecomment-7435563866 / 7438504878 / 7441878552 / 7444449959 / 7444813422）：FSAF「加强元训练 + 核心机制完整复现 → 核心机制验收 → 原版基准性能对照」，并行 RCAIDE 官方教程核查 B0–B3。产物见 `report_h2_A0/A1/A2/A3.md`、`report_h2_B0/B1/B2/B3.md`、`report_h2_B_summary.md`。
- **第三轮（补齐遗留缺口 D5/D6/D9/D11）**（issuecomment-7457678176）：① 自写 socket 并行 PPO 适配层把 **MetaBO-T** 纳入 Table 2 对账（13 格 × 100 轮迁移微调 + 13 格评测）② **FSAF 适配步数 li=0..5 全扫**（GP 8 格 × 6 档）③ **严格等预算对照**（T=200/350 重跑 EI/PI/GP-UCB）。产物见 `report_h2_A3.md` 的 3.2/3.4/3.5/3.6 节与 `data/a3_tab_li_sweep.md`、`data/a3_tab_d56.md`、`data/metaboT_v2_summary.json`。
- **第四轮（收尾：补齐 D2）**（issuecomment-7460564401）：**跨 seed 方差的 300 轮版本**——3 个独立 seed 各 300 轮全部跑完（与主训练同配置、仅 seed 不同，单 seed 约 2.9 h；末段 avg_ep_reward 跨 seed mean=395.00 / sd=52.92 / CV=13.4%），至此 A1 第 6 项验收（3 seed x 300 轮）由「短程」转为「完整」，D1–D11 全部偏差项闭环，仅余 D5/D6 的预训练成本摊销属口径说明。产物见 `report_h2_A1.md` 第 5 节与 `data/a1_seed_summary_300.md`。

所有数值均来自本轮实机运行，非历史摘要；每个数字都可由 `scripts/` 下的脚本从 `data/` 原始 JSON 重算。

## 目录结构

```
research/issue20/
├── README.md                      # 本文件
├── fsaf_reproduction/             # 第一步：FSAF 作者基准复刻
│   ├── report.md                  # 第一轮《FSAF 基准复现报告》
│   ├── report_h2_A0.md            # H2 · A0 环境/硬件/多进程/差异审计
│   ├── report_h2_A1.md            # H2 · A1 加强元训练（1000 轮目标）
│   ├── report_h2_A2.md            # H2 · A2 核心机制验收（M1–M5）
│   ├── report_h2_A3.md            # H2 · A3 原版协议下的八臂性能对照
│   ├── a3_protocol_frozen.md      # 三口径评测协议冻结文档
│   ├── environment.txt            # 环境快照（版本、硬件、上游固定点、获取方式）
│   ├── scripts/                   # 可复跑脚本（训练 / 评测 / 适配 / 对账 / 出图 / 一键刷新）
│   ├── data/                      # 原始 JSON + 逐种子轨迹 CSV + 汇总表 + 论文对账表
│   └── figures/                   # 收敛曲线、训练曲线、四张 A3 对比图
└── boeing737_check/               # 第二步：RCAIDE 波音 737-800 全任务剖面校核
    ├── report.md                  # 第一轮校核报告
    ├── scripts/                   # 基准运行 / 数据提取 / 指标计算 / 出图 / 重复与扰动
    ├── data/                      # 逐段状态点 CSV、总账、质量分解、诊断、重复与扰动 diff
    └── figures/                   # 高度-航程、质量-航程、累积油耗-航程、逐段耗油
```

> B0–B3 的官方环境脚本、官网素材与对照数据位于本地 `research/boeing737_official/`，其报告 `report_h2_B0/B1/B2/B3.md` 与汇总 `report_h2_B_summary.md` 已同步到本分支的 `fsaf_reproduction/` 同级目录（见分支文件树）。

## 第二轮（ISSUE20-H2）结论摘要

### A0 环境与差异审计（通过）

- 硬件：RTX 5060（8 GiB / sm_120）、32 逻辑核、31.1 GiB RAM、Windows 10.0.26300。装 `torch 2.8.0+cu128`（cu128+ 是 sm_120 的必要条件）。
- **沙箱下 `multiprocessing` 的 Queue / Pipe / Pool 全部 `PermissionError(13)`**（spawn 在 `reduction.py:79 _winapi.DuplicateHandle` 报 WinError 5）。可行替代：`subprocess` + 127.0.0.1 socket 长度前缀 pickle 帧协议。
- 论文 Table 1 的 11 项超参数与上游**全部一致**；唯一实质差异是**任务 lengthscale 分布**（论文三个固定窄区间 vs 上游 `lengthScale=[0.1,0.2,0.3,...]` + 0.05–0.6 + switch_task ±0.03）。
- **checkpoint 不可等价续训**：`store_weights` 只写 `pi.state_dict()` + `theta`，不含 optimizer / replay buffer / RNG。

### A1 加强元训练（1000 次迭代已跑完，数值健康）

- 自建并行训练器 `run_train_fsaf_parallel.py`（subprocess + socket 帧协议，P1–P8 补丁）实测 **4–4.5× 加速**（串行 ≈136 s/轮 → 并行 ≈30–36 s/轮）。
- 目标 `n_iterations=1000`（论文值）**已完整跑完**：末轮 `n_iters` = 999（`n_optsteps` = 1000、`n_timesteps` = 128000 = `max_steps`），耗时 10.1 h；保留 100/300/500/710/999 五档快照；`n_timesteps` 进度、`n_optsteps`、元损失、回报、`nan_inf` 全程监控。
- 数值健康：101 个 checkpoint 全覆盖 0–999，**NaN/Inf 命中 0，n_bad 恒 0**；`avg_ep_reward` 强震荡（非单调），**不得用单点判收敛**，报告给出多指标判据。
- **跨 seed 复验（D2，已闭环）**：3 个独立 seed 各 **300 轮**（与主训练同配置、仅 seed 不同）全部跑完，末段 avg_ep_reward（末 10 个 checkpoint 均值）跨 seed **mean=395.00、sd=52.92、CV=13.4%**，range=[334.36, 431.83]（n=3）；逐 seed：seed1=418.81、seed2=334.36、seed3=431.83。

### A2 核心机制验收（通过 5/5）

- M1 任务分布 / M2 内层梯度 / M3 SVGD 粒子 / M4 适配 / M5 闭环，逐条给出源码入口、配置与运行证据（`report_h2_A2.md` 的机制表）。
- theta A/B/C 三组决策轨迹互不相同 ⇒ theta 参与决策、适配后改变决策；内层 20 个参数全有非零梯度（`grad_norm_total ≈ 4.855`）而 pi 指纹不变；5 个粒子近乎正交（余弦 0.081–0.091）。
- 适配链：`metaAdapt(iter=5, shot=5)` 每轮 theta 的 sha256 都变，`n_optsteps` 恒 0、`losses` 长度恒 0 ⇒ ML 分支只更新 theta、不优化 pi。

### A3 原版基准性能对照（基座通过；主表 185 个作业 + 1000 轮末轮档 46 个，累计 231 个成功作业 0 失败；八臂满配）

- 官方协议复刻：GP 八格 `{Matern-3/2, RBF} × {3D,5D}` + `SM[0.3,0.6,0.9] × {3D,5D}` + `SM[0.2,0.4,0.8] × {3D,5D}`，T=100 / n_episodes=100 / n_workers=10 / n_init=10 / env_seed_offset=100 / local_af_opt=True；黑盒五函数 T=80 / n_episodes=200。
- 八臂：FSAF / iclr2020_MetaBO（作者 1200 轮权重）/ **MetaBO-T（自写 socket 并行 PPO 适配层，13 格 × 100 轮迁移微调）** / TAF-ME（仓库 pkl）/ EI / PI / GP-UCB / MES。
- **负 simple regret 不是 bug**：`y_max` 只在离散候选集上取，连续域可更优。冻结三口径 **raw / audit / author**；论文口径 `author` 用作者 `plot_results.py` 的 **R_best 逐 episode 全臂共享平移**（不改相对排名）。
- **GP Table 2 对账（author 口径，710 轮档 + 5-shot 适配，八臂满配含 MetaBO-T）**：8 格全部可对账；**1 格 Spearman ρ = 1.000（RBF_3D）、1 格 ∈ [0.8,1.0)（Matern32_3D 0.964）、6 格 < 0.8（RBF_5D 0.741、SM0306_3D 0.679、Matern32_5D 0.679、SM0306_5D 0.643、SM0204_5D 0.571、SM0204_3D 0.321）**；论文最优 AF 与复现最优 AF 一致的格数 4/8。经典 AF 子序 6/8 格与论文一致。低 ρ 格的最大位次变动多在 FSAF，但**训练量已与论文对齐**（710 轮 + 5-shot 适配），因此不能归因于训练不足，更可能来自任务 lengthscale 分布差异（见 A1 报告 1.1）与随机种子。注：MetaBO-T 进表后 ρ 较六臂/七臂口径下降（RBF_3D 仍 1.000），这是**如实反映**，未做任何口径挑选。
- **黑盒五函数（710 轮档，八臂）**：论文外基线 **TAF-ME 在 3/5 个函数上夺冠**（ackley / DIXON / POWELL；Styblinski-Tang 由 MetaBO 夺冠，egg_2D 由 EI 夺冠）；FSAF 名次 4/8/2/2/2。断言 C2（MetaBO 平滑函数好、多局部极差）与 C3（最优 AF 随函数族变化）成立；**C1（FSAF constantly best）部分成立**（4/5 格进入前半 = 名次 ≤ 4/8：Styblinski 4、ackley 2、DIXON 2、POWELL 2；egg_2D 第 8 落在后半）；C4（GP）成立；C5 部分成立。

### B0–B3 RCAIDE 官方教程核查（737 全任务剖面：**暂不可用**）

- **B0 通过**：官网 notebook 抽取脚本在**独立官方环境**（`RCAIDE-LEADS 1.5.0` wheel，PyPI 原件）原样跑通，11/11 段无警告。但官网 notebook 标注的「11/11 segs [00:04]」**不可复现**（实测 evaluate 238.59 s / 全脚本 678.96 s）。官方示例自身打印 `Computed payload weight is greater than maximum payload weight`，Weights 结果 Fuel −0.00 ⇒ **官方示例本身未过质量闭合**。
- **B1 通过（发现机制级硬伤）**：RCAIDE 1.5.0 `mass_properties.py:179-196` 的覆盖链 —— `overwrite_operating_empty_weight=True` 时 OEW 被 Weights 结果替换，`fuel==0` 时按 `max_takeoff − (OEW + payload)` 回填，而 `takeoff` 非 None 时**不再重算总质量** ⇒ 输入质量与求解质量脱钩（repo 版缺口 **14468.37 kg**）。官方脚本的 `fuel_tank.internal_volume` **在 1.5.0 中不是有效属性**（只认 `volume_properties.net_volume`）⇒ 燃油箱体积恒 0，「Fuel −0.00」是 API 迁移遗留 bug。OEW 62746.40 + max_fuel 20897.00 = 83643.40 > MTOW 79015.80（**输入自洽性硬伤 4627.60 kg**）。`cargo` 与 MTOW/takeoff 为**死参数**。
- **B2 通过（核查完成，结论为不通过物理验收）**：Landing 段三重根因 —— ①法向力 `N = -(W + L)` **无非负钳位**（16 点中 14 点 N<0 ⇒ 摩擦变前牵引）②`reverse_thrust` **从未启用**（真开关在 `Network.py:304`，全程正推力 48–80 kN）③15 个内部速度为自由未知量，只锁首点与末点一个误差约束 ⇒ 速度在 78–84 m/s 震荡、时间膨胀到 3108 s。三档修复实测：`fix_rev` 把 N<0 从 14 点降到 2 点、`fix_nclamp` 降到 0 点但触发不收敛并出现负速度 ⇒ **单点修复不足**。核心论证：**「残差满足到机器精度」≠ 物理验收通过**（没有方程禁止 N<0 或速度非单调）。
- **B3 部分通过（并正式撤回第一轮的一条结论）**：`fuel_consumption` 字段是**累积油耗**而非瞬时流量（源码 `thrust.py` 里是积分矩阵乘 `mass_rate`），独立积分必须用 `mass_rate` 对 `time` 做 trapezoid。**撤回第一轮「燃油账差 −13647.81 kg / −43.61%」**；修正后两版燃油账自洽（repo 相对误差 7.25e-4、official 1.44e-4）。复跑 bit-identical；扰动实验显示 `distance` 真实进入求解，而 `cargo` 与 `mtow` 逐位相同（死参数确证）。
- **汇总裁决（`report_h2_B_summary.md`）**：**737 全任务评价暂不可用**，三条独立理由（Landing 不过物理核查 / 质量输入链不自洽 / cargo+MTow 死参数）。最小修复清单 5 项：①切断 Weights 覆盖（`overwrite_operating_empty_weight=False` + `update_fuel_mass=False`）②修复油箱建模 ③修 Landing（单参数减速律 + `N=max(N,0)` + `reverse_thrust=True` + `elapsed_time ∈ [10,60] s`）④统一剖面定义 ⑤重建质量/载荷灵敏度通路。

## 复跑方式

两个工作包的完整命令、参数与环境变量见各自 `report.md` / `report_h2_*.md` 的附录。

- FSAF 侧任何导入 GPy/matplotlib 的命令都必须前置 `MPLCONFIGDIR=D:/RCAIDE/research/fsaf_reproduction/_mplcfg`。
- **一键刷新**：`cd research/fsaf_reproduction && PYTHONIOENCODING=utf-8 MPLBACKEND=Agg ./env2/Scripts/python.exe refresh_all.py`（19 步幂等刷新全部表/图/报告数字）。
- **回执正文生成**：`cd research/fsaf_reproduction && PYTHONIOENCODING=utf-8 PREV_COMMENT=<上一条回执 id> ./env2/Scripts/python.exe write_h2_report3.py 第N轮`（从产物现场生成，不手抄数字）。
- 737 官方环境复现：`research/boeing737_official/` 下的 `env_off` 独立 venv + `Boeing_737_800_official.py`（cwd 必须 `run/VnV/Vehicles` 且需放 4 个 `transonic_wing_*_section_airfoil.txt`）。

## 数据可信度

- FSAF：所有 JSON 为脚本直接落盘，逐 episode 轨迹 CSV 由同一 JSON 导出；未做任何人工改写；表/图由 `refresh_all.py` 从原始 JSON 现场重算。
- 737：`baseline_segments.json` / `official_segments.json` 为 `evaluate()` 返回值序列化；重复运行 bit-identical。
- 所有报告均在「未覆盖 / 未核实」处显式标注，不从历史摘要补数字；**第一轮被推翻的结论已在 B3 与第二轮回执中正式撤回**。