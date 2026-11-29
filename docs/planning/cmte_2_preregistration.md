# CMTE#2 预注册：S4–S8 与 R 阶段冻结协议

- 文档 ID：cmte2.preregistration.v1
- 战役：CMTE2（GitHub issue #18，仓库 QingYangJin/RCAIDE_Supersonic）
- 分支：research/cmte-2-advantage-validation
- 开发起点：e8aacf780c12763b7ee8709d1ca1774793981f92
- 状态：FROZEN（写定后不再改动；任何改动必须以新文档 ID 追加，并在回执中披露改动前后差别）
- 证据边界：RCAIDE_VLM_INTERNAL_ONLY / physics_validated = false
- 本文件的作用：issue #18 §5 要求「S4–S7 在预注册和独立复核后执行」「S5/S6 子集、模型种子/支持种子、阈值、方法及停止规则事先冻结」。本文件逐项冻结这些内容，并由 A5 复核后给出 GO/NO-GO。

---

## 0. 冻结输入（SHA-256）

以下哈希在冻结时刻计算，S4 启动前不得改变；任何一项变化都必须暂停并公开说明。

| 对象 | 路径 | SHA-256 |
|---|---|---|
| 合同 | research/concorde_metaopt/cmte2/contract.py | 0c8964a47b25e3e69f2b0a715aa84f12eae54d4d311be0fffe15c039c20931c5 |
| 划分 | research/concorde_metaopt/cmte2/split.py | f7337ea65b22fa284bc293b50013129c4aec9db9d1bde7f0cc2dd0833d398d1c |
| 路线B 协议 | research/concorde_metaopt/cmte2/route_b.py | 3dea1bcfe81580693daf5627aeb4d890adabe55eea647a72185cc1ad30612576 |
| 路线B 阶段 | research/concorde_metaopt/cmte2/s3b.py | 8f7b0d8e70c4c8bcf1dabd83097f23211137c7d1cb093d32672750218df30605 |
| 路线A 分析 | research/concorde_metaopt/cmte2/analysis.py | d87f6e216f51a556c958f7c11b362d883097f046e8e3865e3924b9910c6e92e8 |
| 模型索引 | results/cmte2/models/models_index.json | 71a8d487284e81d4f95d1a3421fd834d29c92e0b0daadb81a982a0785d47ba42 |
| S1 选参报告 | results/cmte2/s1/s1_report.json | f5705bbb29e52caa3dc4b9c7cf13bcc1084af0c8e17f86506f894054045b5467 |
| S2 封存摘要 | results/cmte2/s2/s2_summary.json | e56e4b715df18dde5146ea12e567e16b007f0830ce5729f3f8e91d4ed812c9bb |
| 冻结模型 seed 7 | results/cmte2/models/models/seed_7/bundle.pkl | b6f70a123b31b249732190ad62c99268d8a22332d3b626a917356a5ea96f8f69 |
| 冻结模型 seed 19 | results/cmte2/models/models/seed_19/bundle.pkl | d9e7466c438c6bb7ea86e5480a33abe0f5d2e02dadf5bc514ac0de44130eccc1 |
| 冻结模型 seed 43 | results/cmte2/models/models/seed_43/bundle.pkl | b13721200194e60c89ca49523ecb958320249d75661ad84eddd241838c3bea7c |
| 冻结模型 seed 71 | results/cmte2/models/models/seed_71/bundle.pkl | fd3d0bdfe075245f399263b2f95a7de8ac918db1dce75a9fa66a3b431ce4ec89 |
| 冻结模型 seed 101 | results/cmte2/models/models/seed_101/bundle.pkl | 61b8f644dc97b7a551d444282f22888e54e915e53dc53864c9fa82fd1793a0d5 |

冻结的划分指纹：split_fingerprint = 6fc8a3642cdb509896960f115439b8340d2f0b937fabfbbaec57aef092e0a06e。
冻结的 P1 复用清单：manifest_digest = 1d8cc34bd59ad2ce195c22718ab710d2（40 任务 × 256 = 10,240 行）。
冻结的融合尺度：lambda_base = 1.0（五个模型 seed 在 S1 上一致选中，见下 §4.3）。

