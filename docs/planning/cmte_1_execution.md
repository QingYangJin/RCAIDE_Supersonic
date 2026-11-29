# CMTE#1 执行计划（低速机翼条件化元学习集成）

| 字段 | 值 |
| --- | --- |
| 任务编号 | `CMTE#1`（GitHub issue #17） |
| 议题链接 | https://github.com/QingYangJin/RCAIDE_Supersonic/issues/17 |
| campaign_id | `CMTE1` |
| 分支 | `research/cmte-1-low-speed-wing` |
| base commit | `e60f481bc0c796aeddb6dc6838761169f7e5dcd4` |
| 独立工作树 | `D:/RCAIDE/.worktrees/cmte1-20261129` |
| 实现目录 | `research/concorde_metaopt/cmte1/` |
| 总计费评价上限 | 100,000 |
| 状态 | RUNNING（P0 冒烟进行中） |

状态纪律：本文件描述的是工作机已经产生证据的部分。发布动作本身只代表 DISPATCHED；
未真正跑过的阶段一律写 NOT_STARTED，不得写成 RUNNING 或 COMPLETED。

## 1. 目标与不变量

在 Ma = 0.2 海平面的低速机翼设计问题上，回答两个问题：

- 路线 A：把「条件化监督专家（JT）」与「条件化元学习专家（MAML）」做成共同条件化双专家集成，
  用支持集留一校准的收缩权重与排序外层门控融合，能否在 B = 64 的同等计费预算下
  稳定胜过两个单专家、双 JT 对照与 stacking 对照？
- 路线 B：把「前缀轨迹适应」训练成序贯采集策略，能否在 B = 96 的 anytime 面积上
  胜过不带元目标的监督策略？

不变量（全部由代码断言，不靠口头承诺）：

1. 飞行条件固定：`mach = 0.2`、`altitude_m = 0.0`、`beta_deg = 0.0`。
2. 参考面积固定 358.25 m2：每个几何在评价时断言 `|Sref - 358.25| <= 1e-6`，
   越界直接抛 `EvaluatorError`，不允许静默继续。
3. alpha 是任务输入：新增固定 alpha 直接评价入口，禁止复用旧的升力反解 `_alpha_for_lift`；
   记录里 `alpha_solver_used` 恒为 `False`。
4. 目标 = -CL：最小化 `objective` 等价于最大化 `CL`；升力恒等式 `L = q * Sref * CL` 每次复算。
5. 主搜索 4 维：`aspect_ratio`、`sweep_1`、`span_location_2`、`chord_ratio_2`；
   其余 10 个变量钉死在基准值。
6. 任务条件 = (alpha_deg, fixed_spanwise_twist_deg)；源域 `alpha 3–7 deg / twist -1–1 deg`，
   全域 `alpha 2–8 deg / twist -2–2 deg`。

## 2. 阶段矩阵与预算

| 阶段 | 上限 | 计算式 | 内容 |
| --- | ---: | --- | --- |
| P0 | 1,024 | solver+geometry+lattice+tasks pilot | 冒烟与标定（含首批 32–64 次受控冒烟） |
| P1 | 10,240 | 32*256+8*256 | 32 源任务 + 8 验证任务，每任务 256 预注册设计 |
| P2 | 3,072 | 24*128 | 24 测试任务，每任务 128 封存 query |
| P3 | 3,584 | 8*7*2*32 | 8 验证任务 × 7 臂 × 2 重复 × 32 评价（门控模型选择） |
| P4 | 53,760 | 24*7*5*64 | 24 测试任务 × 7 臂 × 5 主种子 × B=64（路线 A 主终点） |
| P5 | 9,216 | 6*2*3*2*128 | 6 任务 × DE/PSO × 3 方法 × 2 重复 × B=128 |
| P6 | 13,824 | 12*6*2*96 | 12 任务 × 6 策略组 × 2 重复 × B=96（路线 B 主终点） |
| P7 | 1,536 | 独立数值复验（预注册） | 各任务各臂最佳构型独立复验 |
| R | 3,744 | 预注册修补与失败重跑 | 机制开发与失败补偿 |
| 合计 | 100,000 | | |

预算由 `contract.validate_budget()` 双重校验：九个阶段求和等于 100,000，
且六个可分解阶段的因子乘积等于各自上限。账本 `ledger.assert_consistent()` 再次校验
「逐阶段求和 = 已计费总数」与「任何阶段都不超上限」。

计数项（11 个，与 issue §11 一致）：`evaluation_attempts_charged`、`fresh_solver_evaluations`、
`unique_task_design_lattice_attempts`、`valid_unique_labels`、`solver_internal_calls`、`cache_hits`、
`failed_attempts`、`offline_bank_lookups`、`training_wall_seconds`、`adaptation_wall_seconds`、
`total_wall_seconds`。

## 3. 数据划分（冻结）

| 划分 | 任务数 | 说明 |
| --- | ---: | --- |
| source | 32 | 折内训练专家与门控；4 折交叉拟合，每折 24 训 8 估 |
| val | 8 | 门控模型选择与超参选择 |
| test | 24 | 8 域内 + 8 近偏移 + 8 更远偏移，每任务 128 封存 query |

主种子 `7/19/43/71/101`；离线诊断 K ∈ {1, 3, 5, 10, 20}；门控主 K = 5。
划分由 `tasks.build_split(seed=20261129)` 确定性生成，`task_fingerprint` 记录每个任务的
`task_id | alpha | twist | split | stratum`。

## 4. 模块与职责

