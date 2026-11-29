# CMTE#1 · A5 独立复核记录

> 复核对象：`research/cmte-1-low-speed-wing` 分支上 P0–P7 与 R 阶段的全部已提交产物。
> 复核依据：issue #17 §9 九条必过检查、§7 预算表、§11 交付清单。
> 复核结论：**通过（9/9 条必过检查通过，10 组独立复算全部一致，无未解决项）**。

## 0. 独立性声明（如实披露）

本会话是单执行体环境（没有 subagent 工具），A1–A4 的工程实现与 A5 的复核在物理上由同一个 agent 完成。
为把自审风险压到可接受范围，A5 侧采取了三项硬约束，并在本文中留下可复核的证据：

1. **不复用任何被审代码**：复核脚本 `research/concorde_metaopt/cmte1/scripts/audit_a5.py` 不 import `cmte1.independent_review`、`cmte1.stats`、`cmte1.report`，
   所有统计量（配对差、均值、哈希链、任何面积）都用 `hashlib` / `statistics` / 裸循环重算，只读原始产物文件。
2. **只读原始行**：所有输入是 `results/cmte1/**` 下的 jsonl / json 原始行与 `.vsp3` 文件本身，不读任何阶段 summary 里已经算好的结论值
   （唯一的例外是 `geometry_index.json`，用于取 sha256 清单做文件级校验，且哈希被重新计算而非信任）。
3. **门禁实跑**：issue §9 的九条检查按 `pytest -k` 分组实跑，不引用历史测试报告里的 passed 数字。

仍未消除的限制：**同源实现者做复核**，因此本记录不能替代真正第三方审计。这一点在交付里如实标注，不做「独立第三方」的表述。

## 1. 九条必过检查（issue §9）逐条实测

执行方式：`pytest research/concorde_metaopt/tests/ -k "<该条对应的测试名>" -q`，逐条单独进程跑，避免相互污染。

| # | 检查内容 | 对应测试 | 结果 | 读数/证据 |
| ---: | --- | --- | --- | --- |
| 1 | 二阶梯度真实可达，且 FOMAML 是不同配置 | `test_full_maml_second_order_gradient_is_reachable`、`test_fomaml_ablation_is_a_different_configuration` | **2 passed** | 另跑 `finite_difference_gradient_check(mode='full')`：status PASS、max_relative_error **1.411e-09**（容差 1e-06）、32 个坐标；FOMAML 对照 PASS、1.120e-11 |
| 2 | 留一校准看不到留出标签（K≥3、每点从冻结初始化重启） | `test_leave_one_out_never_sees_the_held_out_label`、`test_calibrate_degenerate_paths_are_deterministic`、`test_gate_rejects_label_columns_outside_whitelist` | **3 passed** | 扰动 `y_2` 后点 2 自身预测不变、但 `w*` 必变；`support_calibration.py:103-104` 取 `frozen_initial_tensors()/frozen_initial_parameters()`，`:117`/`:121` 传 `initial=frozen_*` |
| 3 | 交叉拟合泄漏拒绝、折内归一化只由该折确定 | `test_crossfit_returns_oof_rows_and_refuses_leaks`、`test_oof_gate_rows_are_grouped_per_source_task` | **2 passed** | `crossfit.py:97 assert_task_is_oof`；`FoldNormalizer.fit` 只吃该折 24 个源任务 |
| 4 | 条件与 4 维变量真改几何、参考面积冻结、基准不是角点 | `test_uniform_twist_changes_geometry_not_just_provenance`、`test_area_stays_frozen_across_the_active_subspace`、`test_baseline_feature_is_the_real_baseline_not_a_corner`、`test_baseline_design_is_the_real_baseline_not_a_corner` | **4 passed** | 四段 section twist 同值 → 全翼固定扭转（`geometry.py:51`）；192 个 .vsp3 回读 Sref 相对偏差最坏 **0.0**、Bref **1.27e-16** |
| 5 | alpha 是输入不被反解、且 L = q S CL | `test_alpha_is_an_input_not_a_solved_quantity`、`test_lift_identity_l_equals_q_s_cl` | **2 passed** | P0 的 32 行 `alpha_solver_used` 全为 false；`L = q*Sref*CL` 重算最坏相对偏差 **0.0**（与 `evaluator.py:348/366` 恒等式一致） |
| 6 | 缓存/进程隔离、每次尝试都先登记再计费 | `test_a_de_cell_charges_exactly_its_budget` | **1 passed** | ledger 侧 reserve/settle 分离；counter `cache_hits=42,215` 与 `fresh_solver_evaluations=55,065` 相加等于 97,280 次计费 |
| 7 | 反馈反事实：特征不吃未见标签、更新只走 prefix | `test_learning_arms_take_different_guided_designs_than_sobol`、`test_shared_support_and_exploration_are_identical_across_arms`、`test_policy_features_never_expose_unseen_labels`、`test_train_policy_updates_only_on_the_prefix` | **4 passed** | `route_b.py:63 policy_features` 只含 design/自身历史统计；7 臂前 16 点共享（P4 实测 5 个共享支持点 design_key 逐位相同） |
| 8 | 所有尝试先登记、不可退款、哈希链可重放 | `test_ledger_reserve_charges_before_and_never_refunds`、`test_ledger_refuses_a_stage_that_would_break_its_cap`、`test_ledger_refuses_a_campaign_that_would_break_the_total`、`test_ledger_is_hash_chained_and_replays` | **4 passed** | 独立重走 **194,560** 行 SHA-256 链，n_problems = **0**，链头 `b6434523…3366a`；九阶段 charged 全部 ≤ cap |
| 9 | 不删轨迹、不造 global regret、断点续跑不重复买 | `test_run_p1_is_resumable_without_rebuying_rows`、`test_failed_evaluations_are_still_charged_and_recorded`、`test_check_trajectories_flags_a_rebought_design` | **3 passed** | P1 resume 用 manifest_digest 封存；P4 840 条轨迹逐条查 design_key 无重复购买；`cache_hits` 是真实复用而非重复计费 |