### 0.1 已在冻结前揭盲的开发数据（必须披露）

以下数据在写本文件之前已经产出并被读过，因此它们只能作为**开发证据**，不能作为确认性检验：

1. **S0 新条件冒烟**：24 个 test 条件 × 4 个设计（基准 + 3 个 LHS 点，seed 20261216）= **96 次真实评价**，96 行全部 VALID，CL 落在 0.0777–0.3740。用途仅为载体验证（参考面积、升力恒等式、扭转均匀性、alpha 不作反解），**未参与任何选参、选阈值或子集选择**；但这 96 个 (条件, 设计) 标签确实存在，必须如实承认。
2. **S2 封存 query**：24 个 test 条件 × 128 个封存设计 = 3,072 次真实评价，全部 VALID，CL 落在 0.0696–0.4138。这是合同要求先在模型/选参锁定后再生成封存的评测集；标签已产出但从未用于选参。
3. S1（source/val 上的选参与 λ 扫描，1,851.71 s，0 气动评价）；
4. S3A（8 val × 4 臂 × 2 seed × 64，4,096 次）；
5. S3B（8 val × 6 组 × 2 seed × 96，9,216 次，本文件写作时仍在执行）。

**因此准确表述是**：24 个 test 任务的标签并非「完全未揭盲」——S0 冒烟（96 行）与 S2 封存 query（3,072 行）已经存在。S4 的第一次性在于：**这些 test 条件是第一次被用于含有学习臂（JT / MAML / CMTE）的搜索轨迹**，而在 S0/S2 中它们只用于载体验证与封存评测。本文件冻结的全部阈值、子集、种子与判定规则均未读取上述任何一行标签：S5/S6 子集按 sha256("CMTE2-PREREG|"+task_id) 排序确定（纯 id 哈希，与标签无关），阈值直接取自 contract，种子取自 contract.MODEL_SEEDS，均不依赖 S0/S2 的 CL 取值。

**这一披露也带来一个必须写进回执的限制**：S4/S6 的读数不能宣称是在完全盲测任务上取得的；它们是在「条件已用于载体验证与封存评测、但未用于任何选参」的任务集上取得的。该限制与 issue #18 的原始设计一致，不构成违规，但不得省略。

---

## 1. 冻结的测试任务与子集

### 1.1 24 个新 test 任务（全部冻结，来自 split.build_split()["test"]）

| # | task_id | alpha_deg | twist_deg | 分层 | 预注册哈希前 12 位 |
|---:|---|---:|---:|---|---|
| 1 | tst2_01 | 3.4905 | 0.6337 | in_domain | ef44b11ecf92 |
| 2 | tst2_02 | 5.7223 | -0.2841 | in_domain | 2c13bf277253 |
| 3 | tst2_03 | 3.9898 | -0.0996 | in_domain | 74e645016372 |
| 4 | tst2_04 | 6.8911 | 0.3242 | in_domain | 5cd4c308e34a |
| 5 | tst2_05 | 6.6071 | -0.5857 | in_domain | 3b9db4660dd6 |
| 6 | tst2_06 | 4.4867 | -0.4268 | in_domain | 25c098387528 |
| 7 | tst2_07 | 5.4451 | 0.7703 | in_domain | 4aeae12d6e7a |
| 8 | tst2_08 | 5.7561 | 1.0148 | in_domain | aceefc130a35 |
| 9 | tst2_09 | 7.0437 | -0.7171 | near_offset | ca987a4bc7f2 |
| 10 | tst2_10 | 6.1968 | -1.0705 | near_offset | 6fbb2111304b |
| 11 | tst2_11 | 2.7782 | 0.8914 | near_offset | ad9b77f30b1e |
| 12 | tst2_12 | 4.8238 | 1.1963 | near_offset | 364425f98e80 |
| 13 | tst2_13 | 5.2151 | -1.2203 | near_offset | 3e312885387d |
| 14 | tst2_14 | 7.4021 | -0.9893 | near_offset | 7b8ae1626e59 |
| 15 | tst2_15 | 2.4277 | 0.0807 | near_offset | d600203ada2e |
| 16 | tst2_16 | 4.0750 | 1.4497 | near_offset | 57fc13b22ef4 |
| 17 | tst2_17 | 3.6050 | 1.5253 | far_offset | f40dc8cac5db |
| 18 | tst2_18 | 7.8657 | 0.3864 | far_offset | 1022934c8e79 |
| 19 | tst2_19 | 4.7203 | -1.6178 | far_offset | 2bbc6ef07184 |
| 20 | tst2_20 | 6.3185 | 1.7915 | far_offset | 6a8f938b852f |
| 21 | tst2_21 | 3.1117 | 1.9476 | far_offset | 72231f1d2e6d |
| 22 | tst2_22 | 2.5041 | -1.7690 | far_offset | ea631fcbb309 |
| 23 | tst2_23 | 2.0529 | -1.4847 | far_offset | d67df98a247b |
| 24 | tst2_24 | 7.6345 | -1.8392 | far_offset | e5ff009ba6b5 |