| 模块 | 作用 | 测试 |
| --- | --- | --- |
| `cmte1/contract.py` | 常量、阶段预算、状态词表、预算双重校验 | `test_cmte1_contract.py` |
| `cmte1/geometry.py` | 四段同值扭转的几何构建（VLM 真实使用 segment.twist） | `test_cmte1_contract.py` |
| `cmte1/ledger.py` | 先登记后结算的统一总账、哈希链、500 次不可变数据片 | `test_cmte1_contract.py` |
| `cmte1/evaluator.py` | 固定 alpha 直接评价，返回 `-CL`，断言 358.25 与 `L = q Sref CL` | `test_cmte1_evaluator.py` |
| `cmte1/tasks.py` | 32/8/24 划分、任务条件、4 维设计特征、Sobol/LHS 采样、折分配 | `test_cmte1_core.py` |
| `cmte1/experts.py` | JT 监督专家与 Full MAML 专家（共用 6 维特征） | `test_cmte1_core.py` |
| `cmte1/crossfit.py` | 4 折交叉拟合、折内归一化、折外预测 | `test_cmte1_core.py` |
| `cmte1/support_calibration.py` | 支持集留一（每点从冻结初始化重启）+ `w*` 收缩 | `test_cmte1_core.py` |
| `cmte1/gate.py` | 9 维白名单门控特征 + 回归/排序损失先验 | `test_cmte1_core.py` |
| `cmte1/route_a.py` | 7 臂初始化、16 点预算、BO 交接、anytime 检查点 | `test_cmte1_route_a.py` |
| `cmte1/route_b.py` | 6 组策略、前缀/后缀隔离、奖励加权 | `test_cmte1_route_b.py` |
| `cmte1/stats.py` | 任务级配对、Holm 校正、bootstrap、anytime 面积 | `test_cmte1_stats.py` |
| `cmte1/sine.py` | 正弦族复现（M0 要求） | `test_cmte1_sine.py` |
| `cmte1/p0_smoke.py` | P0 受控冒烟 32 次与 6 项检查 | `test_cmte1_p0_smoke.py` |
| `cmte1/p1_data.py` | P1 预注册栅格冻结、不可变分片、断点续跑 | `test_cmte1_p1_data.py` |
| `cmte1/structural_baseline.py` | 结构基线 `CL = a(x)α + b(x)twist + c(x)`（§6 要求同步评测） | `test_cmte1_structural_baseline.py` |
| `cmte1/arms.py` | 六个学习臂接成 `ArmPredictor`（含双 JT 与 stacking） | `test_cmte1_arms.py` |
| `cmte1/m1.py` | M1 管线：语料装载、4 折折外、门控先验、stacker 选择、全量重训 | `test_cmte1_m1.py` |
| `cmte1/stages.py` | P2/P3/P4 矩阵运行器与预算守卫 | `test_cmte1_stages.py` |
| `cmte1/p5_backends.py` | DE/PSO 后端一致性（种群同、只改初始化） | `test_cmte1_p5.py` |
| `cmte1/p6.py` | 路线 B 六组序贯采集（真求解器在环） | `test_cmte1_p6.py` |
| `cmte1/p7.py` | P7 独立数值复验（20x10 vs 28x14） | `test_cmte1_p7.py` |
| `cmte1/report.py` | 中文图 + CSV + 任务级配对统计 | `test_cmte1_report.py` |
| `cmte1/r_stage.py` | R 预留额度的事前登记与哈希链提款账本 | `test_cmte1_r_stage.py` |
| `cmte1/r_plan.py` | R 三批事前计划（三点格架 / 复制 / 间隙补采）与执行器 | `test_cmte1_r_plan.py` |
| `cmte1/kshot.py` | 离线 K=1/3/5/10/20 诊断（一次交叉拟合服务全部 K） | `test_cmte1_kshot.py` |
| `cmte1/p2_eval.py` | 用已付费的 P2 封存 query 评各臂的 test 集预测精度（不新增气动预算） | `test_cmte1_p2_eval.py` |
| `cmte1/geometry_export.py` | 各臂最优构型的可编辑 `.vsp3` 交付与 OpenVSP 回读复核 | `test_cmte1_geometry_export.py` |
| `cmte1/independent_review.py` | A5 独立复核：重走哈希链、重算配对、拒绝把缺失当通过 | `test_cmte1_independent_review.py` |
| `cmte1/scripts/audit_a5.py` | A5 第二遍独立审计：不 import 被审代码，裸算哈希链/配对/几何 sha256 | `test_cmte1_audit_a5.py` |
| `cmte1/delivery.py` | §11 补全批次：训练曲线、cost-to-target、成本口径、BO 状态重放、误差互补/门控/排序三图、几何固定链接 | `test_cmte1_delivery.py` |
| `cmte1/scripts/a4_readback.py` | A4 远端新目录回读（钉 IP 浅克隆 + 全量 sha256 对比 + 抽查与全量分开陈述） | 实跑产物 `review/a4_readback.json` |
| `cmte1/scripts/` | P0/P1/M1/各阶段/R/几何/报告/复核/交付/回读/收口命令行入口 | 由各阶段实跑验证 |

## 5. 里程碑与当前状态

| 里程碑 | 定义 | 状态 |
| --- | --- | --- |
| M0 | 新源码/预算/几何与任务合同 + CMTE 核心与正弦复现可运行 + P0 低速评价通过必要验证 | COMPLETED（P0 32 次真评价，6 项检查全过） |
| M1 | 真实低速 source 子集上训练 JT/MAML 及交叉拟合融合器，输出支持校准与强对照 | COMPLETED（32 source × 4 折，结果见 7.1 节） |
| M2 | 32/8 数据完成，P1 全部落地 | COMPLETED（P1 10,240 次全 VALID；P2 3,072 已封存） |
| M3 | 路线 A 全部 7 臂 × 5 种子 × 24 任务完成（P4） | COMPLETED（P4 charged = 53,760 恰好等于阶段额度，840 条轨迹全部落盘，账本 problems 为空，读数见 7.4 节） |
| M4 | 路线 B 全部 6 组完成（P6）与独立复验（P7） | COMPLETED（P5 9,216 / P6 13,824 / P7 1,536 全部等于阶段额度；P7 168/168 重复评价逐位相同；读数见 7.7 节） |

M0–M2 的具体验收证据见第 7 节；M3 在 P4 的 840 格全部落盘前不写任何完成声明。M4 之后 R 修复批、几何交付与 A5 独立复核的读数见 7.8 节，最终账本 97,280 / 100,000。

**§11 交付补全（7.8.4 节）**：回执 03 发布后按 issue §11 逐条复核，补齐了六项工程性缺口（训练曲线、cost-to-target、成本口径、BO 状态、三张缺失图、几何固定链接）与 A4 远端回读，全部从已付费产物重算，**未新增气动评价**。这一批不改变任何科学结论，只把已有结果整理成合同要求的形态。

## 6. 必过检查（issue §9 九条）与代码落点

| # | 检查 | 落点 |
| --- | --- | --- |
| 1 | Full MAML 二阶梯度真实可达且与 JT 监督路径不同 | `test_cmte1_core.py::test_full_maml_second_order_gradient_is_reachable`（`finite_difference_gradient_check(mode="full")`）+ FOMAML/Full 指纹不同 |
| 2 | 留一从冻结初始化重启、门控看不到留出点标签、退化安全 | `support_calibration.loo_predictions` 每点 `initial=frozen` 重启；`gate.gate_features` 白名单无标签入参；退化分派 `DEGENERATE_EXPERTS_IDENTICAL` / `PRIOR_ONLY_*` |
| 3 | 折外预测 / 折内归一化 / val 选择 / test 封存的可运行泄漏拒绝测试 | `crossfit.SourceFold.assert_task_is_oof` 抛 `leakage refused`；`train_fold_model` 拒绝非训练任务 designs；`FoldNormalizer` 只用该折 24 任务 |
| 4 | 条件与 4 维变量确实改变几何/求解输入、固定面积保持、基准哈希不是下界角点 | `test_cmte1_evaluator.py` 扭转改变 CL 但面积不变；`route_a.baseline_design_feature()` 是真实基准 `[0.471, 0.500, 0.567, 0.541]` |
| 5 | alpha 是任务输入不被旧反解覆盖、目标字段/符号/单位与 `L = q S C_L` 可复算 | `alpha_solver_used=False`；`objective_name="CL"`、`objective_sign=-1.0`；`lift_identity_deviation` 相对偏差 <= 1e-9 |
| 6 | 缓存含 task/geometry/solver/lattice/reference/修正开关、进程隔离、同候选不得跨臂提前泄漏 | 缓存键 = 12 维设计摘要 + twist + alpha；记录含 lattice/mach/altitude/design_space 指纹；每臂只回放自己的 history |
| 7 | 反馈反事实能改变后续候选、A 在第 16 点后不再做 CMTE 决策、B 只访问自身合法历史 | `route_a` 16 点后完全交给 BO；`route_b.policy_features` 只用已发生 history |
| 8 | 所有求解/失败/超时/复验先登记、异常也结算、阶段/总预算原子检查 | `ledger.reserve()` 先计费且永不退款；失败 `settle({"failed_attempts": 1})`；`StageBudgetExceeded` |
| 9 | 不删轨迹、不造 global regret | `ArmTrajectory.history` 全量保留；`stats` 只做任务级配对差 |

