# CMTE#2 执行计划（CMTE 算法优势验证：元训练增强、稳健融合与路线 A/B 三算法对照）

| 字段 | 值 |
| --- | --- |
| 任务编号 | `CMTE#2`（GitHub issue #18） |
| 议题链接 | https://github.com/QingYangJin/RCAIDE_Supersonic/issues/18 |
| campaign_id | `CMTE2` |
| 分支 | `research/cmte-2-advantage-validation` |
| base commit | `e8aacf780c12763b7ee8709d1ca1774793981f92`（CMTE#1 终点） |
| 独立工作树 | `D:/RCAIDE/.worktrees/cmte2-20261129` |
| 实现目录 | `research/concorde_metaopt/cmte2/` |
| 产物目录 | `results/cmte2/` |
| 总计费评价上限 | 100,000（独立规划，不结转 #17 剩余 2,720） |
| 状态 | RUNNING（S0 已 COMPLETED 128/512；S1 已 COMPLETED 0 次气动评价） |

状态纪律：本文件只记录工作机已经产生证据的部分。Issue 发布本身只代表 DISPATCHED；
未真正跑过的阶段一律写 NOT_STARTED，不得写成 RUNNING 或 COMPLETED。负结果如实写 NO_EVIDENCE / NEGATIVE_TRANSFER。

## 1. 本轮的科学问题

以元学习及其与迁移学习的协同为研究主体，核心比较**只有三个算法**：

- **CMTE**（双专家共同条件化 + 支持集留一收缩校准 + 排序门控融合）
- **基础条件化 Full MAML**（二阶）
- **基础条件化 JT**（监督预训练 + 支持集微调）

Sobol / 普通优化器只作非学习参考线，不再安排双 JT 或其他额外集成主实验。要验证的是
CMTE 相对两个单专家的**整体收益**，而不是强制获得正结果。

## 2. 与 CMTE#1 的不变量（逐位继承，代码断言）

1. 飞行条件 `mach = 0.2`、`altitude_m = 0.0`、`beta_deg = 0.0`；
2. 参考面积 358.25 m2，每次评价断言 `|Sref - 358.25| <= 1e-6`；
3. alpha 是任务输入，`alpha_solver_used` 恒为 `False`，禁止复用升力反解；
4. 目标 = `-CL`，升力恒等式 `L = q * Sref * CL` 每次复算；
5. 主搜索 4 维 `aspect_ratio / sweep_1 / span_location_2 / chord_ratio_2`，其余 10 个变量钉死基准；
6. 任务条件 = `(alpha_deg, fixed_spanwise_twist_deg)`，源域 alpha 3–7 deg / twist -1–1 deg，全域 alpha 2–8 deg / twist -2–2 deg；
7. 生产格架 20x10，抽查 24x12 与 28x14；不得人为隐藏任务条件、加噪或改目标造优胜。

旧 P2 / 旧 24 test 已揭盲，**只作历史诊断**，不用于调参、不再当新确认集。
本轮在原条件域中重新冻结 24 个新的物理条件组合（8 域内 / 8 近偏移 / 8 远偏移），
每个新 test 任务再生成 128 个新的封存查询设计。

## 3. 预算（独立 100,000，代码断言分项乘积与总和）

| 阶段 | 工作 | 计费上限 |
| --- | --- | ---: |
| S0 | 原任务 / evaluator 回归、必要数值冒烟 | 512 |
| S1 | 旧 source/val 复用、元训练与融合开发 | 0 |
| S2 | 24 新 test 任务 x 128 封存 query | 3,072 |
| S3A | 8 val x 4 臂 x 2 重复 x 64 | 4,096 |
| S3B | 8 val x 6 组 x 2 重复 x 96 | 9,216 |
| S4 | A 主实验：24 新 test x 4 臂 x 5 配对重复 x 64 | 30,720 |
| S5 | DE/PSO：6 预选新 test x 2 后端 x 4 臂 x 2 重复 x 128 | 12,288 |
| S6 | B 主实验：12 预选新 test x 6 组 x 3 重复 x 96 | 20,736 |
| S7 | A x B 另两组：12 x 2 x 3 x 96（复用 S6 匹配组） | 6,912 |
| S8 | 基准 / 最终候选 / 随机边界，多格架复验及几何 | 2,048 |
| R | 预登记修复、补采与必要复验 | 10,400 |
| **合计** |  | **100,000** |

`contract.validate_budget()` 实跑返回 100,000，`validate_budget_report()` 的 `sum_ok` 与 `formulas_ok` 均为 True。
S1 为 0 是设计承诺：本轮所有专家训练、融合选择、门控与策略开发全部复用 #17 已付费的 10,240 条 P1 标签，不再买任何气动评价。

## 4. 模块（`research/concorde_metaopt/cmte2/`）