「预注册哈希」= sha256("CMTE2-PREREG|" + task_id) 的前 12 个十六进制字符。它只用于**无主观选择地**冻结子集，不涉及任何标签。

### 1.2 S4 任务集（A 主实验）

- 任务集 = 全部 24 个 test 任务（8 in_domain + 8 near_offset + 8 far_offset）。
- 计费 = 24 × 4 臂 × 5 配对重复 × 64 = 30,720（= contract.STAGE_BUDGETS["S4"]）。

### 1.3 S5 任务集（DE/PSO，6 个）

按 §1.1 的预注册哈希在层内排序后取前若干个，冻结为：

| 顺序 | task_id | 分层 |
|---:|---|---|
| 1 | tst2_06 | in_domain |
| 2 | tst2_02 | in_domain |
| 3 | tst2_05 | in_domain |
| 4 | tst2_07 | in_domain |
| 5 | tst2_12 | near_offset |
| 6 | tst2_13 | near_offset |

- 计费 = 6 × 2 后端 × 4 臂 × 2 重复 × 128 = 12,288（= cap）。
- 该子集只覆盖两层（4 域内 + 2 近偏移），**不覆盖 far_offset**；这一限制在回执中必须与读数一起披露。

### 1.4 S6 / S7 任务集（B 主实验，12 个）

按同一哈希排序，冻结为「全部 8 个 in_domain + near_offset 前 4 个」：

| 顺序 | task_id | 分层 |
|---:|---|---|
| 1 | tst2_01 | in_domain |
| 2 | tst2_02 | in_domain |
| 3 | tst2_03 | in_domain |
| 4 | tst2_04 | in_domain |
| 5 | tst2_05 | in_domain |
| 6 | tst2_06 | in_domain |
| 7 | tst2_07 | in_domain |
| 8 | tst2_08 | in_domain |
| 9 | tst2_12 | near_offset |
| 10 | tst2_13 | near_offset |
| 11 | tst2_16 | near_offset |
| 12 | tst2_10 | near_offset |

- 关系必须成立并写成断言：S5 子集 ⊂ S6 子集 ⊂ S4 全集。S4 的 24 个任务包含 S6 的 12 个，S6 的 12 个包含 S5 的 6 个。
- S6 计费 = 12 × 6 组 × 3 重复 × 96 = 20,736（= cap）。
- S7 计费 = 12 × 2 新组 × 3 重复 × 96 = 6,912（= cap）；S7 的两个新组为 A1B0 与 A1B1，其匹配的 A0 组直接复用 S6 的 B0（A0B0）与 B3（A0B1）轨迹，不重复计费。
- S6/S7 同样不覆盖 far_offset；这一限制必须与读数一起披露，且**禁止**在 S8 之后用 far_offset 任务补测来改变结论（那属于 R 阶段的追加检验，需单独预登记）。

---

## 2. 冻结的种子规则

### 2.1 S4（A 主实验，五个配对重复）

issue #18 §5 原文要求「主 A 五配对重复使用五独立模型训练 seed 与共同优化 seed」。本文件按此冻结：