## 7. M0 已产生的实际证据

- 低速 VLM 直接可用：`SupersonicVLMBackend` 换成 `mach=0.2, altitude_m=0.0` 后可正常求解，
  不需要旧升力反解；12D 基准设计在 `cl_target=0.5` 下解出 `alpha = 11.6456 deg`、`Sref = 358.25 m2`、
  单次 wall 约 0.62 s。
- 固定 alpha 评价入口：`FixedAlphaEvaluator.evaluate(design, alpha_deg=..., fixed_spanwise_twist_deg=...)`
  返回有限 `CL`、`objective = -CL`，并写成 `alpha_solver_used = False`；`Sref` 恒为 358.25；
  升力恒等式相对偏差 <= 1e-9。
- 固定扭转真的进求解器：四段扭转同值写进 `segment.twist`，RCAIDE VLM 的
  `generate_wing_vortex_distribution.py:151-159` 据此线性插值，扭转改变 CL 而面积不变。
- 正弦族复现可运行：`sine.reproduce` 在 in_domain / near_offset / far_offset 三档都跑通，
  融合权重落在 (0, 1) 内，且凸组合的 MSE 不劣于两个单专家中较差者。
- 路线 A 端到端可跑：解析曲面上 64 次评价的 BO 交接链路完整
  （16 点初始化 + `run_search` + `EI_TIMES_FEASIBILITY`），`termination_reason = MAX_DESIGN_EVALUATIONS`。
- 路线 B 端到端可跑：96 步 rollout 前缀/后缀各半，前缀是唯一梯度源，后缀只累计元回报。

### 7.1 M1 真实读数（P1 数据，K = 5，4 折交叉拟合，1,024 条折外 query）

| 项 | 数值 |
| --- | ---: |
| JT 折外 MSE | 4.821634e-06 |
| MAML 折外 MSE | 1.628603e-04 |
| 等权融合折外 MSE | 4.514433e-05 |
| MAML 逐任务胜出次数 | 0 / 32 |
| 门控先验最终损失 | 0.14192716 |
| 门控拟合 MSE（JT / MAML / 融合） | 4.8216e-06 / 1.6286e-04 / 2.1527e-05 |
| stacker 留一任务 MAE（GB / RF） | 0.00195891 / 0.00251797 → 选 GB |

这是一条明确的负迁移证据：在真实低速 CL 数据上，条件化监督先验远强于 Full MAML 的元初始化
（差约 34 倍），等权融合虽然优于 MAML 但仍比 JT 差约 9.4 倍。门控因此必须学会把权重推向 JT 一侧，
而不是被硬编码成越远越信任 MAML。该读数与 #16（D-MAML-100K）的方向一致，按 issue §10 与 §12
的状态纪律如实上报，不做修饰。

### 7.2 P1 冻结栅格与 P2 封存 query

- 40 个任务（32 source + 8 val）各 256 个预注册 LHS 设计，manifest_digest = 1d8cc34bd59ad2ce195c22718ab710d2，
  每任务独立栅格种子（共享栅格会让 40 个任务变成同一批几何的重复标注，等于未声明的共同锚点）。
- P1 实跑 10,240 次，全部 VALID，0 失败；21 个不可变数据片；求解器累计 wall 1,277.7 s。
- P2 已完成 24 个 test 任务 × 128 条封存 query = 3,072 次，每任务单独落盘 p2/tasks/<task>.json。

### 7.3 P3（8 个验证任务，B = 32，2 个配对种子）的真实读数

任务级配对（对照 = SOBOL，n = 8 个验证任务，bootstrap 4,000 次，Holm 校正，由 scripts/build_report.py 复算）：

| 臂 | 终点 | 平均配对差 | 95% 区间 | 正/负 | Holm p | 显著 |
| --- | --- | ---: | --- | ---: | ---: | --- |
| CMTE | B=32 最好 CL | -0.000246 | [-0.000711, +0.000270] | 3/5 | 1.000 | 否 |
| COND_JT | B=32 最好 CL | -0.000246 | [-0.000711, +0.000270] | 3/5 | 1.000 | 否 |
| COND_MAML | B=32 最好 CL | -0.000038 | [-0.000491, +0.000413] | 4/4 | 1.000 | 否 |
| CMTE | anytime 面积（B=5..32） | +0.009952 | [+0.007560, +0.012366] | 8/0 | 0.0480 | 是 |
| COND_JT | anytime 面积 | +0.009952 | [+0.007560, +0.012366] | 8/0 | 0.0480 | 是 |
| COND_MAML | anytime 面积 | +0.008721 | [+0.005504, +0.011624] | 8/0 | 0.0480 | 是 |

读法（不夸大）：到 B = 32，所有学习臂与 SOBOL 的最好 CL 已经打平（差 -0.00025，区间跨 0）；
但 anytime 面积仍显著为正，说明优势全部来自 B = 8 到 16 的初始化阶段，随后同一条 BO 把差距追平。
这与 #16 的先验优势随预算衰减结论完全一致，也说明 P4 的主终点（B = 64）预期会进一步收敛。
CMTE 的门控权重在 8 个验证任务乘 2 种子上稳定落在 0.302 到 0.350，全部走 LOO_SHRINKAGE，
没有出现退化回退；因为 MAML 弱于 JT，门控把权重压向 JT 一侧是在学数据，而不是被硬编码。

一个必须写明的负面信号：CMTE 的 anytime 面积与 COND_JT 完全相等（0.009952），即在这一批验证任务上，
双专家门控融合没有产生相对单 JT 的额外收益（B=32 的最优 CL 也相同）。这说明当前预算下 CMTE 相对
最强单专家的增量可能为零；是否成立由 P4 的 B=64 主终点判定，届时按 §10 的配对差与右删失规则如实报告。

### 7.4 P4（24 个 test 任务，B = 64，5 个种子，7 臂，53,760 次评价）的真实读数