| 模块 | 作用 | 测试 |
| --- | --- | --- |
| `contract.py` | CMTE2 契约：100,000 预算分项、设计空间、条件域、开发网格、验收阈值、状态词表 | `test_cmte2_contract.py` |
| `split.py` | 复用 32 源 + 8 验证任务，冻结 24 个**新** test 条件（与旧 test 零重叠） | `test_cmte2_split.py` |
| `experts_v2.py` | K=16→5 对齐的 JT / Full MAML 训练，动态 episode 重采、val 早停、五 seed | `test_cmte2_experts_v2.py` |
| `fusion.py` | 尺度一致的收缩校准（`s_train` 归一化）、lambda 网格、可拒绝弱专家 | `test_cmte2_fusion.py` |
| `metrics.py` | MSE/MAE/R2/Spearman/Kendall/Top-k 命中 | `test_cmte2_metrics.py` |
| `s1.py` | S1 开发：原配置复现、网格、五 seed 折外、lambda 扫描、门控权重 | `test_cmte2_s1.py` |
| `route_b.py` | 路线 B 重写：4096 候选池、候选×状态交互 MLP、on-policy+贪心分离、前缀/后缀元目标 | `test_cmte2_route_b.py` |
| `ledger.py` | CMTE2 账本：哈希链 + 分片 + 阶段 cap | `test_cmte2_ledger.py` |
| `s0.py` | 载体回归：重算 #17 P0 的 32 行 + 新条件冒烟 | `test_cmte2_s0.py` |
| `scripts/` | `run_s0.py` / `run_s1.py` / `run_route_b_probe.py` 等命令行入口 | — |

## 5. 里程碑与证据

| 里程碑 | 状态 | 证据 |
| --- | --- | --- |
| M0 接单与防重复 | COMPLETED | 远端 HEAD `d75348cf`，分支 `research/cmte-2-advantage-validation`，无 python 进程、无锁、无未提交产物 |
| M1 契约与切分冻结 | COMPLETED | `split_fingerprint = 6fc8a3642cdb509896960f115439b8340d2f0b937fabfbbaec57aef092e0a06e` |
| M2 载体回归（S0） | COMPLETED | charged 128/512，32/32 P0 行逐位复现（worst 0.0），96 条新条件全 VALID |
| M3 专家与融合开发（S1） | COMPLETED | 5 seed 折外，0 次气动评价，见 7.1 |
| M4 路线 B 元外循环 | PARTIAL | 外循环更新可测（参数位移 1.5227），但留出集贪心收益为**负**（-0.00183），见 7.4 |
| M5 新 test 封存（S2） | COMPLETED | charged 3,072/3,072，24 任务 x 128，n_valid 3,072 / n_failed 0，与旧 P2 零设计重叠，见 5.1 |
| M6a S3A 路线 A 开发矩阵 | COMPLETED | charged 4,096/4,096，64 轨迹，见 5.2 |
| M6b S3B 路线 B 开发矩阵 | COMPLETED | charged 9,216/9,216，96 轨迹，5,852.1 s；B0 GP-EI 参考臂压过全部学习组 0.9–1.2e-2 |
| M7a S4 路线 A 主矩阵 | COMPLETED | charged 30,720/30,720，480 轨迹；CMTE−JT 两端点恒 0.0，CMTE−MAML anytime +4.79e-03（p_holm 0.0005），判 PARTIAL，见 §11 |
| M7b S5 DE/PSO 稳健性 | COMPLETED | charged 12,288/12,288，96 cell；两后端下 CMTE 与 COND_JT 逐位相同，见 §12 |
| M7c S6 路线 B 主矩阵 | COMPLETED | charged 20,736/20,736，216 轨迹；主族两端点均未过阈值，判 NO_EVIDENCE，见 §13 |
| M7d S7 交互分解 | COMPLETED | charged 6,912/6,912，72 新 + 72 复用；B1 下初始化效应 +9.51e-03（超阈值），B0 下 +1.60e-03（未过），判 PARTIAL，见 §14 |
| M8 S8 与交付 | COMPLETED | S8 charged 2,048/2,048，四项检查全过（求解器逐位可复现、56 个 .vsp3 全在容差内），见 §15；R 余额 10,400 未被提款，A5 gate=GO 19/19 |

## 6. S1 读数（`results/cmte2/s1/s1_report.json`，sha256 `50b036ec…7ac3`，耗时 1,851.7 s，气动评价 0）

### 6.1 原配置复现（`s1_legacy.json`）

用 #17 的原配置（JT 600 步 / MAML 400 步 / K=16 / 固定 episode）重跑 4 折 32 任务：

| 指标 | 本轮复现 | #17 已发表 |
| --- | ---: | ---: |
| JT MSE | 4.8216338986452134e-06 | 4.8216338986452134e-06 |
| MAML MSE | 1.628603376502331e-04 | 1.628603376502331e-04 |
| 0.5 融合 MSE | 4.514433341900631e-05 | 4.514433341900631e-05 |
| MAML 胜出任务数 | 0 | 0 |
| fold_fingerprint | `9b4941ce2e5f725f` | `9b4941ce2e5f725f` |
| gate_fingerprint | `38ea92220b321161` | `38ea92220b321161` |

**逐位一致**，说明本轮训练与折外管线没有偷偷改变语义。

