# B2 全量重跑最终状态

生成 2026/12/10 19:09:43 ｜ 起跑 2026-12-08 21:04 +08:00

## 总账

| 项 | 数 |
|---|---|
| 计划作业 | 195 |
| 成功 ok=True | 112 |
| 失败 ok=False | 13 |
| 未运行 | 70 |
| 其中物理不可行（内存） | 15 |

## 交付物

| 产物 | 状态 |
|---|---|
| 原协议图 B01–B13 | 13/13 PNG+PDF |
| 扩展 horizon 图 B01–B13 | 13/13 PNG+PDF |
| 等总预算图 B01–B13 | 13/13 PNG+PDF |
| 逐格 summary CSV/MD | 26/26 |
| 配对检验 JSON | 26/26 |
| 逐 episode 轨迹 tar.gz | 26/26 |
| 最终报告 report_h2_B3_full.md | 已生成 |
| 交付索引 B_delivery_index.md | 已生成 |
| 回执草稿 _issue21_b2_final.md | 已生成 |

## 臂覆盖真实状态（重要）

| 模式 | 有图格数 | 臂齐格数 | 说明 |
|---|---|---|---|
| 原协议 | 13/13 | 13/13 | GP 七臂 / 黑盒八臂，B1 交付 |
| 扩展 horizon | 13/13 | 3/13 | B01–B03 齐备；B04–B13 缺黑盒 TAF-ME（T=160，内存不可行） |
| 等总预算 | 13/13 | 0/13 | 每格仅 FSAF 一臂；其余六臂未完成或不可行 |

**等总预算图仅含 FSAF 单臂，不可用于跨臂比较。**

## 物理不可行的判定

原论文超参 N_MS=10000（MES）/2000（TAF-ME）固定不可改。黑盒 T≥160、n_episodes=200、n_workers=200 时，
单 worker 局部 AF 优化需 (T, N_MS) 级 float64 数组，200 worker 常驻 → 单作业峰值 >7 GB；
本机 commit 上限 45–66 GB，并发≥1 即 OOM。已实测各失败 2–4 次，耗时 4–7 h/次。

不可行清单（15 项）：

- b2x_bb_0_TAF-ME
- b2x_bb_1_TAF-ME
- b2x_bb_2_TAF-ME
- b2x_bb_3_TAF-ME
- b2x_bb_4_TAF-ME
- b2e_bb_0_MES
- b2e_bb_0_TAF-ME
- b2e_bb_1_MES
- b2e_bb_1_TAF-ME
- b2e_bb_2_MES
- b2e_bb_2_TAF-ME
- b2e_bb_3_MES
- b2e_bb_3_TAF-ME
- b2e_bb_4_MES
- b2e_bb_4_TAF-ME

## 失败（可重跑）清单

- b2e_bb_0_iclr2020_MetaBO
- b2e_bb_2_iclr2020_MetaBO
- b2e_bb_3_iclr2020_MetaBO
- b2e_bb_4_iclr2020_MetaBO

## 未运行清单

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
