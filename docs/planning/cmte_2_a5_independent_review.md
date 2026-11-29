# CMTE#2 · A5 独立复核记录（S4 启动门禁）

> 复核对象：`research/cmte-2-advantage-validation` 分支上 S0 / S1 / S2 / S3A / S3B 的全部已落盘产物，以及
> `docs/planning/cmte_2_preregistration.md` 与 `docs/planning/cmte_2_budget_and_protocol.json`。
> 复核依据：issue #18 §5 门禁条文 + 预注册 §7.1 的九项必复核内容。
> 复核结论：**GO（13 项检查全部通过，0 失败 0 跳过，主对比由原始轨迹独立重算且逐位一致）**。
> 生效范围：本记录只覆盖 S4 启动前的门禁；S4–S8 与 R 尚未执行，不在本记录的复核范围内。

## 0. 独立性声明（如实披露，不得省略）

本战役只有单一执行体：Lead 同时承担 A1–A4 的实现工作，A5 的复核脚本与复核记录也由同一执行体编写并在同一台机器上运行。因此：

1. **A5 的「独立」仅指独立于生产路径**：复核脚本 `research/concorde_metaopt/cmte2/scripts/audit_a5.py` 只 import `contract`（常量表），
   不 import 任何生产阶段模块（`s0/s2/s3a/s3b/route_b/analysis/decision`），所有统计量用 `hashlib` / `statistics` / 裸循环从原始行重算。
2. **只读原始产物**：输入是 `results/cmte2/**` 下的 jsonl/json 原始行与 `docs/planning/*.json`，不读阶段 summary 里已经算好的结论值作为输入
   （唯一的例外比对对象：把 summary 里的 `mean_difference` 当作**被检验对象**，用重算值去对，而不是拿来当输入）。
3. **门禁实跑**：`pytest -k cmte2` 分组实跑，不引用历史报告里的 passed 数字。
4. **零气动预算**：本次复核 `aerodynamic_evaluations = 0`，不产生任何新求解。

**仍未消除的限制：同源实现者做复核，本记录不能替代真正第三方审计。** 这一句在回执中原样保留，不做「独立第三方」的表述。

## 1. 预注册 §7.1 九项必复核内容（逐条实测）

执行命令：

```text
TEMP=<wt>/_pytmp TMP=<wt>/_pytmp D:/Anaconda/envs/RCAIDE/python.exe research/concorde_metaopt/cmte2/scripts/audit_a5.py
```

机器可读产物：`results/cmte2/review/a5_audit.json`（`gate = GO`，`n_checks = 13`，`n_passed = 13`，`n_failed = 0`，`n_skipped = 0`，`aerodynamic_evaluations = 0`）。