### 6.2 K 对齐（K=16 → 5）与真正的驱动因素

单折（fold 0，seed 7，400 元步）对照：

| 配置 | val 选择集 MSE | val 复核集 MSE |
| --- | ---: | ---: |
| K=5 | 2.7597e-04 | 1.3909e-04 |
| K=8 | 2.7595e-04 | 1.3959e-04 |
| K=16 | 2.7713e-04 | 1.4070e-04 |

→ **K=16→5 的「对齐」本身几乎不改变精度**（差距 < 1%）。真正起作用的是每步动态重采 support/query 与元步数：

| 配置 | val 选择集 MSE | 耗时 |
| --- | ---: | ---: |
| 400 元步 | 2.7597e-04 | 14 s |
| 2,000 元步 | 1.4961e-04 | 117 s |
| 5,000 元步 | 1.3607e-04 | 308 s |
| 10,000 元步 | 1.2011e-04 | 574 s |

内环网格（3 lr x 4 steps，K=5、400 元步）单调指向 **lr = 1e-2 / steps = 10**，
即 #17 的 `inner_lr=1e-2 / inner_steps=5` **不是过强而是偏弱**（与 issue §2.1 的假设相反，如实记录）。
冻结选择：JT 10,000 步、MAML 2,000 步 / inner lr 1e-2 / inner 10 步 / 64x64 / dynamic episode。

### 6.3 五 seed 折外（32 源任务、4 折、K=5、每任务 32 条 query）

| seed | JT MSE | MAML MSE | 0.5 融合 MSE | 选定 lambda |
| ---: | ---: | ---: | ---: | ---: |
| 7 | 1.877110e-07 | 1.519654e-04 | 3.837424e-05 | 1 |
| 19 | 2.298331e-07 | 2.297451e-04 | 5.818119e-05 | 1 |
| 43 | 1.507312e-07 | 2.218588e-04 | 5.611805e-05 | 1 |
| 71 | 1.973663e-07 | 2.337102e-04 | 5.915036e-05 | 1 |
| 101 | 1.989834e-07 | 2.273839e-04 | 5.696754e-05 | 1 |
| 均值 | **1.929250e-07** | **2.129327e-04** | 5.375828e-05 | — |

**MAML 与 JT 的误差比 1,103.7 倍**。K=5 适应后 JT 误差只降一半（adaptation gain 0.4953），
MAML 降 92.2% 后仍然远落后 —— 适应机制本身没坏，坏的是元学习在这条 6 维特征上的先验质量。

### 6.4 尺度修复与拒绝融合（160 = 5 seed x 32 任务）

| lambda_base | 融合 MSE | 平均权重 | 被拒任务数 | 同时优于两专家的任务数 |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 2.258293e-07 | 0.00621 | 0 | 20/160 |
| 1e-4 | 2.270817e-07 | 0.00640 | 0 | 20/160 |
| 1e-3 | 2.397302e-07 | 0.00766 | 20 | 17/160 |
| 1e-2 | 2.619518e-07 | 0.00427 | 138 | 4/160 |
| 0.1 | **1.929250e-07** | **0.0** | **160** | 0/160 |
| 1（选定） | **1.929250e-07** | **0.0** | **160** | 0/160 |
| #17 原规则（物理尺度） | 2.007404e-05 | 0.3076 | 0/160 | 0/160 |

读数（必须如实披露）：

1. 尺度修复是**真实有效**的：`s_train` 归一化把 `lambda/mean(d^2)` 从 1e6 量级拉回 1e1 量级，
   权重不再被正则钉死在 0.31；
2. 但尺度一致之后，**留一风险门把 160/160 个任务全部拒了**，选定 lambda=1 的「融合」
   等价于**完全退回 JT**（平均权重恰为 0.0）；
3. 因此 1.929e-07 优于 #17 原规则 2.007e-05 的 104 倍，**来源是拒绝融合、不是融合增益**；
4. 五个 seed 独立选参全部落在 lambda=1（最大收缩档），没有 seed 选择中间档。

→ 结论：**在 K=5 的折外预测上，没有任何证据支持 MAML 对 JT 有增量**（NO_EVIDENCE）。
这不阻断确认性矩阵：S4/S6 仍按锁定协议跑真实优化指标，允许最终结论为 NO_EVIDENCE 或 NEGATIVE_TRANSFER。

### 6.5 门控权重（源任务折外，9 维特征）

`w0` 均值 0.3140，范围 0.2927–0.3375（五个 seed 的均值在 0.305–0.314 之间），
门控拟合终损 0.14408，`fit_mse_jt` 1.877e-07 与 `fit_mse_fused` 1.488e-05 —— **门控把权重压在 JT 侧**，
与 6.4 的拒绝结论互相印证。

## 7. 路线 B 元外循环（S1 开发探针，`results/cmte2/s1/route_b_probe.json`）

在 8 个真实 source 任务的已付费标签上（离线回放池 = 已付款标签集，`pool_kind = LABELLED_OFFLINE_POOL`）：