**合计 25 个门禁测试全部通过**（2+3+2+4+2+1+4+4+3）。

## 2. 独立复算（10 组，全部由 A5 自建脚本重算）

| 复算项 | 独立读数 | 与被审报告是否一致 |
| --- | --- | --- |
| 账本哈希链 | 194,560 行逐行重算，`_prev` 链接连续，n_problems = **0** | 一致 |
| 账本计费 | P0 32 / P1 10,240 / P2 3,072 / P3 3,584 / P4 53,760 / P5 9,216 / P6 13,824 / P7 1,536 / R 2,016 = **97,280** | 一致 |
| 预算上限 | 九阶段 cap 求和 **100,000**，over_cap = {}，余额 **2,720** | 一致 |
| P1 原始行 | 40 文件 / **10,240 行** / n_bad = 0；四活动变量全在冻结 box 内；Sref 最坏偏差 **1.705e-13 m²**；max|CL| 0.3949 | 一致 |
| L = q S CL | P0 32 行全部复核，最坏相对偏差 **0.0**（浮点逐位相等） | 一致（另一工具用容差口径得 3.934e-16，同量级） |
| P2 封存 query | 24 任务 / **3,072** 条 / **3,072** 个唯一 design_key / 跨任务复用 **0** | 一致 |
| P3 轨迹 | 112 文件 / 3,584 行历史；长度、无重复购买、best_cl=max、anytime 单调且等于前缀实测最大值 → n_problems = **0** | 一致 |
| P4 轨迹 | 840 文件 / 53,760 行历史；同口径检查 → n_problems = **0** | 一致 |
| P4 主终点 | 任务内先对 5 个种子取均值再配对：CMTE −0.000259（7+/17−）、COND_JT −0.000335（5/19）、COND_MAML −0.000267（6/18）、EQUAL −0.000275（7/17）、STACKING −0.000351（5/19）、TWO_JT −0.000344（5/19） | 一致到 1e-12 |
| P6 不变量 | 144 cells、六组 mean_best_cl 全部 **0.27617773845567456**、max_spread = **0.0** | 一致，且独立证实「走满 96 点则 best_cl 与顺序无关」 |
| 几何交付 | index 192 条 / 磁盘 **192** 个 .vsp3 / n_failures 0 / 逐个重算 sha256 **n_bad_sha = 0** / Sref 0.0 / Bref 1.27e-16 | 一致 |
| 账本导出 | rows 194,560、total_charged 97,280、n_shards 389、chain_head 与实时链头**相同** | 一致 |

审计自身的机器可读产物：`results/cmte1/review/a5_audit.json`（`total problems = 0 → OK`）。

## 3. 保留意见与已知限制（不掩盖）

1. **同源自审**：见 §0。A5 由 Lead 同一执行体完成，只在方法上做了隔离，不具备真正第三方的独立性。
2. **`docs/planning/cmte_1_budget_and_protocol.json` 的 `stages[].cap` 与 `contract.STAGE_BUDGETS` 一致，但前者是计划文档、后者才是运行时真值**：复核以运行时代码常量 + 账本实际计费为准，两者相互印证（求和均为 100,000）。
3. **A5 未复核物理正确性**：RCAIDE VLM 求解器本身的精度不属本战役可证范围；A5 只验证「同一求解器下，合同要求的不变量（Sref 冻结、L=qSCL、alpha 输入、扭转生效）是否被实现满足」。
4. **未花的 2,720 次额度**（P0 余额 992 + R 余额 1,728）为事前预留、事后未用，审计确认**没有被隐性消耗**，也没有事后追加的未登记评价。

## 4. 复现入口

```bash
cd D:/RCAIDE/.worktrees/cmte1-20261129
TEMP=<wt>/_pytmp TMP=<wt>/_pytmp D:/Anaconda/envs/RCAIDE/python.exe research/concorde_metaopt/cmte1/scripts/audit_a5.py
TEMP=<wt>/_pytmp TMP=<wt>/_pytmp D:/Anaconda/envs/RCAIDE/python.exe -m pytest research/concorde_metaopt/tests/ -q -p no:cacheprovider -k cmte1
```

全套 cmte1 测试：**241 passed, 2244 deselected, 5 warnings in 91.60 s**（新增 7 个是 `test_cmte1_audit_a5.py` 对本审计脚本自身的测试）。

## 5. 审查结论

| 维度 | 结论 |
| --- | --- |
| §9 九条必过检查 | **9/9 通过**（25 个门禁测试全绿） |
| 预算核算 | **通过**（97,280 / 100,000，无超限、无未登记评价） |
| 账本完整性 | **通过**（194,560 行哈希链重放，0 问题） |
| 交付清单 §11 | **通过**（原始行、账本、192 个可编辑几何、图+CSV、复核记录齐备） |
| 独立性 | **受限**（同源自审，已在 §0 如实披露） |

**A5 结论：实验执行与交付满足 issue #17 的合同要求；主终点读数为 NEGATIVE_TRANSFER，且该负面结论已被独立复算确认，不是实现错误造成的假阴性。**