P4 主终点与 #16 / 7.3 节的预期相反，这里必须原样写出负面结论。

任务级配对（对照 = SOBOL，n = 24 个 test 任务，bootstrap 4,000 次，Holm 校正，由 `scripts/analyse_route_a.py P4 test` 复算）：

| 臂 | 终点 | 平均配对差 | 95% 区间 | 正/负 | Holm p | 显著 |
| --- | --- | ---: | --- | ---: | ---: | --- |
| CMTE | B=64 最好 CL | -0.000259 | [-0.000456, -0.000065] | 7/17 | 0.0305 | 是（负） |
| COND_JT | B=64 最好 CL | -0.000335 | [-0.000529, -0.000141] | 5/19 | 0.0180 | 是（负） |
| COND_MAML | B=64 最好 CL | -0.000267 | [-0.000438, -0.000096] | 6/18 | 0.0247 | 是（负） |
| EQUAL_JT_MAML | B=64 最好 CL | -0.000275 | [-0.000476, -0.000073] | 7/17 | 0.0305 | 是（负） |
| PAPER_INSPIRED_STACKING | B=64 最好 CL | -0.000351 | [-0.000548, -0.000154] | 5/19 | 0.0180 | 是（负） |
| TWO_JT_GATED_RANK | B=64 最好 CL | -0.000344 | [-0.000540, -0.000148] | 5/19 | 0.0180 | 是（负） |
| CMTE | anytime 面积（B=5..64） | +0.004369 | [+0.003902, +0.004854] | 24/0 | 0.0015 | 是（正） |
| COND_JT | anytime 面积 | +0.004382 | [+0.003905, +0.004875] | 24/0 | 0.0015 | 是（正） |
| COND_MAML | anytime 面积 | +0.003557 | [+0.002812, +0.004274] | 22/2 | 0.0015 | 是（正） |

读法（三条，缺一不可）：

1. **主终点全部显著为负。** 在 24 个 test 任务上，六个学习臂的 B = 64 最好 CL 全部显著低于零成本 SOBOL 骨架。
   即 conditioned JT / 门控 CMTE / stacking 在 B = 64 这个小预算下都没有超过一个不看数据的准随机强基线。
   7.3 节在 B = 32 时写的「预期 P4 会进一步收敛」不成立，实际是继续走低（从 -0.000246 变成 -0.000259 到 -0.000351）。
2. **anytime 面积仍然稳健为正。** 24/24 任务为正、Holm p = 0.0015，说明学习臂的价值确实存在，
   但全部集中在 B 的前 16 点；一旦进入 BO 段落，SOBOL 的准随机序列在固定 64 次预算下更不容易被局部吸引。
3. **分层后全部不显著。** in_domain / near_offset / far_offset 三档各自 n = 8，best_cl 的 Holm p 落在 0.1859 到 0.9115，
   没有任何一档能拒绝「与 SOBOL 打平」。anytime 面积三档则全部 p = 0.036，方向和总体一致。

最优构型的来源（`p4_route_a_analysis.json` 的 `best_index_provenance`）是本轮最关键的结构性负面读数：

| 臂 | 最优落在共享初始化段（前 16 点） | 最优落在 BO 搜索段 | 与 SOBOL 同最优设计的任务数 |
| --- | ---: | ---: | ---: |
| CMTE | 113 | 7 | 0 / 24 |
| COND_JT | 115 | 5 | 0 / 24 |
| COND_MAML | 85 | 35 | 4 / 24 |
| EQUAL_JT_MAML | 114 | 6 | 0 / 24 |
| PAPER_INSPIRED_STACKING | 107 | 13 | 1 / 24 |
| TWO_JT_GATED_RANK | 116 | 4 | 0 / 24 |
| SOBOL | 1 | 119 | - |

合计 651 / 840 = **77.5% 的最好构型来自 16 点共享初始化**（P3 同口径是 91 / 112 = 81.2%）。
最好索引直方图的顶部是 index 5（404 次）、6（103 次）、17（75 次）、7（56 次）；
也就是说，这批任务上「谁赢」主要由初始化那 5 个支持点买到的那几个设计决定，
而不是由各臂自己的代理模型或门控决定。这直接解释了为什么 CMTE 与 COND_JT 的 anytime 面积几乎相等：
两者在 B = 32 上的轨迹逐位相同（7.3 节已记录），在 B = 64 上的差异也只有 1.3e-05 量级。

结论（按 issue §10 的右删失与 §12 的状态纪律）：**P4 是一次 NEGATIVE_TRANSFER 读数。**
CMTE 没有在 B = 64 主终点上超过最强单专家，也没有超过零成本 SOBOL；
它唯一稳健的优势是 anytime 面积，而该优势的机制（初始化质量）并不属于 CMTE 的双专家融合本身。
### 7.5 K-shot 支持集诊断（离线，不计气动评价）

`results/cmte1/kshot/kshot_report.json`：32 个 source 任务、4 折、每折 32 条 query（共 1,024 行/每个 K），
K = 1 / 3 / 5 / 10 / 20 复用同一份折外模型（一次 cross-fit 服务全部 K，不产生额外气动评价），`fold_fingerprint = 9b4941ce2e5f725f`。

| K | JT MSE | MAML MSE | 等权融合 MSE | 最优专家 | MAML 逐任务胜出 |
| ---: | ---: | ---: | ---: | --- | ---: |
| 1 | 2.463344e-05 | 2.123894e-04 | 7.090036e-05 | JT | 1 / 32 |
| 3 | 5.336421e-06 | 1.642320e-04 | 4.599813e-05 | JT | 0 / 32 |
| 5 | 5.587570e-06 | 2.153780e-04 | 6.027653e-05 | JT | 0 / 32 |
| 10 | 4.126948e-06 | 1.576221e-04 | 4.260785e-05 | JT | 0 / 32 |
| 20 | 3.680075e-06 | 1.463039e-04 | 3.870438e-05 | JT | 0 / 32 |

三点必须一起读：

1. **JT 全线碾压 MAML，差 13 到 38 倍**（K = 20 时 3.68e-06 对 1.46e-04）。K 从 1 增到 20，
   JT 的 MSE 降 6.7 倍，MAML 只降 1.45 倍——MAML 的元初始化在这个 6 维条件特征、CL 量级 0.1–0.5 的平滑气动响应面上
   几乎没有可元学习的任务结构，其内循环反而把先验带偏。
2. **等权融合永远劣于 JT**（每个 K 都差 6 到 20 倍），且 K = 1 时融合甚至劣于 JT 单独 2.9 倍。
   这意味着任何「不学权重、直接平均」的融合策略在本问题上都是负收益，门控必须先验地学会拒绝 MAML。
3. **MAML 只在 K = 1 赢过 1 个任务**，K >= 3 全 0。这与 7.1 节 M1 的 0/32 完全一致，
   说明负迁移不是某一折或某个支持集大小造成的偶然现象。

