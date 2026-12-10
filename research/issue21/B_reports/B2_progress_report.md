# B2 当前进度快报（供上游审阅）

生成时间 **2026-12-10 15:18:57**（由 b2_status_report.py 从结果文件与队列实时汇总，不手工抄录）。

## 1 总账

| 项 | 数 | 说明 |
|---|---|---|
| 计划总数 | 195 | 4 份 _b2r_*.json 并集 |
| **成功 ok=True** | **112** | 可直接用于出图与统计 |
| 失败 ok=False | 13 | 全部为 MemoryError，见第 4 节 |
| 未运行 | 70 | 其中 5 项已判定物理不可行，剩余 65 项待跑 |
| 已耗算力 | 146.9 CPU-hours | 成功作业 wall_s 之和（串行当量） |

完成度 **57.4%**（112 / 195）。

## 2 图表覆盖

| 模式 | 图 (png) | 单格合法臂数 | 说明 |
|---|---|---|---|
| original（B1 原协议） | 13/13 | 7（GP）/ 8（BB） | 七件套完整 |
| extended（B2 扩展 horizon） | 13/13 | 7（GP）/ 8（BB） | B09–B13 缺 TAF-ME 臂 |
| equal_cost（B2 等总预算） | 13/13 | 7 | 每格仅 FSAF 1 臂，其余 6 臂未回 |

注：GP 格的合法臂集是 table 2 七臂（不含 TAF-ME）；黑盒格是 Figure 2 八臂（含 TAF-ME）。

汇总热力图：B_summary_heatmap（B1 口径）、B2_summary_heatmap_extended（B2 扩展口径，本次新增）。

### 2.1 extended 各格臂覆盖（已出图臂 / 合法臂）

| 格 | 覆盖 | 格 | 覆盖 |
|---|---|---|---|
| B01 | 7/7 | B02 | 7/7 |
| B03 | 7/7 | B04 | 7/7 |
| B05 | 7/7 | B06 | 7/7 |
| B07 | 7/7 | B08 | 7/7 |
| B09 | 7/8 | B10 | 7/8 |
| B11 | 7/8 | B12 | 7/8 |
| B13 | 7/8 |  |  |

### 2.2 equal_cost 各格臂覆盖（已出图臂 / 合法臂）

| 格 | 覆盖 | 格 | 覆盖 |
|---|---|---|---|
| B01 | 1/7 | B02 | 1/7 |
| B03 | 1/7 | B04 | 1/7 |
| B05 | 1/7 | B06 | 1/7 |
| B07 | 1/7 | B08 | 1/7 |
| B09 | 1/7 | B10 | 1/7 |
| B11 | 1/7 | B12 | 1/7 |
| B13 | 1/7 |  |  |

## 3 剩余队列

| 队列 | 总项 | 待跑 |
|---|---|---|
| _b2q_prio.json | 78 | 73 |
| _b2q_rest_feasible.json | 80 | 73 |
| _b2q_all_done_set.json | 185 | 73 |

## 4 失败与不可行

### 4.1 物理不可行（10 项）

MES / MetaBO 的 N_MS=10000、TAF-ME 的 N_MS=2000 是原论文超参，**不可下调**。
等成本黑盒 T 约 490–500 x 200 workers 时，单 worker 局部 AF 优化需 (445,10000) float64，
200 worker 常驻导致单作业峰值 >7 GB，本机 commit 上限约 55.8 GB，并发>=2 必然 OOM。

清单：b2e_bb_0_MES、b2e_bb_0_TAF-ME、b2e_bb_1_MES、b2e_bb_1_TAF-ME、b2e_bb_2_MES、b2e_bb_2_TAF-ME、b2e_bb_3_MES、b2e_bb_3_TAF-ME、b2e_bb_4_MES、b2e_bb_4_TAF-ME

### 4.2 失败明细（共 13 项：物理不可行 5 项 / 可重跑 8 项）

| 作业 | 归类 |
|---|---|
| b2e_bb_0_MES | 物理不可行，不再重跑 |
| b2e_bb_0_TAF-ME | 物理不可行，不再重跑 |
| b2e_bb_0_iclr2020_MetaBO | 可重跑（需降并发） |
| b2e_bb_1_TAF-ME | 物理不可行，不再重跑 |
| b2e_bb_2_MES | 物理不可行，不再重跑 |
| b2e_bb_2_iclr2020_MetaBO | 可重跑（需降并发） |
| b2e_bb_3_MES | 物理不可行，不再重跑 |
| b2e_bb_3_iclr2020_MetaBO | 可重跑（需降并发） |
| b2e_bb_4_iclr2020_MetaBO | 可重跑（需降并发） |
| b2x_bb_0_TAF-ME | 可重跑（需降并发） |
| b2x_bb_1_TAF-ME | 可重跑（需降并发） |
| b2x_bb_2_TAF-ME | 可重跑（需降并发） |
| b2x_bb_3_TAF-ME | 可重跑（需降并发） |

### 4.3 已知问题：黑盒 TAF-ME 5 项陷入重启循环

b2x_bb_0_TAF-ME、b2x_bb_1_TAF-ME、b2x_bb_2_TAF-ME、b2x_bb_3_TAF-ME、b2x_bb_4_TAF-ME 这 5 项，调度器 done_ok() 只判 ok 字段，故每次都被判“未完成”而重新排队。
已观察到 12-10 11:27 与 14:39 两批重复启动，均在数小时后 OOM。**建议列入不可行清单。**

## 5 口径说明（重要）

- **author 口径** = 作者 R_best 逐 episode 平移，用于与论文 Table 2 / Figure 2 对账。
- **raw 口径** = 上游原指标，可为负。图内脚注写明用的是哪一套。
- **reference optimum 为 grid-approximated**，不是严格全局最优，所有图表统一写 reference optimum。
- 等成本模式各臂 T 不同（FSAF 扣 250 次适配），故不套 author 口径，主图用 raw。