- 模型训练 seed（五个，独立训练）：7, 19, 43, 71, 101（= contract.MODEL_SEEDS）。
- **共同优化 seed：S4_OPT_SEED = 20261129。** 五个重复共用这一个 seed，它决定：
  - 2048 点候选池的抽样种子；
  - 5 点支持集与 3 点共同探索点的抽样种子；
  - 约束贝叶斯优化器的随机流。
- 因此五个重复之间的差别**只来自冻结模型 bundle**（学习臂的 8 个引导点由该 bundle 条件化后预测排序产生）。对于 SOBOL_BO 臂（无模型），五个重复在数学上完全一致；这是设计的必然结果，不是缺陷。报告时必须写明：SOBOL 的重复内方差为 0，其配对区间只反映任务间差异。
- 与既有实现的差异（必须在回执中披露）：S3A/S3B（开发阶段）把模型 seed 同时当作优化 seed 传入，导致「独立模型 + 独立初始化」联合重复；S4 改为固定 S4_OPT_SEED，方满足合同要求。该改动只影响 S4/S5 的实现调用，不改变任何已发表读数。

### 2.2 S5（DE/PSO）

- 模型训练 seed（两个重复）：7, 19（= MODEL_SEEDS[:2]）。
- **共同优化 seed：S5_OPT_SEED = 20261129**，与 S4 同一约定：支持集、初始种群、DE/PSO 随机流、停滞重启种子全部由它决定。
- 支持集：每任务固定 5 点（由 S5_OPT_SEED 决定），四个臂共享同一支持标签；某点求解失败时保持缺失，该臂记 SUPPORT_INCOMPLETE_FALLBACK，**不允许免费补 K**。
- DE/PSO 后端参数、种群 16、停滞重启上限 16 次、预算 128 全部沿用 cmte1/p5_backends.py 的已审计实现；唯一改动是 concentration_threshold=0.0（若该后端需要），以及随机种子的传递方式。

### 2.3 S6 / S7（B 主实验，三个重复）

- 三个重复 = 模型 seed 7, 19, 43，**同时**驱动该重复的 rollout/policy 随机流（联合重复）。这是一处必须披露的简化：B 阶段不采用「共同 rollout seed」，因此 B0（无模型评分）的三次重复是三次独立的随机抽取，彼此不同，能给出非零的重复内方差。
- 策略训练 seed 固定为 POLICY_SEED = 7，且策略只训练一次（训练语料是 32 个 source 任务的已付费 P1 标签，与 test 任务无关），三个重复共享同一个冻结策略。B1/B2/B3 共用同一策略主体与同一输入语义（这一点由 route_b.train_group_policies 的结构保证：META_OBJECTIVE 只训练一个 body，六组共享）。
- label bank 种子：BANK_SEED = 20261129；候选池 4096、动作集 64、预算 96（含同一 16 点 warm start）全部冻结。
- 若某重复的某组因实现原因无法完成，按 IMPLEMENTATION_INCOMPLETE 处理并披露，不得用其它重复补位。

---

## 3. 冻结的指标与积分规则

### 3.1 路线 A（S3A/S4）

- anytime 曲线取值点：B = 5, 8, 16, 32, 64（= contract.ROUTE_A_CHECKPOINTS）。
- 归一化 anytime 面积 = 阶梯积分除以（末检查点 − 首检查点），即
  area = sum over i of (p[i+1] − p[i]) * v[i], 再除以 (64 − 5) = 59，
  其中 p = [5,8,16,32,64]，v[i] 为前 p[i] 次评价内的最好可行 CL。实现见 cmte1/stats.py:anytime_area。
- 主端点 1：归一化 anytime 面积（越大越好）。
- 主端点 2：B = 64 时的最好可行 CL（越大越好）。
- 辅助端点（只描述，不作验收）：B = 8/16/32 的最好 CL、初始化 16 点的真实质量、达标概率与达标成本、模型训练摊销。

### 3.2 路线 B（S3B/S6/S7）

- anytime 曲线取值点：B = 16, 32, 48, 64, 80, 96（= contract.ROUTE_B_CHECKPOINTS）。
- 主端点 1：上述检查点上的 anytime 最好 CL 的均值（route_b.summarise_rollouts 的既有口径，六个检查点等权平均）。这一口径**不是**路线 A 的阶梯积分，两份报告不得混用；回执必须写明各自口径。
- 主端点 2（次要）：B = 96 时的最终最好可行 CL。
- 辅助端点：总回报 total_return、有效评价数、失败数、warm start 命中率。

