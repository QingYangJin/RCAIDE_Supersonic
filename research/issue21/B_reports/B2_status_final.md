# B2 全量重跑状态（截至 2026-12-10 11:07 +08:00）

起跑 2026-12-08 21:04 +08:00，累计运行约 38 小时。

## 总账

| 项 | 数 |
|---|---|
| 计划 | 195 |
| 成功 | 107 |
| 失败 | 13 |
| 未运行 | 75 |

## 成功中的协议覆盖（按模式 × 臂）

| 模式 | 已出图格数 | 说明 |
|---|---|---|
| 扩展 horizon | 13/13 格有数据 | 8 格全 8 臂齐；B04–B13 缺 1 臂（TAF-ME 黑盒 T=160 尚未回来） |
| 等总预算 | 0/13 格完整 | 仅 FSAF 臂 13 个跑完，其余 6 臂全部未回 |

## 物理不可行（10 项，原协议超参限制）

N_MS=10000（MES/MetaBO）、2000（TAF-ME）为原论文超参，不可下调。
等成本黑盒 T=490–500 × 200 workers 时，单 worker 局部 AF 优化需 (445,10000) float64；
200 worker 常驻 → 单作业峰值 >7 GB，本机 commit 上限 45.1 GB，并发≥2 必然 OOM。

## 失败明细（可重跑）

- b2x_bb_0_TAF-ME
- b2x_bb_1_TAF-ME
- b2x_bb_2_TAF-ME
- b2x_bb_3_TAF-ME
- b2e_bb_0_iclr2020_MetaBO
- b2e_bb_2_iclr2020_MetaBO
- b2e_bb_3_iclr2020_MetaBO
- b2e_bb_4_iclr2020_MetaBO

## 未运行

- b2x_gp_3_TAF-ME
- b2x_gp_4_TAF-ME
- b2x_gp_5_TAF-ME
- b2x_gp_6_TAF-ME
- b2x_gp_7_TAF-ME
- b2x_bb_4_TAF-ME
- b2e_gp_0_iclr2020_MetaBO
- b2e_gp_0_EI
- b2e_gp_0_PI
- b2e_gp_0_GP-UCB
- b2e_gp_0_MES
- b2e_gp_0_TAF-ME
- b2e_gp_1_iclr2020_MetaBO
- b2e_gp_1_EI
- b2e_gp_1_PI
- b2e_gp_1_GP-UCB
- b2e_gp_1_MES
- b2e_gp_1_TAF-ME
- b2e_gp_2_iclr2020_MetaBO
- b2e_gp_2_EI
- b2e_gp_2_PI
- b2e_gp_2_GP-UCB
- b2e_gp_2_MES
- b2e_gp_2_TAF-ME
- b2e_gp_3_iclr2020_MetaBO
- b2e_gp_3_EI
- b2e_gp_3_PI
- b2e_gp_3_GP-UCB
- b2e_gp_3_MES
- b2e_gp_3_TAF-ME
- b2e_gp_4_iclr2020_MetaBO
- b2e_gp_4_EI
- b2e_gp_4_PI
- b2e_gp_4_GP-UCB
- b2e_gp_4_MES
- b2e_gp_4_TAF-ME
- b2e_gp_5_iclr2020_MetaBO
- b2e_gp_5_EI
- b2e_gp_5_PI
- b2e_gp_5_GP-UCB
- b2e_gp_5_MES
- b2e_gp_5_TAF-ME
- b2e_gp_6_iclr2020_MetaBO
- b2e_gp_6_EI
- b2e_gp_6_PI
- b2e_gp_6_GP-UCB
- b2e_gp_6_MES
- b2e_gp_6_TAF-ME
- b2e_gp_7_iclr2020_MetaBO
- b2e_gp_7_EI
- b2e_gp_7_PI
- b2e_gp_7_GP-UCB
- b2e_gp_7_MES
- b2e_gp_7_TAF-ME
- b2e_bb_0_EI
- b2e_bb_0_PI
- b2e_bb_0_GP-UCB
- b2e_bb_1_iclr2020_MetaBO
- b2e_bb_1_EI
- b2e_bb_1_PI
- b2e_bb_1_GP-UCB
- b2e_bb_1_MES
- b2e_bb_2_EI
- b2e_bb_2_PI
- b2e_bb_2_GP-UCB
- b2e_bb_2_TAF-ME
- b2e_bb_3_EI
- b2e_bb_3_PI
- b2e_bb_3_GP-UCB
- b2e_bb_3_TAF-ME
- b2e_bb_4_EI
- b2e_bb_4_PI
- b2e_bb_4_GP-UCB
- b2e_bb_4_MES
- b2e_bb_4_TAF-ME