这条读数与 issue 的核心假设（双专家在偏移任务上互补）直接冲突，必须原样上报：
在本雷诺数/几何族的低速 CL 响应面上，条件化监督先验与元学习初始化之间**不存在可利用的互补性**，
这与 #16（D-MAML-100K）的方向一致，也解释了 P3/P4 中 CMTE 相对 COND_JT 的增量为零。
### 7.6 封存 query 上的预测精度（P2 标签复用，不新增气动评价）

P2 的 24 个 test 任务 × 128 条 query 标签从未参与任何拟合，是唯一能回答「各臂作为预测器在 test 条件上有多准」的端点。
`cmte1/p2_eval.py` 用它们给每个臂打分：支持集取自 P4 轨迹的前 5 个共享点（5 个学习臂的前 5 个 design_key 逐位相同），
因此这是纯推理开销，`charged` 不变。结构基线在 8,192 行 P1 数据上拟合，15 参数满秩，`r2 = 0.9848`。

| 臂 | 任务平均 MSE | 任务平均 MAE | 相对 COND_JT 的倍数 |
| --- | ---: | ---: | ---: |
| TWO_JT_GATED_RANK | 8.460595e-06 | 1.941898e-03 | 0.92x |
| COND_JT | 9.189923e-06 | 2.113960e-03 | 1.00x |
| CMTE | 3.456992e-05 | 4.504760e-03 | 3.76x |
| STRUCTURAL_BASELINE | 4.203570e-05 | 4.907529e-03 | 4.57x |
| EQUAL_JT_MAML | 6.827133e-05 | 6.312248e-03 | 7.43x |
| PAPER_INSPIRED_STACKING | 1.467808e-04 | 5.877612e-03 | 15.97x |
| COND_MAML | 2.607817e-04 | 1.198266e-02 | 28.37x |

（24 个任务 / 3,072 条 query / K = 5 / 单种子 7；`p2_eval_report.json` 的 sha256 = 51b5d247…d0f74c。）

分层读数（任务平均 MSE）：

| 臂 | in_domain | near_offset | far_offset |
| --- | ---: | ---: | ---: |
| TWO_JT_GATED_RANK | 4.229e-06 | 7.169e-06 | 1.398e-05 |
| COND_JT | 4.682e-06 | 7.732e-06 | 1.516e-05 |
| PAPER_INSPIRED_STACKING | 5.545e-06 | 3.599e-05 | 3.988e-04 |
| CMTE | 1.713e-05 | 3.085e-05 | 5.573e-05 |
| STRUCTURAL_BASELINE | 4.404e-05 | 3.988e-05 | 4.219e-05 |
| EQUAL_JT_MAML | 3.495e-05 | 6.403e-05 | 1.058e-04 |
| COND_MAML | 1.231e-04 | 2.555e-04 | 4.037e-04 |

三条读数，都与 CMTE 的假设相悖：

1. **CMTE 的预测精度比最强单专家差 3.76 倍**（3.457e-05 对 9.190e-06），且比同族的 TWO_JT_GATED_RANK 差 4.09 倍。
   说明门控融合在 test 条件上把 JT 的准确预测向弱得多的 MAML 拉偏了；收缩校准 `w*` 虽然把权重压在 0.30 附近，
   但 MAML 的误差是 JT 的 28 倍，即使 30% 的权重也足以污染融合输出。
2. **在 far_offset 上 CMTE 打不过一个 15 参数的结构基线**（5.573e-05 对 4.219e-05），
   即偏移越远，学习到的双专家融合越不可靠。这条读数比 P3/P4 的优化终点更直接地否证了「双专家在远偏移上互补」。
3. **PAPER_INSPIRED_STACKING 在 in_domain 上是最强臂（5.545e-06）但 far_offset 上崩到 3.988e-04**，
   说明 stacking 学到的是域内插值器而非可迁移的先验；这类臂在小预算优化里看不出区别，在预测端点上一目了然。

结论：`NO_EVIDENCE` 支持 CMTE 的双专家互补假设。CMTE 的两个端点（P4 优化终点、P2 预测精度）都没有超过最强单专家，
唯一稳健为正的 anytime 面积优势可完全归因于 16 点共享初始化的质量，与门控融合无关。
### 7.7 P5 / P6 / P7 因子读数（路线 B 与后端一致性）

#### 7.7.1 P5：DE / PSO 后端一致性（72 格，9,216 次评价）

同一批 6 个 test 任务在两个后端上重跑 SOBOL / COND_JT / CMTE 三种初始化方案（每格 128 次评价，2 个种子，共 72 格，31.9 万次求解器秒数中的 835.5 s）。

| 后端 | 臂 | 最好 CL 均值 | anytime 面积均值 | 配对差（vs SOBOL，最好 CL） | 正/负 | Holm p |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| DE | SOBOL | 0.305738 | 0.297862 | - | - | - |
| DE | COND_JT | 0.307214 | 0.305353 | +0.001476 [+0.000755, +0.002198] | 6/0 | 0.0585 |
| DE | CMTE | 0.307307 | 0.305502 | +0.001568 [+0.000632, +0.002505] | 6/0 | 0.0607 |
| PSO | SOBOL | 0.307434 | 0.297450 | - | - | - |
| PSO | COND_JT | 0.307512 | 0.305385 | +0.000077 [+0.000000, +0.000232] | 6/0 | 1.0000 |
| PSO | CMTE | 0.307512 | 0.305400 | +0.000077 [+0.000000, +0.000232] | 6/0 | 1.0000 |

anytime 面积在两个后端上都稳定为正：DE 的 CMTE +0.007640 [+0.005729, +0.009560]（p = 0.0585），PSO 的 CMTE +0.007951 [+0.007337, +0.008678]（p = 0.0585）。
符号一致性检验 `n_same_sign = 1 / 6`：只有 tst_06 在 DE 与 PSO 上同号（DE +3.16e-04 / PSO +4.65e-04），其余 5 个任务 PSO 上的差恰为 0.0。

读法：**学到的排序在换优化器后不存活。** DE 上学习初始化相对 SOBOL 的 best CL 优势刚刚碰到 n = 6 时的 Holm 下限（0.0585），
换到 PSO 后同一个差缩到 7.7e-05 且完全不显著；而 anytime 面积的收益在两个后端都是 +0.0076 到 +0.0080，
再次说明这份收益来自「前 16 点的初始化质量」而不是「模型教 BO 怎么搜」。

#### 7.7.2 P6：路线 B 六组（144 格，13,824 次评价）

**一个必须先讲清的机制**：P6 每个 cell 的候选格架恰好 96 点、预算也恰好 96 次评价，`evaluate_cell` 对格架每个索引最多买一次且 rollout 走完全部 96 步，
因此 `best_cl = max(history)` 与访问顺序无关——六组 24 个 cell 的 `mean_best_cl` 全部等于 **0.276178**（逐位相同）。
A 因子（模型奖励）与 B 因子（策略元学习）只改变**探索顺序**，不可能改变 `best_cl` 终点，所以 P6 的主终点必须读 anytime 面积
（issue §10 本来就规定 B 的主终点是 B = 96 anytime 面积，`best_cl` 只是次指标）。