### 3.3 统计单位与重复

- 统计单位 = 任务（S4 为 24 个 test 任务；S6/S7 为 12 个 test 任务）。
- 重复先在任务内平均，再在任务层面做配对比较。
- 区间与检验：任务级配对 bootstrap 4,000 次重采样；任务级配对置换检验 4,000 次；两者均以 20261129 为固定种子。
- 平局与失败保留：失败或缺失的端点不参与该任务对（但必须在回执里报告缺失数量），不得用插补或删除任务来抬高显著性。

---

## 4. 冻结的对比族与多重校正

### 4.1 S4 主族（两个成员，Holm 校正）

- 对比 1：CMTE_V2_BO − COND_JT_BO；
- 对比 2：CMTE_V2_BO − COND_MAML_BO。
- 每个端点（anytime 面积、B=64 最好 CL）各自构成一个两成员 Holm 族；两族都报告，但**验收以 anytime 面积族为主端点**，最好 CL 族用于非劣判定。
- 描述性族（不作验收门）：三个学习臂 − SOBOL_BO。Sobol 只锚定绝对水平。

### 4.2 S6 主族（两个成员，Holm 校正）

- 对比 1：B3_CMTE_SCORE_META − B1_JT_SCORE_META；
- 对比 2：B3_CMTE_SCORE_META − B2_MAML_SCORE_META。
- 主端点 = anytime 面积（16..96 检查点均值）；次要端点 = B=96 最好 CL。
- 描述性族（3 个成员，仅报告，不作验收）：B3 − B0（GP-EI 参考）、B3 − B4（监督采集）、B3 − B5（冻结元策略，关目标适应）。
- 因子对比（route_b.factor_contrasts 的既定五项）全部报告，但只有上述两项进入验收。

### 4.3 S7 主族（2 个主效应 + 1 个交互，Holm 校正）

记 A0B0 = S6 的 B0 轨迹，A0B1 = S6 的 B3 轨迹，A1B0 / A1B1 = S7 新跑的两组：

- A 主效应（B0 内）：A1B0 − A0B0；
- A 主效应（B1 内）：A1B1 − A0B1；
- 交互：(A1B1 − A0B1) − (A1B0 − A0B0)。
- 三成员 Holm 族，端点同 §3.2。S7 的结论只作为「初始化×采集」是否可加的机制证据，不改变 S4/S6 的验收结论。

### 4.4 结论判定规则（有序级联，必须在代码里实现并被 A5 复核）

按顺序检查，命中即停：

1. **IMPLEMENTATION_INCOMPLETE**：任一必过检查失败、账本哈希链断裂、阶段计费不等于冻结 cap、封存 query 泄漏、非有限 CL、或 evaluator 状态不在 VALID_STATUSES 的比例超过 1%。
2. **NEGATIVE_TRANSFER**：任一主对比（CMTE 对某个单专家）的 anytime 面积均值 ≤ −2.0e−3 且 Holm 校正后 p < 0.05。
3. **POSITIVE**：两个主对比的 anytime 面积均值都 ≥ +2.0e−3、Holm p < 0.05；且两个主对比在 B=64（A）/B=96（B）最好 CL 上的 bootstrap 下界都 ≥ −5.0e−4（非劣）。
4. **PARTIAL**：任一主对比满足第 3 条的 anytime 条件（均值 ≥ 2.0e−3 且 Holm p < 0.05），但另一主对比不满足；或两个 anytime 条件都满足但某个非劣下界低于 −5.0e−4。
5. **NO_EVIDENCE**：以上都不成立。

补充规则（必须写进回执）：

- 阈值 2.0e−3 与 5.0e−4 是 contract 中已冻结的 MEANINGFUL_ANYTIME_AREA 与 NONINFERIORITY_MARGIN_BEST_CL，本文件不重新设定，也不因读数调整。
- 「全部退回 JT」只能称为稳健回退，不得称为 CMTE 的独立优势。
- 若 anytime 面积显著为正但最终 best CL 不优，只能称「早期收益」，不得称全面胜出。
- 逐任务平局（差值恰为 0）必须单独计数并披露；CMTE 与 COND_JT 若逐位相同，必须报告「机制退化为单专家」，而不是报告「CMTE 与 JT 等效」这类可能被误读的措辞。