| 指标 | 数值 |
| --- | ---: |
| 外层步数 x 每批任务 | 60 x 4 |
| 前缀 / 后缀步数 | 16 / 32 |
| 参数位移范数 | 1.5227 |
| 外层回报（前 10 步均值 → 后 10 步均值） | 595.86 → 597.00 |
| 梯度范数（首 / 末） | 24.06 / 15.98 |
| 留出 4 任务贪心 best CL（未训练 → 训练后） | 0.261825 → 0.259998（**-0.001827**） |
| 同上，去掉 warm start 只算策略选点 | 0.261237 → 0.257244（**-0.003993**） |

读数：元外循环**在数值上确实在工作**（参数被更新、梯度非零、外层回报上升），
但训练后的策略在留出任务上**反而更差**，而且差距在去掉 warm start 后更大。
这说明当前离线池只有 128 个候选、每步动作集 64，策略的可操作空间太窄，
外循环学到的是**对训练任务的过拟合**而不是可迁移的采集先验。
此项按 PARTIAL 记录：机制可达已证明，收益未证明。

## 8. 立即行动与门禁

1. 完成 S1 报告与 issue #18 首份回执（本文档与回执同批）；
2. 在 `split.py` 已冻结的 24 个新 test 条件上生成 S2 封存 query（3,072）；
3. 协议预注册 + 独立复核（A5 不可自签）后签 S3A/S3B GO；
4. S4–S7 只在预注册与 GO 之后启动，不因 S1 的负面读数调整比较口径。

## 9. 角色分工

| 角色 | 职责 | 本轮已产生的证据 |
| --- | --- | --- |
| Lead | 统一调度、防重复、预算与阶段 GO | 分支/工作树/账本、预算 JSON 求和 |
| A1 气动几何 | 复用评价器、新条件 split、几何交付 | S0 32/32 逐位复现、96 条新条件全 VALID |
| A2 元学习 | 强化 JT/MAML、K-shot、五 seed | S1 五 seed 折外、K 对齐表、内环网格 |
| A3 优化策略 | 校准与路线 A | 尺度修复对照、lambda 扫描、拒绝率 |
| A4 数据算力 | 路线 B 真实元策略与算力 | route_b 元外循环探针、on-policy/贪心分离 |
| A5 独立审查 | 科学/代码/统计审查（不可自签） | **NOT_STARTED**（本轮尚无独立执行者，如实披露） |
## 10. S2 与 S3A 读数（工作机实测，2026-11-29）

### 10.1 S2 新 test 封存（`results/cmte2/s2/s2_summary.json`，sha256 `01d2ff96…85a0`）

| 项 | 值 |
| --- | ---: |
| 计费 | 3,072 / 3,072 |
| 任务 x 每任务 query | 24 x 128 |
| n_valid / n_failed | 3,072 / 0 |
| 与旧 P2 重复 design key | 0 |
| CL 范围 | 0.069557 – 0.413825 |
| 耗时 | 614.8 s |

新 test 条件为 `split.py` 冻结的 24 个新物理条件（`tst2_01..24`，8 域内 / 8 近偏移 / 8 远偏移），
与 #17 的 24 个旧 test 条件零重叠；封存 query 只在评测器侧可见，本轮未参与任何选参。

### 10.2 S3A 路线 A 开发矩阵（`results/cmte2/s3a/s3a_summary.json`，64 轨迹，679.3 s）

charged 4,096 / 4,096，8 val x 4 臂 x 2 模型 seed x 64 次；n_valid 64、n_failed 0、账本 problems 为空。

每臂任务级均值（重复先在任务内平均）：

| 臂 | best CL | anytime 面积 |
| --- | ---: | ---: |
| SOBOL_BO（非学习参考） | 0.28251436298273297 | 0.2770251741612267 |
| COND_JT_BO | 0.2822686578289745 | 0.281446347855181 |
| COND_MAML_BO | 0.2821238835197935 | 0.27707720583126594 |
| CMTE_V2_BO | 0.2822686578289745 | 0.281446347855181 |

预注册主对比族（CMTE−JT / CMTE−MAML，8 任务配对，bootstrap 4000 + 符号置换 + Holm）：

| 指标 | 对比 | 均值差 | 95% CI | 胜/负 | p_holm |
| --- | --- | ---: | --- | ---: | ---: |
| best CL | CMTE−JT | 0.0 | [0, 0] | 0 / 0 | 1.0000 |
| best CL | CMTE−MAML | +1.447743e-04 | [−3.187274e-04, +5.979147e-04] | 5 / 3 | 1.0000 |
| anytime | CMTE−JT | 0.0 | [0, 0] | 0 / 0 | 1.0000 |
| anytime | CMTE−MAML | +4.369142e-03 | [+2.846873e-03, +5.942463e-03] | 8 / 0 | **0.0160** |

对 Sobol 的描述性对照：best CL 上 CMTE −2.457052e-04（3 胜 5 负，p_holm 1.0）、COND_MAML −3.904795e-04（2 胜 6 负，p_holm 1.0）；
anytime 上 CMTE +4.421174e-03（8 胜 0 负，p_holm 0.0240）、COND_MAML +5.203167e-05（4 胜 4 负，p_holm 0.9435）。