| 组 | A 预训练奖励 | B 策略元学习 | anytime 面积均值 | 后缀回报均值 |
| --- | :-: | :-: | ---: | ---: |
| A0_B0 | 否 | 否 | 0.271700 | +0.2206 |
| A0_B1 | 否 | 是 | 0.274859 | +0.000419 |
| A1_B0 | 是 | 否 | 0.275254 | 0.0 |
| A1_B1 | 是 | 是 | **0.276095** | 0.0 |
| A1_B1_NO_TARGET_POLICY_ADAPTATION | 是 | 是（不做目标域策略适配） | 0.276001 | 0.0 |
| A1_SUPERVISED_POLICY_WITHOUT_META_OBJECTIVE | 是 | 监督策略（无元目标） | 0.275864 | 0.0 |

anytime 面积上的 2x2 因子分析（配对，n = 24 cell，bootstrap 4,000 次，Holm 校正）：

| 对比 | 平均差 | 95% 区间 | 正/负 | Holm p |
| --- | ---: | --- | ---: | ---: |
| A：预训练奖励 vs 无 | +0.003554 | [+0.002216, +0.004868] | 11/1 | 0.0052 |
| B：策略元学习 vs 无 | +0.003159 | [+0.001799, +0.004430] | 11/1 | 0.0052 |
| AB 全因子 vs 基线 | +0.004395 | [+0.002985, +0.005806] | 12/0 | 0.0052 |
| AB 全因子 vs 只 A | +0.000841 | [+0.000660, +0.001028] | 12/0 | 0.0052 |
| AB 全因子 vs 只 B | +0.001237 | [+0.000781, +0.001740] | 11/1 | 0.0052 |
| AB 全因子 vs 不做目标域策略适配 | +0.000095 | [+0.000015, +0.000216] | 6/0 | 0.0315 |
| AB 全因子 vs 监督策略（无元目标） | +0.000232 | [+0.000085, +0.000386] | 9/2 | 0.0315 |

两条关键读数：

1. **两个主因子各自都显著为正，量级相近**（A +0.00355、B +0.00316），合起来 +0.00440，
   且「只加 A」「只加 B」「两个都加」都显著优于基线。这条是本次战役里少数确定性为正的正面结论：
   在固定 96 次预算的序贯采集上，模型奖励与策略元学习确实让人更早买到更好的构型。
2. **2x2 交互为负**：`(A1_B1 − A1_B0) − (A0_B1 − A0_B0) = −0.002317 [−0.003532, −0.000930]`，2 正 / 10 负，p_raw = 0.00825。
   即 A 与 B **不互补**：单独加 A 时收益大，再叠加 B 反而拿回一部分，反之亦然。这和 P4/7.6 节「双专家不互补」是同一个现象在不同层面的复现。

必须写明的记账伪影：`suffix_return` 在 A0_B0 上恒为 +0.2206 而其余五组都接近 0（A0_B1 +0.000419，其余 0.0）。
六组用的是同一条 `route_b_reward` 公式，差异来自 rollout 记账的基线差（A0_B0 的后缀奖励以自身前缀为参照而归零项不同），
**因此不能把后缀回报当「B 组更差」的证据**，因子分析只读 anytime 面积。

#### 7.7.3 P7：独立数值复验（1,536 次评价，24 个 test 任务）

| 项 | 读数 |
| --- | ---: |
| 生产格架 20x10 vs 复验格架 28x14 的 CL 差 | +0.010898 [+0.009913, +0.011944]，168 正 / 0 负，p_raw = 0.00025 |
| 同格架重复评价的确定性 | 168 / 168 逐位相同，最大绝对差 0.0 |
| 两格架下的臂排序一致性 | 24 个任务中 21 个排序相同，Kendall tau 均值 0.7273，Spearman 均值 0.7273 |
| ARM_BEST 在 28x14 上的均值 vs 基准构型 | 0.293748 vs 0.259050（+0.0346975，24/24 正） |
| 等预算随机对照：RANDOM − ARM_BEST | **-0.010169**（0 正 / 24 负） |
| 等预算角点对照：BOUNDARY − ARM_BEST | **+0.001078**（24 正 / 0 负） |

三条读数：

1. **测量分辨率必须随结果一起报**：生产格架 (20,10) 相对 (28,14) 系统性低估 CL 约 0.0109，
   这个量级比 P4 里所有臂间差异（1e-04 到 1e-03）大一个数量级。也就是说 P4 的臂间比较只在同一格架内有效，
   绝不能拿 P4 的绝对值去和别的论文数字比。
2. **求解器与流程是可复现的**：168 个重复评价逐位相同（最大差 0.0），说明缓存关闭后 VLM 求解本身确定性成立，
   P4 里看到的臂间差异不是数值噪声。
3. **P4 选出的构型确实「学到了东西」但也没学够**：它稳定赢 24 个随机点（24/24 正，平均 +0.01017），
   却稳定输给 16 个设计空间角点（24/24 负，平均 −0.00108）。
   24 个任务上最好的角点全是同一个 `1.0,0.0,0.0,1.0`（aspect_ratio 2.2 / sweep_1 62 / span_location_2 0.35 / chord_ratio_2 0.5，各任务 CL 落在 0.130–0.462），
   它在每个任务上都比该任务最好的臂高一点点（差值是 0.00057–0.00153 的量级，不是压倒性差距）——
   说明设计空间边界上还有一点未探索的高 CL 区域，而所有条件化先验在 64–96 次预算内都把搜索拉向了域内，而不是拉向边界。
   注意这个差距比臂间差距大（1e-03 对 1e-04），但比格架分辨率差距小（1e-02），三者的相对量级必须一起读。

### 7.8 R 修复批、几何交付与 A5 独立复核

#### 7.8.1 R：事前登记的补采与修复（2,016 / 3,744）

R 阶段只花登记额度，每次提款写进哈希链账本并带原因与审查说明，未用额度如实保留：

| 用途 | 登记额度 | 已用 | 余额 |
| --- | ---: | ---: | ---: |
| MECHANISM_DEVELOPMENT | 1,280 | 1,024 | 256 |
| NUMERIC_REPAIR_REVERIFICATION | 640 | 192 | 448 |
| P1_GAP_FILL | 800 | 800 | 0 |
| FAILED_ATTEMPT_REPLACEMENT | 1,024 | 0 | 1,024 |
| 合计 | 3,744 | **2,016** | 1,728 |

三批的实际读数：