---

## 5. 停止规则与自动暂停条件

### 5.1 自动暂停（立即停跑、保留现场、写回执）

1. 账本哈希链校验失败，或某阶段累计计费超过冻结 cap；
2. 出现任何 tst2_ 任务的设计进入**未获准的**产物。获准清单只有三项（且均已在本文件 §0.1 或阶段定义中声明）：
   - S0 新条件冒烟（96 行，载体验证，不得用于选参）；
   - S2 封存 query（3,072 行，评测集本身）；
   - S4–S8 的 test 阶段轨迹。
   任何其它产物（尤其 S1 的模型训练语料、S3A/S3B 的轨迹与 label bank、S5 的全部产物、S6/S7 的 source 训练 bank）中出现 tst2_ 设计的任务标识或设计指纹，即视为泄漏并立即暂停；
3. 出现 status 不在 VALID_STATUSES 的评价行，且该批次失败率超过 1%；
4. 出现非有限 CL / NaN 目标 / 参考面积偏离 358.25 m² 超过 1e−6；
5. 同一轨迹内重复购买同一 design_key；
6. 阶段实际计费 ≠ 冻结 cap，或轨迹条数 ≠ 冻结格子数。

### 5.2 不暂停（继续按计划推进）

1. 负结果、不显著、CMTE 退化到单专家；
2. 某臂在某任务上明显更差；
3. 区间宽、功效不足。

### 5.3 禁止的可选停止

- 禁止中途偷看主端点后提前结束或延长某阶段；
- 禁止在某阶段跑完后因「差一点显著」而加跑同一格子的额外重复；
- 所有阶段必须一次性跑满冻结 cap（余量实报，不为凑数重复跑；若实现上确实需要少跑，必须在启动前改文档并在回执里说明，不允许跑完后改）。

---

## 6. S8 与 R 阶段的冻结解释

### 6.1 S8（2,048 次，八个分量，逐项冻结）

| 分量 | 因子 | 计费 | 冻结解释 |
|---|---|---:|---|
| ARM_BEST_MULTI_LATTICE | 24×4×2 | 192 | 每个 test 任务 × 4 臂的 S4 最优设计（五重复取最好），分别在格架 (20,10) 与 (28,14) 上重评；(20,10) 那半为一致性/复用证据 |
| BASELINE_MULTI_LATTICE | 24×3 | 72 | 每任务的 3 个参考设计（冻结基准设计；该任务 S4 的 SOBOL 最优；S2 封存 query 的 oracle 最优）在 (28,14) 上重评 |
| FINAL_CANDIDATE_GEOMETRY | 24×2 | 48 | 每任务导出 2 个 .vsp3（CMTE 最终候选 + 基准），每次导出计 1 次尝试 |
| RANDOM_BOUNDARY | 24×16×2 | 768 | 每任务 8 个均匀随机 + 8 个边界偏置设计，在 (20,10) 与 (28,14) 两格架各评一次 |
| BOUNDARY_CORNERS | 24×16 | 384 | 每任务 16 个角点/棱边设计（各维取上下界的组合），只在 (20,10) 评 |
| DETERMINISM_REPEAT | 24×4×2 | 192 | 每任务 4 臂最优设计在主格架 (20,10) 上以 use_cache=False 重评两次，量测求解器确定性 |
| CROSS_LATTICE_EXTRA | 24×4×4 | 384 | 每任务 4 个设计（CMTE/JT/MAML 最优 + 基准）在 4 个格架 (16,8)/(20,10)/(24,12)/(28,14) 上评 |
| SPOT_CHECK_GEOMETRY | 8 | 8 | 覆盖三层的 8 个几何抽查导出 |

### 6.2 R（10,400 次，六个分量）