**关键机制读数（必须同时披露）**：

1. **CMTE 与 COND_JT 在 S3A 上逐位相同**（best CL 与 anytime 面积完全相同）。
2. 原因是**融合被完全拒绝**：16 条 CMTE 轨迹全部 `accepted=False / rejection_reason=REJECTED_LOO_RISK / fallback_to=JT / weight=0.0`，
   `n_zero_weight=16`、`n_unit_weight=0`。这与 S1 在源任务上选定 `lambda_base=1.0`（160/160 拒绝）一致，是同一机制在验证任务上的复现。
3. 因此 anytime 上 CMTE−MAML 的 +4.37e-03 实际是「JT 早于 MAML」，**不能记为 CMTE 的融合优势**；
   按 issue #18 §6「全部退回 JT 只能称稳健回退，不称 CMTE 独立优势」。
4. 最优设计来源：64 条轨迹里 35 条的最优来自前 16 个共享初始化点（index 5 出现 30 次、17 出现 19 次），
   其中 CMTE 16/16、COND_JT 16/16 的最优都来自初始化段，COND_MAML 3/16 来自初始化段、13/16 来自 BO 搜索段，SOBOL 16/16 来自搜索段。
5. 三学习臂的最优设计 key 与 SOBOL 的一致数为 0/8：16 点初始化一旦给定，各臂确实落在不同设计上。

判读：S3A 上 **学习臂没有超过 Sobol 的最终质量**（均值差为负、区间跨 0）；
**anytime 早期质量上 CMTE(≡JT) 显著优于 Sobol**（+4.4e-03，p_holm 0.024）；
但**没有任何证据表明双专家融合带来了超出单 JT 的增量**（CMTE−JT 恒为 0）。

## 11. S4 主矩阵读数（工作机实测，`results/cmte2/s4/s4_summary.json` + `s4_analysis.json`）

charged 30,720 / 30,720；480 条轨迹（24 test 任务 x 4 臂 x 5 模型 seed）；budget 64；
`optimisation_seed=20261129`（全臂共享，只变模型 bundle）；账本 problems 为空；30,720 条 history 行全部 VALID。

每臂任务级均值（重复先在任务内平均）：

| 臂 | best CL | anytime 面积 |
| --- | ---: | ---: |
| SOBOL_BO（非学习参考） | 0.28087095 | 0.27560018 |
| COND_JT_BO | 0.28183586 | 0.28091162 |
| COND_MAML_BO | 0.28118288 | 0.27611939 |
| CMTE_V2_BO | 0.28183586 | 0.28091162 |

预注册主对比族（CMTE−JT / CMTE−MAML，24 任务配对，bootstrap 4000 + 符号置换 + Holm）：

| 指标 | 对比 | 均值差 | 95% CI | 胜/负/平 | p_holm |
| --- | --- | ---: | --- | ---: | ---: |
| anytime | CMTE−JT | 0.0 | [0, 0] | 0 / 0 / 24 | 1.0000 |
| best CL | CMTE−JT | 0.0 | [0, 0] | 0 / 0 / 24 | 1.0000 |
| anytime | CMTE−MAML | **+4.792233e-03** | [+3.916604e-03, +5.758875e-03] | 24 / 0 / 0 | **0.00050** |
| best CL | CMTE−MAML | **+6.529787e-04** | [+2.902411e-04, …] | — | **0.00550** |

对 Sobol 的描述性对照：anytime **+5.311437e-03**（[+4.467269e-03, +6.131522e-03]，24 胜 0 负）、
best CL **+9.649027e-04**（[+5.701185e-04, +1.394121e-03]，19 胜 5 负）。

**冻结级联结论：`PARTIAL`**。理由串原文：
`only part of the primary family clears the anytime threshold; failing: CMTE_V2_BO - COND_JT_BO`。
`integrity_problems` 为空。

**关键机制读数（必须同时披露）**：

1. **CMTE 与 COND_JT 在 S4 上逐位相同**（best CL 与 anytime 面积完全相等，24 任务全部打平）。
   `weight_diagnostics`：**120/120 条 CMTE 轨迹 `accepted=False`、`REJECTED_LOO_RISK`、`fallback_to=JT`、`weight` 恒 0.0**。
   即双专家融合在 test 任务上被风控门 100% 拒绝，`CMTE_V2_BO` 的产物就是 `COND_JT_BO`。
2. **最优设计仍主要来自共享 16 点初始化**：480 条里 264 条最优落在 initial 段（`initial_fraction=0.55`）、216 条来自 BO 搜索段；
   分臂看 CMTE 120/0、COND_JT 120/0（init/search），COND_MAML 24/96、SOBOL 0/120。
   index 直方图：index 5 出现 215 次、index 17 出现 67 次、index 19 出现 63 次、index 24 出现 37 次。
