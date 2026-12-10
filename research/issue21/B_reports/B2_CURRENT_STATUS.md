# Issue #21 B 工作包：当前交付状态说明

本文件随本次推送提交，用于如实说明交付内容与覆盖边界。

## 1 作业账本（B2 全量重跑）

| 项 | 数 |
|---|---|
| 计划作业总数 | 195 |
| 成功 ok=True | 112 |
| 失败 ok=False | 13 |
| 未运行 | 70 |
| 其中物理不可行 | 15 |

## 2 图与表

| 产物 | 数量 |
|---|---|
| 原协议图（B01–B13） | 13/13 PNG+PDF |
| 扩展 horizon 图（B01–B13） | 14/13 PNG+PDF |
| 等总预算图（B01–B13） | 13/13 PNG+PDF |
| 逐格 summary CSV / MD | 26/26 |
| 配对检验 JSON | 26/26 |
| 逐 episode 轨迹 tar.gz | 26/26 |

## 3 臂覆盖（关键，勿误读）

| 模式 | 有图 | 臂集齐备 | 说明 |
|---|---|---|---|
| 原协议 | 13/13 | 13/13 | GP 七臂 / 黑盒八臂 |
| 扩展 horizon | 13/13 | 8/13 | B01–B08（GP，七臂口径）齐备；B09–B13（黑盒）各缺 TAF-ME 臂 |
| 等总预算 | 13/13 | 0/13 | **每格仅 FSAF 一臂**，其余六臂无数据 |

补充：GP 八格的 TAF-ME 数据（8/8）已就绪，但按 B1 的 Table 2 七臂口径未纳入主图；黑盒五格的 TAF-ME 因内存不可行未取得。

**等总预算图只画了 FSAF 一条线，不能用于任何跨臂比较或排名。**

## 4 物理不可行判定

原论文超参 `N_MS=10000`（MES / iclr2020_MetaBO）、`N_MS=2000`（TAF-ME）固定，不可下调。
黑盒 T≥160、n_episodes=200、n_workers=200 时，单 worker 的局部 AF 优化需要 (T, N_MS) 级 float64 数组，
200 worker 常驻 → 单作业峰值 > 7 GB；本机物理内存 31 GB、commit 上限 45–66 GB，并发≥1 即 OOM。
每项已实测重试 2–4 次，单次耗时 4–7 小时后失败。

不可行清单（15 项）：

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
- b2x_bb_0_TAF-ME
- b2x_bb_1_TAF-ME
- b2x_bb_2_TAF-ME
- b2x_bb_3_TAF-ME
- b2x_bb_4_TAF-ME

## 5 未完成（非不可行）

失败 ok=False（可重跑）：

- b2e_bb_0_iclr2020_MetaBO
- b2e_bb_2_iclr2020_MetaBO
- b2e_bb_3_iclr2020_MetaBO
- b2e_bb_4_iclr2020_MetaBO

未运行：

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
- b2e_bb_2_EI
- b2e_bb_2_PI
- b2e_bb_2_GP-UCB
- b2e_bb_3_EI
- b2e_bb_3_PI
- b2e_bb_3_GP-UCB
- b2e_bb_4_EI
- b2e_bb_4_PI
- b2e_bb_4_GP-UCB

## 6 生成与复现

- 所有数字由脚本从 `out/b1`、`out/b2`、`out/b1_paper_cmp.json` 自动读取生成，不手工抄录。
- 图表生成脚本见 `research/issue21/scripts/`。
- 上游 FSAF 固定 `pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae`。