| 分量 | 上限 | 冻结解释 |
|---|---:|---|
| FAILED_ATTEMPT_REPLACEMENT | 2,048 | 只用于替换因求解器异常而失败的已计费尝试 |
| MECHANISM_DEVELOPMENT | 3,072 | 机制开发（不计入任何主端点） |
| NUMERIC_REPAIR_REVERIFICATION | 1,536 | 数值修复后的复验 |
| S2_QUERY_GAP_FILL | 1,024 | S2 封存 query 的缺口补采 |
| S4_PAIRING_GAP | 1,536 | S4 配对缺口补采 |
| FINAL_REPLICATION | 1,184 | 最终复现 |

R 的使用规则（issue #18 §5 明令）：

1. 每一笔提款必须**先登记**原因、范围、预算、与哪个失败/异常相关，再执行；登记者必须写清它**不是**为了追求显著性。
2. 不允许用 R 补跑主端点以改变结论；R 的读数单独成表，不与 S4/S6 主族混合校正。
3. R 的六项余额不得跨项挪用；每项用尽即止，余量实报。

---

## 7. A5 独立复核门禁

### 7.1 必须复核的内容

S4 启动前，A5 必须对本文件与已有产物给出 GO/NO-GO，至少包含：

1. 账本：重走哈希链、逐阶段求和、与冻结 cap 比对、problems 必须为空；
2. S0：32 条 CMTE#1 P0 行的逐位复现（容差 1e−9）；
3. S2：24 任务 × 128 封存 query、跨任务零复用、与旧 test 条件零重合；
4. S3A：轨迹随时曲线单调、末点等于报告 best、同一轨迹内不重复购买；
5. S3B：同上，且六组格子数 = 96 条轨迹 × 96 次；
6. 主对比复算：从原始轨迹文件独立重算 CMTE−JT 与 CMTE−MAML 的任务级均值，与 summary 中的数字比对（容差 1e−6）；
7. 预算 JSON：九阶段 + S8 八分量 + R 六分量求和等于 100,000，且每个阶段的因子连乘等于 cap；
8. 泄漏检查：按 §5.1 第 2 条的获准清单逐目录扫描，S1/S3A/S3B/S5/S6 的 source 训练 bank 与轨迹中不得出现 tst2_ 任务 id 或 test 条件的设计指纹；
9. 本文件 §4.4 的级联判定规则必须与实际代码一致（A5 需指出任何不一致）。

### 7.2 独立性声明（必须披露，不得冒充第三方审计）

本战役只有单一执行体：Lead 同时承担 A1–A4 的实现工作，A5 的复核脚本与复核记录也由同一执行体编写并在同一台机器上运行。因此：

- A5 的「独立」仅指**独立于生产路径**：复核脚本只读 results/ 下的原始产物，不 import 生产阶段模块的内部状态，所有数字独立重算；
- 这**不能**替代第三方独立审计；回执中必须原样保留这句话；
- 复核脚本必须放在 research/concorde_metaopt/cmte2/scripts/audit_a5.py，与生产脚本分离；
- 复核结论只能是 GO / NO-GO / 部分缺失，缺失项必须列为 skipped，绝不当通过。

---

## 8. 交付与同步纪律（沿用 issue #18 §7）

1. 每阶段一条中文合并回执；500 次或 30 分钟封片，2,000 次或 60 分钟远端同步回读；
2. 保存全部模型 / 归一化 / 超参 / seed / 训练曲线 / 原始评价与失败 / 轨迹 / 候选与支持来源 / 权重 / 策略概率 / 账本 / SHA；
3. 图表只以 JT、MAML、CMTE 三算法为主，Sobol 作参考线；PNG + SVG + CSV；
4. 所有回执与报告保留 RCAIDE_VLM_INTERNAL_ONLY / physics_validated = false 声明，不承诺物理验证或全局最优；
5. 不删改已发表的历史数据；CMTE#1 的账本与回执只读。

---

## 9. 本文件签署

- 冻结时刻：2026-11-30T00:20+08:00（Asia/Shanghai）
- 冻结依据：issue #18 §5/§6/§7 与 contract.py 的已冻结常量
- 冻结后唯一允许的改动：以新文档 ID（cmte2.preregistration.v2）追加，并在回执中列出改动项与理由；原文件保留，不覆盖。