3. **各臂最终买到的设计几乎不同**：与 SOBOL 的 best 设计一致数 CMTE 0/24、COND_JT 0/24、COND_MAML 3/24。

判读：CMTE 相对基础 MAML 在两个端点上都显著更好（anytime +4.79e-03、best CL +6.53e-04），
并且 anytime 超过预注册的 2.0e-3 实用性阈值；但**相对基础 JT 的增量严格为零**，
所以按冻结级联只能判 `PARTIAL`——本期证据支持「比 MAML 好」，不支持「优于最强单专家 JT」。

## 12. S5 DE/PSO 稳健性矩阵（`results/cmte2/s5/s5_summary.json`）

charged 12,288 / 12,288；96 个 cell（6 任务 tst2_06/02/05/07/12/13 x 4 臂 x seed 7,19 x DE/PSO），
elapsed 766.3 s，账本 problems 为空；96 个 cell 的 trace 共 12,288 行全部 VALID。

任务内两 seed 平均 best CL：

| 后端 | SOBOL | COND_JT | COND_MAML | CMTE |
| --- | ---: | ---: | ---: | ---: |
| DE | 0.29480250 | 0.29619816 | 0.29512562 | 0.29619816 |
| PSO | 0.29644196 | 0.29644196 | 0.29631401 | 0.29644196 |

**判读**：换后端不改变 S4 的结构性事实——DE 下 CMTE 与 COND_JT 仍逐位相同；
PSO 下四个臂几乎压平（三者逐位相同），说明这组 test 条件上 PSO 的 128 次评价预算足以把差异抹平。
S5 只作稳健性证据，不改 S4 判定。

## 13. S6 路线 B 主矩阵（`results/cmte2/s6/s6_summary.json` + `s6_analysis.json`）

charged **20,736 / 20,736**；216 条 rollout（12 个冻结 test 任务 tst2_01..08 + tst2_10/12/13/16 x 6 组 x 3 个联合重复 seed 7/19/43）；
elapsed 4,010.4 s；账本 problems 为空；每条轨迹 budget 96、检查点 16/32/48/64/80/96。
三个重复同时驱动模型 bundle 与 rollout 随机流（联合重复），策略体复用 S6 自训练的冻结参数
（META `2ac7828c0ed327e2` / SUP `679ce26f09b2ac10`，与 S3B 完全一致），reward scale 冻结为 0.014075。

任务级 12 任务 x 3 重复平均：

| 组 | mean best CL | mean anytime | n rollout |
| --- | ---: | ---: | ---: |
| B0 GP-EI 参考 | 0.29731079 | 0.29537560 | 36 |
| B1 JT 评分元学习 | 0.28859923 | 0.28741679 | 36 |
| B2 MAML 评分元学习 | 0.28813474 | 0.28724984 | 36 |
| B3 CMTE 评分元学习 | 0.28859923 | 0.28741679 | 36 |
| B4 CMTE 评分 + 监督模仿 | 0.29390129 | 0.28901163 | 36 |
| B5 CMTE 评分 + 冻结元策略 | 0.28701061 | 0.28701061 | 36 |

**预注册主族（两成员 Holm）**：

- CMTE − JT：anytime **+0.0**（p_holm 1.0，12 任务全平）、best CL **+0.0**（p_holm 1.0，12 平）；
- CMTE − MAML：anytime **+1.669409e-04**（6 正 0 负 6 平，p_holm 0.06548，未过 0.05）、
  best CL **+2.717894e-04**（5 正 0 负 7 平，p_holm 0.12447）；
- **结论 `NO_EVIDENCE`**，理由串 `no primary contrast reaches the frozen meaningful anytime area`；
  两个成员 `noninferior` 均为 true，但都没到 2.0e-3 的实用性阈值。

**描述性因子族（不进验收）**：B_META_VS_REFERENCE **−7.958813e-03**（p_holm 0.00375）、
B_META_VS_SUPERVISED **−1.594846e-03**（p_holm 0.00500）、B_META_VS_FROZEN +4.061790e-04（p_holm 0.09823）、
B_SCORE_JT_VS_CMTE +0.0（p_holm 1.0）、B_SCORE_MAML_VS_CMTE −1.669409e-04（p_holm 0.09823）。
即**越复杂的评分机制越差**：无模型评分的 GP-EI 参考臂在 2.0e-2 量级上压过所有学习组，
而 B3 与 B1 仍然逐位相同（门控在 216 条轨迹里全部回退到 JT）。

**来源披露**：best 来自共享 warm start **144/216（0.6667）**，来自采集 **72/216**；
与参照的 best 设计一致率 **1/60 = 0.0167**——说明各组的差别确实来自采集路径，而不是撞到同一个设计。


## 14. S7 初始化效应的 2x2 分解（`results/cmte2/s7/s7_summary.json` + `s7_analysis.json`）

charged **6,912 / 6,912**；72 条新轨迹（12 个冻结 test 任务 x 2 个新格 A1_B0/A1_B1 x 3 个联合重复 seed 7/19/43），
另复用 S6 的 **72** 条 A0 对照轨迹（A0_B0 ← B0_GP_EI_REFERENCE、A0_B1 ← B3_CMTE_SCORE_META，**未重新计费**）；
budget 96、检查点 16/32/48/64/80/96，账本 problems 为空。

