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
| `cmte1/scripts/` | P0/P1/M1/各阶段/R/几何/报告/复核/收口命令行入口 | 由各阶段实跑验证 |

## 5. 里程碑与当前状态

| 里程碑 | 定义 | 状态 |
| --- | --- | --- |
| M0 | 新源码/预算/几何与任务合同 + CMTE 核心与正弦复现可运行 + P0 低速评价通过必要验证 | COMPLETED（P0 32 次真评价，6 项检查全过） |
| M1 | 真实低速 source 子集上训练 JT/MAML 及交叉拟合融合器，输出支持校准与强对照 | COMPLETED（32 source × 4 折，结果见 7.1 节） |
| M2 | 32/8 数据完成，P1 全部落地 | COMPLETED（P1 10,240 次全 VALID；P2 3,072 已封存） |
| M3 | 路线 A 全部 7 臂 × 5 种子 × 24 任务完成（P4） | COMPLETED（P4 charged = 53,760 恰好等于阶段额度，840 条轨迹全部落盘，账本 problems 为空，读数见 7.4 节） |
| M4 | 路线 B 全部 6 组完成（P6）与独立复验（P7） | RUNNING（P5 后端一致性 72 格进行中；P6/P7 由 run_tail 顺序接管） |

M0–M2 的具体验收证据见第 7 节；M3 在 P4 的 840 格全部落盘前不写任何完成声明。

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