| # | §7.1 要求 | 对应审计检查 | 状态 | 实测读数 |
| ---: | --- | --- | --- | --- |
| 1 | 账本：重走哈希链、逐阶段求和、与冻结 cap 比对 | `LEDGER` | **ok** | 33,024 行逐行重算 SHA-256 链，`n_problems = 0`；charged_total **16,512 / 100,000**，remaining **83,488**；charged `{S0:128, S2:3072, S3A:4096, S3B:9216}`，settle 侧同值；链头 `9d99a7d7643b690abd535a1ec164d187700645aed52d03cf89280975d326963a` |
| 2 | S0：32 条 CMTE#1 P0 行逐位复现（容差 1e−9） | `S0_REPRO` | **ok** | 32 行，`n_mismatch = 0`，**worst_abs_delta = 0.0** |
| 2 | S0：新条件冒烟 96 行的不变量 | `S0_SMOKE` | **ok** | 96 行 / 24 任务，全 VALID，CL 0.07769822051602031 – 0.37399440443239956；`alpha_solver_used` 全假；参考面积最坏偏差 **5.684341886080802e-14 m²**；`L = q·S·CL` 最坏相对偏差 **4.2886320243096574e-16** |
| 3 | S2：24 任务 × 128 封存 query、跨任务零复用 | `S2_SEALED` | **ok** | 24 任务 / **3,072** 条 / **3,072** 个唯一 design_key，块内与跨块均无重复 |
| 3 | S2：与 CMTE#1 旧 test 条件零重合 | `S2_VS_OLD` | **ok** | n_new = 24、n_old = 24、**n_clashes = 0** |
| 4 | S3A：anytime 单调、末点等于报告 best、不重复购买 | `S3A_TRAJ` | **ok** | **64** 文件 / budget 64；逐条查 anytime 单调、`best_cl == 末检查点`、history 长度、design_key 无重复 → `n_problems = 0` |
| 5 | S3B：同上，且六组格子数 = 96 轨迹 × 96 次 | `S3B_TRAJ` | **ok** | **96** 文件 / budget 96；同口径检查 → `n_problems = 0` |
| 6 | 主对比复算：A 族 CMTE−JT / CMTE−MAML | `S3A_PRIMARY` | **ok** | 从 64 条原始轨迹独立重算，任务内先对 2 个重复取均值再配对；**worst_abs_delta = 0.0**（容差 1e−6）。anytime：CMTE−JT = **0.0**（8 平）、CMTE−MAML = **+4.369142023915123e-3**（8 正 0 负）；best CL：CMTE−JT = **0.0**（8 平）、CMTE−MAML = **+1.4477430918095197e-4**（5 正 3 负） |
| 6 | 主对比复算：B 族 B3−B1 / B3−B2（含 5 个 factor 对比） | `S3B_PRIMARY` | **ok** | 从 96 条原始轨迹独立重算 4 族共 **14** 个对比，**worst_abs_delta = 0.0**。primary_anytime：CMTE−JT = **0.0**（8 平）、CMTE−MAML = **+7.801642358739591e-4**（2 正 0 负 6 平）；primary_best_cl：CMTE−JT = **0.0**、CMTE−MAML = **+9.712049409029283e-4**（1 正 0 负 7 平）；factor_anytime 的 `B_META_VS_REFERENCE` = **−8.470855422198730e-3**（0 正 **8 负**） |
| 7 | 预算 JSON：九阶段 + S8 八分量 + R 六分量 | `BUDGET_JSON` | **ok** | `n_stages = 11`，`total = 100,000`，`s8_components_sum = 2048`，`r_components_sum = 10400`；每阶段 factors 连乘 == cap，`n_problems = 0` |
| 8 | 泄漏检查：按 §5.1 获准清单逐目录扫描 | `LEAK` | **ok** | 扫描 24 个 test 条件 × 全部轨迹与摘要；`n_condition_compared = 160`、`n_without_condition = 0`；ledger reserve note 中命中 test 任务的行 **3,168** 条，**全部落在获准阶段 S0 / S2**；S1 模型产物与 S3A/S3B 轨迹中零命中 |
| 9 | §4.4 级联规则必须与代码一致 | `CASCADE` | **ok** | 独立重写一遍级联读法，与 `cmte2/decision.py:classify` 在 **288** 个构造用例上逐例比对（覆盖五级结论 × 阈值边界 × bootstrap 缺失）→ `n_problems = 0` |
| — | 交付纪律：所有阶段摘要保留证据范围声明 | `DISCLOSURE` | **ok** | 4 个阶段 summary 全部带 `evidence_scope = RCAIDE_VLM_INTERNAL_ONLY` 与 `physics_validated = false` |

**合计 13 项检查全部通过，0 失败，0 跳过。**

## 2. 独立复算明细（A5 自建脚本，只读原始行）

| 复算项 | 独立读数 | 与被审报告是否一致 |
| --- | --- | --- |
| 账本哈希链 | 33,024 行逐行重算，`_prev` 链接连续，`n_problems = 0` | 一致 |
| 账本计费 | S0 128 / S2 3,072 / S3A 4,096 / S3B 9,216 = **16,512**，余额 **83,488** | 一致 |
| 账本计数器 | `cache_hits = 6,176`、`fresh_solver_evaluations = 10,336`（合计 16,512） | 一致（两者相加等于总计费） |
| 预算上限 | 11 个阶段 cap 求和 **100,000**；S8 八分量 **2,048**；R 六分量 **10,400** | 一致 |
| S0 复现 | 32 行，worst_abs_delta **0.0**（容差 1e−9） | 一致 |
| S0 冒烟 | 96 行 / 24 条件，Sref 最坏偏差 **5.684e-14 m²**，`L = qSCL` 最坏相对 **4.289e-16** | 一致 |
| S2 封存 | 24 任务 / **3,072** 条 / **3,072** 唯一 / 跨任务复用 **0** / 与旧 test 重合 **0** | 一致 |
| S3A 轨迹 | 64 文件 / 4,096 行历史；长度、单调、末点、无重复购买 → `n_problems = 0` | 一致 |
| S3A 主族 | anytime CMTE−JT = 0.0（8 平）、CMTE−MAML = +4.369142023915123e-3（8+/0−）；best CL CMTE−JT = 0.0、CMTE−MAML = +1.4477430918095197e-4（5+/3−） | 一致到 0.0（逐位相同） |
| S3B 轨迹 | 96 文件 / 9,216 行历史；同口径检查 → `n_problems = 0` | 一致 |
| S3B 四族 14 对比 | 全部 **worst_abs_delta = 0.0**，含 `n_positive` / `n_negative` / `n_tied` | 一致到 0.0（逐位相同） |
| 泄漏扫描 | 24 个 test 条件 × 160 处比对；获准阶段外零命中 | 一致 |
| 级联一致性 | 288 个构造用例与 `decision.py` 逐例一致 | 一致 |