2x2 设计：A0 = S6 的原始初始化（S6 内建 warm start），A1 = S7 用冻结 CMTE 预测器生成的 16 点**引导型**初始化
（5 个共享支持点 + 8 个模型引导 + 3 个多样性探索点）；B0 = 固定 GP-EI 参考策略（无模型评分），
B1 = CMTE 评分元采集策略。四个格的任务级平均：

| 格 | mean best CL | mean anytime | n rollout |
| --- | ---: | ---: | ---: |
| A0_B0 | 0.29731079 | 0.29537560 | 36 |
| A0_B1 | 0.28859923 | 0.28741679 | 36 |
| A1_B0 | 0.29714401 | **0.29697543** | 36 |
| A1_B1 | **0.29727349** | **0.29692791** | 36 |

**预注册主族（两成员 Holm，主要看 anytime）**：

- INIT_EFFECT_AT_B0（初始化效应在 GP-EI 策略下）：anytime **+1.599836e-03**（12 正 0 负 0 平，p_holm 0.00225）
  —— 显著但**低于 2.0e-3 的实用性阈值**；best CL **−1.667762e-04**（1 正 1 负 10 平，p_holm 1.0），noninferior=false。
- INIT_EFFECT_AT_B1（初始化效应在 CMTE 策略下）：anytime **+9.511123e-03**（**12 正 0 负 0 平**，p_holm 0.00225）
  —— 显著且**远超阈值**；best CL **+9.324558e-03**（12 正 0 负，p_holm 0.00225），noninferior=true。
- **结论 `PARTIAL`**，理由串 `only part of the primary family clears the anytime threshold; failing: INIT_EFFECT_AT_B0`。

**交互项（描述性，不进判定）**：anytime **+7.911287e-03**（12 正 0 负，p_holm 0.00225）、
best CL **+9.491334e-03**（12 正 0 负，p_holm 0.00225）——初始化与评分策略存在强正交互：
同一个 CMTE 引导初始化，在 GP-EI 策略下只值 +1.6e-3，在 CMTE 评分策略下值 +9.5e-3。

**来源披露**：A1 的 best 有 **64/72（0.8889）** 来自引导型 warm start、8/72 来自采集——
初始化几乎决定了整条轨迹的上界，这与 S4/S6 的 0.55/0.67 形成对照，是本阶段最强的结构性证据。


## 15. S8 复验阶段（`results/cmte2/s8/s8_summary.json` + `s8_analysis.json`）

charged **2,048 / 2,048**，304.5 s，四个格架（16,8）/（20,10）/（24,12）/（28,14）各一个 evaluator；
账本 problems 为空，`summary_of_rows.components` 的分量计费与冻结因子逐项相等，失败率 0.0。

| 分量 | 计费 | 行数 | CL 均值 |
| --- | ---: | ---: | ---: |
| ARM_BEST_MULTI_LATTICE | 192 | 192 | 0.28703854 |
| BASELINE_MULTI_LATTICE | 72 | 72 | 0.27980813 |
| RANDOM_BOUNDARY | 768 | 768 | 见 by_kind（RANDOM / BOUNDARY） |
| BOUNDARY_CORNERS | 384 | 384 | 0.23775316 |
| DETERMINISM_REPEAT | 192 | 192 | 0.28159655 |
| CROSS_LATTICE_EXTRA | 384 | 384 | 0.27714938 |
| FINAL_CANDIDATE_GEOMETRY | 48 | 48 个 .vsp3 | — |
| SPOT_CHECK_GEOMETRY | 8 | 8 个 .vsp3 | — |

**四项检查全过**（`s8_analysis.json` 的 `all_checks_passed = true`）：

- `deterministic_solver`：**65 个设计 x 2 次 `use_cache=False` 重评，最大 CL 偏差 0.0**（逐位可复现）；
- `geometry_within_tolerance`：**56 个 .vsp3 全部通过**，worst Sref 相对偏差 **0.0**、worst Bref 相对偏差 **1.27e-16**；
- `two_lattice_evidence`：576 对（24 任务 x 4 臂 x 2 格架 + 24 任务 x 16 设计 x 2 格架 的交叉比对）
  第二格架减主格架 **均值 +8.624235e-03**、区间 [−5.817634e-04, +2.470134e-02]；
- `budget_exact`：charged 恰 2,048。

**判读边界**：S8 是纯事后复验，`s8_analysis.json` 的 `decision_scope` 明确写死
「S8 不改变也不重推 S4/S6 的结论，判定在 S8 运行前已冻结，本分析仅作复验证据」。
两格架差值 +8.6e-03 说明 **20x10 的传播格架对 CL 有轻微低估**，但同一格架内的臂间比较不受影响——
S4/S5/S6/S7 的全部臂间对比都在同一格架内配对完成。