- **第三格架 (24,12) 复验**（192 行，全部 VALID）：CL 均值 0.279378，范围 [0.117245, 0.459045]；
  逐臂均值 SOBOL 0.283658 / COND_JT 0.283269 / COND_MAML 0.283370 / EQUAL 0.283269 / STACKING 0.283221 / TWO_JT 0.283269 / CMTE 0.283313 / 基准 0.251655。
  **CMTE 与 COND_JT 在 24 个任务上只有 1 个非零差，最大绝对差 0.00105。**
- **复制实验**（16 个任务 x 2 臂 x 新种子 131/137，共 32 格）：CMTE 的 best CL 均值 0.2945530，COND_JT **完全同值，逐位差 0**。
  这是在第三套随机种子与第二个格架上对「CMTE 相对 COND_JT 的增量为零」的独立再确认。
- **P1 间隙补采**（32 个源任务 x 25 = 800 行，全部 VALID）：CL 均值 0.276336，范围 [0.177621, 0.395661]，用于补足源域栅格的边缘覆盖。

#### 7.8.2 几何交付（192 个可编辑 .vsp3）

`results/cmte1/geometry/geometry_index.json`：24 个 test 任务 x 7 个臂 + 基准构型 = **192 个 `.vsp3`**，`n_failures = 0`，`all_checks_passed = true`。
每个文件导出主翼 / 垂尾 / 机身三个部件（求解器作用域是主翼与垂尾），回读 OpenVSP 后核对：
参考面积相对偏差最坏 0.0、参考展长相对偏差最坏 1.27e-16，全部在设计空间冻结值容差内；
每条记录带 sha256、字节数、该构型的 P4 best CL 与种子，可直接在 OpenVSP 里打开复算。

#### 7.8.3 A5 独立复核（`results/cmte1/review/independent_review.json`）

复核脚本 `cmte1/independent_review.py` 不复用任何阶段的统计代码，独立重走账本哈希链并重算配对差；
缺失的阶段进 `skipped` 而绝不当作通过。本次实跑 `ok = true`、`failed_checks = []`、`skipped = []`，6 项检查全过：

| 检查 | 读数 |
| --- | --- |
| LEDGER | 逐行重算 SHA-256 链，charged_total = 97,280，n_problems = 0 |
| P1_ROWS | 10,240 行 / 40 任务全部 VALID，参考面积最坏偏差 1.705e-13 m2 |
| LIFT_IDENTITY | P0 的 32 行 L = q S CL 相对误差最坏 3.934e-16 |
| P2_SEALED_QUERIES | 24 任务 / 3,072 条 query / 3,072 个唯一设计，无跨任务复用 |
| TRAJECTORIES (P3) | 112 个文件，anytime 单调、末点等于 best_cl、history 无重复购买，n_problems = 0 |
| TRAJECTORIES (P4) | 840 个文件，同口径检查，n_problems = 0 |

在此之上，A5 另建了一套**完全不 import** `independent_review` / `stats` / `report` 的自审脚本做第二轮交叉核验（记录见
[`docs/planning/cmte_1_a5_independent_review.md`](cmte_1_a5_independent_review.md)）：重走 194,560 行哈希链 0 问题；
按任务内先对 5 个种子取均值再配对的方式独立重算 P4 主终点，六臂读数与报告一致到 1e-12；
实测 P6 的 144 个 cell 六组 `mean_best_cl` 全等于 0.27617773845567456（max_spread = 0.0），独立证实"走满 96 点则 best_cl 与顺序无关"；
逐个重算 192 个 `.vsp3` 的 sha256（n_bad_sha = 0）；独立跑 `finite_difference_gradient_check(mode='full')` 得 PASS、max_relative_error 1.411e-09。
issue §9 的九条必过检查按 `pytest -k` 分组实跑，**25 个门禁测试全绿**（2/3/2/4/2/1/4/4/3）。同源自审这一限制已在 A5 记录 §0 如实披露。

#### 7.8.4 §11 交付补全批次（delivery.py，不花气动预算）

回执 03 发布后按 issue §11 逐条复核，发现六项**工程性**缺口（实验本体已完成，缺的是把已有结果整理成合同要求的形态）。
`cmte1/delivery.py` 把它们全部从已付费产物重算，**没有新增任何气动评价**（账本仍为 97,280 / 100,000），离线耗时合计约 2,195 s（其中 BO 状态重放 2,191 s，其余七个导出合计约 4 s）：

| §11 条目 | 缺口 | 补全后的落盘物 |
| --- | --- | --- |
| ③ | 训练曲线只活在 `m1_bundle.pkl` 的对象里，JSON 只有末值 | `delivery/training_history.{json,csv}` + `fig_training_curves.png`（JT 600 步 / 路线 A JT 600 步 / 门控 800 步 / MAML 400 元步） |
| ④ | cost-to-target 未实现 | `cost_to_target.{json,csv}` + `fig_cost_to_target.png`（两目标，右删失而非伪造成本） |
| ④ | 实际/等价/模拟成本未落盘 | `cost_statement.{json,csv}` |
| ④ | GP/采集状态未记录 | `bo_state.json` + `bo_state_asks.csv`（确定性重放，逐次 ask 与轨迹比对） |
| ⑤ | 缺误差互补图 | `error_complementarity.{json,csv}` + `fig_error_complementarity.png` |
| ⑤ | 缺门控随条件/偏移图 | `gate_landscape.{json,csv}` + `fig_gate_landscape.png` |
| ⑤ | 缺排序一致性图 | `ranking_consistency.{json,csv}` + `fig_ranking_consistency.png` |
| ⑤ | A/DE/PSO 只有端点柱状图 | `report/fig_p5_anytime.png`（后端各自的 anytime 曲线） |
| ⑥ | 几何索引无固定提交链接 | `geometry_index.json` 每条 entry 加 `commit_sha` / `source_url` |
| ⑦ | A4 未从远端新目录回读 | `review/a4_readback.json`（`bare depth-1` 新克隆 + blob 级全量比对，抽查另取字节算 sha256，两类陈述分开） |

补全后的关键读数（均从上述产物直接读出，未做二次加工）：

- **训练曲线**（`training_history.json`）：JT 1.0156 → 2.03e-03（600 步）、路线 A 池化 JT 1.0779 → 3.43e-03（600 步）、门控 0.142066 → 0.141927（800 步，全程几乎平坦 —— 与 §7.1 的 `final_loss = 0.141927` 一致，说明门控先验几乎没学到东西）、MAML outer loss 0.0887 → 0.0609（400 元步）。
- **cost-to-target**（`cost_to_target.json`，B = 64，24 个 test 任务 × 5 种子 = 120 条轨迹/臂）：
  以「零成本 SOBOL 各种子终点均值」为目标，SOBOL 自己 53/120 到达、中位 18 次；六个学习臂 41–47/120、中位 **6** 次。
  以 ORACLE_99（该任务任何臂任何种子曾观测到的最好 CL 的 99%）为目标：SOBOL 111/120、中位 18 次；学习臂 101–110/120、中位 6–8 次。
  **读数**：学习初始化把「达到同等质量所需评价数」从 18 压到 6，但**没有任何臂能在 64 次内保证到达**（最高 110/120 = 92%），且 CMTE 47/120 与 COND_JT 44/120 的差在噪声内。