## 3. 保留意见与已知限制（不掩盖）

1. **同源自审**：见 §0。A5 由 Lead 同一执行体完成，只在方法上做了隔离，不具备真正第三方的独立性。回执必须原样带上这句披露。
2. **A5 未复核物理正确性**：RCAIDE VLM 求解器本身的精度不属本战役可证范围；A5 只验证同一求解器下合同要求的不变量（Sref 冻结、`L = qSCL`、alpha 是输入、扭转真进几何）被实现满足。
3. **S1 与模型训练不可重算**：S1 报 0 气动评价，训练本身是随机优化；A5 只核了「S1 产物与 bundle 的 sha256 稳定、λ=1.0 由五 seed 一致选出、`aerodynamic_evaluations = 0`」，没有（也无法）独立重跑训练来复现 1.929e−07 这类数字。
4. **S3B 的 anytime 面积口径与 S3A 不同**：路线 B 用六检查点**等权均值**（`route_b.summarise_rollouts` 既有口径），路线 A 用阶梯积分 ÷(64−5)。A5 为此写了两套独立实现（`_anytime_area` 与 `_b_anytime_area`），并在预注册 §3 明确禁止两份报告混用口径。**引用任一数字时必须同时说明口径。**
5. **`p_value_raw` 在 S3B 大量为 None**：全平/置换检验退化时只有 `p_value_holm` 有值。回执引用显著性一律用 `p_value_holm`，不得把 `None` 读成「不显著所以无效应」。
6. **S4 尚未启动**：本记录只是启动门禁，不代表 S4 已执行或已有任何 test 读数。S4 的 24 个 test 任务此前已被 S0 冒烟（96 次）与 S2 封存（3,072 次）评价过，因此 S4/S6 读数**不能宣称在完全盲测任务上取得**（预注册 §0.1 已写明）。
7. **B0 参考臂的保守性**：S3B 的 B0 在全部 4,096 候选上做 GP-EI argmax（无 64 动作集限制），docstring 明确记为「偏向参考臂不利」之外的保守选择；A5 核了它确实是 `GP_EI_MAXIMISE_CL` 而非零参数 argmax（`test_gp_ei_is_maximising_cl_not_minimising_it` 实跑通过）。

## 4. 复现入口

```bash
cd D:/RCAIDE/.worktrees/cmte2-20261129
TEMP=$PWD/_pytmp TMP=$PWD/_pytmp D:/Anaconda/envs/RCAIDE/python.exe research/concorde_metaopt/cmte2/scripts/audit_a5.py
TEMP=$PWD/_pytmp TMP=$PWD/_pytmp D:/Anaconda/envs/RCAIDE/python.exe -m pytest research/concorde_metaopt/tests/ -q -p no:cacheprovider -k cmte2
```

全套 cmte2 测试：**247 passed, 2496 deselected**（`-k cmte2`，约 10 s）。分文件：
contract 24 / split 14 / experts_v2 17 / fusion 17 / route_b 26 / s1 18 / ledger 10 / s0 10 / s2 11 /
arms_v2 13 / models 8 / s3a 8 / s3b 25 / analysis 14 / decision 14 / audit 18。

账本交付形态：`results/cmte2/ledger/ledger_summary.json` + `ledger_tail.jsonl.gz`（4.3 MB，gzip 全链，可 gunzip 后逐行重放复得同一个链头）
+ 66 个封片 `shards/shard_XXXX_*.json`；raw `ledger.jsonl` 按 CMTE#1 同样策略不进仓库（`.gitignore` 第 119 行）。

## 5. 审查结论

| 维度 | 结论 |
| --- | --- |
| §7.1 九项必复核内容 | **9/9 通过**（展开为 13 项审计检查，全部 ok） |
| 预算核算 | **通过**（16,512 / 100,000，无超限、无未登记评价） |
| 账本完整性 | **通过**（33,024 行哈希链重放，0 问题） |
| 主对比独立重算 | **通过**（S3A 与 S3B 共 18 个对比，全部 worst_abs_delta = 0.0） |
| 泄漏 | **通过**（test 条件只出现在获准的 S0/S2 与尚无产物阶段） |
| 级联规则一致性 | **通过**（288 用例） |
| 独立性 | **受限**（同源自审，已在 §0 如实披露） |

**A5 结论：S0/S1/S2/S3A/S3B 的产物满足 issue #18 与预注册文档的合同要求，门禁 GO，S4 可以启动。**
本结论不构成对 CMTE 相对单专家优势的任何判断——优势判断只能在 S4（路线 A）与 S6（路线 B）的 24 / 12 个新 test 任务上按预注册 §4.4 的级联规则给出。