## 16. R 阶段收口（`results/cmte2/r/r_summary.json` + `book/r_withdrawals.jsonl`）

**R 储备从未被提款**：六项 allowance 全部按未使用实报，账面 `charged = 0`、`unused_total = 10,400`，
提款本 `r_withdrawals.jsonl` 为空（`n_withdrawals = 0`，链头为全零哨兵）。
三条使用规则在 r_summary 里显式记录为 true：先登记后执行（`registered_before_execution`）、
不得为追显著性而花（`not_for_significance`）、六项allowance 不可挪用（`allowances_not_fungible`）。

| 分量 | allowance | 已用 |
| --- | ---: | ---: |
| FAILED_ATTEMPT_REPLACEMENT | 2,048 | 0 |
| MECHANISM_DEVELOPMENT | 3,072 | 0 |
| NUMERIC_REPAIR_REVERIFICATION | 1,536 | 0 |
| S2_QUERY_GAP_FILL | 1,024 | 0 |
| S4_PAIRING_GAP | 1,536 | 0 |
| FINAL_REPLICATION | 1,184 | 0 |
| **合计** | **10,400** | **0** |

为什么不花：本战役的四个确认性阶段（S4/S5/S6/S7）全部一次性跑满冻结 cap，失败尝试 0 次
（`failed_attempts = 0`），没有任何「因求解器异常而需替换」的已计费尝试，也没有需要数值修补的读数；
按预注册 §5.3 的禁止条款，更不允许因为某个对比「差一点显著」而加跑重复。

## 17. 账本终态与 A5 全量独立复核（`results/cmte2/review/a5_audit.json`）

账本实读（`export_ledger.py` 重导后）：**178,432 行**、总计入费 **89,216 / 100,000**、余额 10,784；
链头 `bb9c6e05a508b96b1aced34641d9406c98938b1090789706154b7f4b25a4ba16`；`problems = []`。
计数器：`fresh_solver_evaluations = 38,231`、`cache_hits = 50,929`（两者之和 89,160 与计费额的差为
几何导出的 56 次计费尝试）、`failed_attempts = 0`。

| 阶段 | 冻结上限 | 已计费 |
| --- | ---: | ---: |
| S0 | 512 | 128 |
| S1 | 0 | 0 |
| S2 | 3,072 | 3,072 |
| S3A | 4,096 | 4,096 |
| S3B | 9,216 | 9,216 |
| S4 | 30,720 | 30,720 |
| S5 | 12,288 | 12,288 |
| S6 | 20,736 | 20,736 |
| S7 | 6,912 | 6,912 |
| S8 | 2,048 | 2,048 |
| R | 10,400 | 0 |
| **合计** | **100,000** | **89,216** |

**A5 独立复核：`gate = GO`，19 项检查全过，0 failed / 0 skipped。**

| 检查 | 结果 | 关键读数 |
| --- | --- | --- |
| LEDGER | ok | charged_total 89,216、problems 0、head `bb9c6e05…` |
| S0_REPRO | ok | 32 行逐位复现，worst_abs_delta **0.0** |
| S0_SMOKE | ok | 96 行全 VALID，worst Sref 偏差 5.68e-14 m²、worst 升力相对偏差 4.29e-16 |
| S2_SEALED | ok | 24 条件 x 128 = 3,072，无重复 |
| S2_VS_OLD | ok | 新旧 test 条件交集 0 |
| S3A_TRAJ | ok | 64 条、budget 64、problems 0 |
| S3B_TRAJ | ok | 96 条、budget 96、problems 0 |
| S3A_PRIMARY | ok | 重算 anytime 族 worst_abs_delta **0.0** |
| S3B_PRIMARY | ok | 重算主族与因子族 worst_abs_delta **0.0** |
| S4_PRIMARY | ok | 重算 CMTE−JT / CMTE−MAML worst_abs_delta **0.0** |
| S6_TRAJ | ok | 216 条、budget 96、problems 0 |
| S6_PRIMARY | ok | 重算主族 worst_abs_delta **0.0** |
| S7_FAMILY | ok | 三成员（含交互项）重算 worst_abs_delta **0.0** |
| S8_COMPONENTS | ok | 六分量行数与冻结因子逐一相等 |
| R_BOOK | ok | registered 0 = ledger charged 0，allowance 10,400 |
| BUDGET_JSON | ok | 11 阶段、S8 2,048、R 10,400、total 100,000 |
| LEAK | ok | 160 条件比对、24 个 test 条件全覆盖、problems 0 |
| CASCADE | ok | 288 例级联枚举与 `decision.classify` 判定一致 |
| DISCLOSURE | ok | 11 份 summary 均披露 evidence_scope / physics_validated |

**复核边界（必须与读数同时引用）**：A5 检查的是数值一致性、账本完整性与泄漏，
**不复核物理正确性**（VLM 载体本身的保真度不在检查范围内）；S1 的训练过程不可从交付复原；
S3A 与 S3B 的 anytime 面积口径不同（路线 A 为阶梯积分、路线 B 为六检查点等权均值），两报告不得混用。