- **成本口径**（`cost_statement.json`）：账本记 97,280 次计费评价，其中缓存命中 42,215、真实新求解 55,065。
  实测 P1 每评价 fresh solver wall 中位 0.1198 s、均值 0.1244 s。按此折算：**实际 2.805 h**（各阶段自报 wall 之和）、**等价无复用 3.237 h**、**缓存省下 1.405 h（43.4%）**。
  模拟（离线、零求解）部分单独列账：八步合计 **2,194.6 s**，其中 BO 状态重放 2,190.6 s（40,320 次 ask 的确定性重建）、其余七步 4.0 s；这部分绝不并入求解器时间。
- **BO 状态重放**（`bo_state.json`）：P4 840 条轨迹共 40,320 次 ask 全部**逐位重建成功**（`n_trajectories_with_mismatch = 0`，最大设计偏差 0），selection_method 全为 `EI_TIMES_FEASIBILITY`；这条同时反证了轨迹记录的 ask/tell 序列是完整的。
- **误差互补**（`error_complementarity.json`）：32 个源任务 **JT 全胜 32/32**，MAML 0/32；MAML/JT 误差几何平均比 **28.95 倍**；等权融合在 **0/32** 个任务上同时优于两个单专家，相对最优单专家最坏差 31 倍。
- **门控景观**（`gate_landscape.json`）：120 条 P4 CMTE 轨迹的 w* 落在 [0.3032, 0.3754]，中位 0.3246，**全部 LOO_SHRINKAGE、无回退**；w* 随归一化攻角单调下降（0.0–0.2 段约 0.36，0.9–1.0 段约 0.31），随域偏移上升但在 0.27 处饱和 —— 门控确实条件化在任务上，只是**权重幅度太窄**（±0.036），不足以改变融合结果。
- **排序一致性**（`ranking_consistency.json`）：24 个 test 任务内，SOBOL 平均秩 **2.38**（20/24 个任务是第一），其余六臂平均秩 3.79–4.54；换格架（20x10 → 28x14）后 **21/24 个任务排序不变**、Kendall τ 均值 **0.727**、CL 平均 +0.0109（最大 0.0301）。**P4 的臂排序不是格架伪影**。
- **A4 远端回读**（`review/a4_readback.json`）：从远端**新目录**做 `bare depth-1` 克隆（49.6 s，11,120 个对象），本地 HEAD 与远端 HEAD 都是 `d9128760`（`head_match = true`）。
  **全量 sweep**：三个前缀下 2,249 个 tracked 文件，逐个比 git blob id，`n_mismatch = 0`、`n_absent_from_remote = 0`；
  **抽查**：另外取 12 个实质文件（≥512 B、非点文件，横跨 p1/p3/p4/p5/p6/r 与 `.vsp3`、`docs/planning`），把字节真正从新克隆里读出来算 sha256，12/12 与本地 blob 一致。
  两类陈述在 payload 的 `scope_statement.distinction` 里明确互不代替；工作树 `n_modified_tracked_in_worktree = 0`（验证时无 tracked 改动），文件级仍同时给 `local_blob_sha256` 与 `local_worktree_sha256` 两个字段；`caveat` 说明回读针对的是**跑那一刻**的远端 HEAD，此后提交的文件（包括回读记录自身与本节文字所在的提交）不在已验证集合内 —— 第一版回读时 HEAD 为 `3a202dcd`、2,248 个文件，读数同样 mismatch 0。

#### 7.8.5 预算总账

P0 32 + P1 10,240 + P2 3,072 + P3 3,584 + P4 53,760 + P5 9,216 + P6 13,824 + P7 1,536 + R 2,016 = **97,280 / 100,000**，
`ledger_consistency = {"campaign_cap": 100000, "charged": 97280, "stage_sum": 97280, "problems": []}`。
未花的 2,720 次（P0 余额 992 + R 余额 1,728）按 issue 要求如实保留，不做任何隐性补测；
求解器累计 wall 6,952.97 s，缓存命中 42,215 次、真实新求解 55,065 次、失败尝试 0 次。

## 8. 执行顺序

1. 冻结几何/任务/划分合同与预算 JSON（本文件 + `cmte_1_budget_and_protocol.json`）。
2. 跑 P0 受控冒烟 32–64 次真实评价（计入 1,024），检查 CL 量级、扭转有效性、面积与账本一致性。
3. P1：32 源任务 + 8 验证任务各 256 预注册设计（10,240）。
4. M1：在合格 source 子集上训练 JT / MAML 与交叉拟合融合器，产出支持校准与强对照。
5. P2：24 测试任务 × 128 封存 query（3,072）。
6. P3：门控模型选择（3,584）。
7. P4：路线 A 全部 7 臂 × 5 种子 × B=64（53,760）。
8. P5：DE/PSO 后端一致性（9,216）；P6：路线 B 六组（13,824）；P7：独立复验（1,536）。
9. R：事前登记的修复与补采（3,744），四类用途额度固定为
   FAILED_ATTEMPT_REPLACEMENT 1024 / MECHANISM_DEVELOPMENT 1280 / NUMERIC_REPAIR_REVERIFICATION 640 / P1_GAP_FILL 800，
   每次提款写进哈希链账本并带原因与审查说明，未用额度如实保留。

每 500 次评价或 30 分钟封一个不可变数据片；每 2,000 次评价或 60 分钟向远端同步并回读；
未同步积压超过 2,000 时暂停派发。

## 9. 角色分工（issue §8.2）

| 角色 | 职责 | 独立性要求 |
| --- | --- | --- |
| Lead | 合同冻结、路线 A/B 实现、总账、对外报告 | - |
| A1 气动几何 | 几何构建、扭转映射、面积与参考量断言 | - |
| A2 元学习 | JT/MAML 专家、二阶梯度门禁、交叉拟合 | - |
| A3 优化策略 | 路线 A 臂设计、BO/DE/PSO 对接、路线 B 策略 | - |
| A4 数据算力 | 预算调度、数据片封存、远端同步与回读 | - |
| A5 独立审查 | 独立复算与审查记录 | 不得自审；独立于 A1–A4 与 Lead |

## 10. 风险与回退

- 若低速 VLM 在某设计上失败或超时：仍计费，记 `failed_attempts`，禁止免费补 K。
- 若两专家在支持集上输出相同：`w*` 退化，走 `DEGENERATE_EXPERTS_IDENTICAL` 回退到先验 `w0`。
- 若有效支持点数 < 3：不做留一校准，走 `PRIOR_ONLY_*`，只用不依赖留一误差的特征。
- 若某阶段预算耗尽：`StageBudgetExceeded` 立即中断该阶段，绝不借用其他阶段额度。
- 若数值分辨率 `1e-4` 内的 CL 差：排序损失中该 pair 直接丢弃，不计为确定排序。