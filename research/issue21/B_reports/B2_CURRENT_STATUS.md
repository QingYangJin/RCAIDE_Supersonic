# Issue #21 B 工作包：当前交付状态说明

更新 2026/12/11 11:33:44

## 1 作业账本（B2）

| 项 | 数 |
|---|---|
| 计划作业 | 195 |
| 成功 ok=True | 127 |
| 失败 ok=False | 13 |
| 未运行 | 55 |
| 其中物理不可行 | 15 |

## 2 图与表

原协议 13/13、扩展 horizon 13/13、等总预算 13/13，均含 PNG+PDF；逐格 summary CSV/MD、配对 JSON、逐 episode 轨迹 tar.gz 齐全。

## 3 臂覆盖（关键，勿误读）

扩展 horizon 臂集齐备 **8/13** 格；等总预算七臂齐备 **1/13** 格（单格最多 7 臂）。

### 3.1 扩展 horizon 逐格

| 图号 | 臂数 | 缺臂 |
|---|---|---|
| B01 | 7/7 | —（齐备） |
| B02 | 7/7 | —（齐备） |
| B03 | 7/7 | —（齐备） |
| B04 | 7/7 | —（齐备） |
| B05 | 7/7 | —（齐备） |
| B06 | 7/7 | —（齐备） |
| B07 | 7/7 | —（齐备） |
| B08 | 7/7 | —（齐备） |
| B09 | 7/8 | TAF-ME |
| B10 | 7/8 | TAF-ME |
| B11 | 7/8 | TAF-ME |
| B12 | 7/8 | TAF-ME |
| B13 | 7/8 | TAF-ME |

### 3.2 等总预算逐格

| 图号 | 臂数 | 已取得臂 |
|---|---|---|
| B01 | 6/7 | EI / FSAF / GP-UCB / MES / PI / iclr2020_MetaBO |
| B02 | 7/7 | EI / FSAF / GP-UCB / MES / PI / TAF-ME / iclr2020_MetaBO |
| B03 | 5/7 | EI / FSAF / GP-UCB / PI / iclr2020_MetaBO |
| B04 | 1/7 | FSAF |
| B05 | 1/7 | FSAF |
| B06 | 1/7 | FSAF |
| B07 | 1/7 | FSAF |
| B08 | 1/7 | FSAF |
| B09 | 1/7 | FSAF |
| B10 | 1/7 | FSAF |
| B11 | 1/7 | FSAF |
| B12 | 1/7 | FSAF |
| B13 | 1/7 | FSAF |

⚠️ **等总预算仅 B02 七臂齐备，B01 六臂、B03 五臂，B04–B13 仅 FSAF 一臂。除 B02 外不可用于跨臂排名。**

## 4 物理不可行判定

原论文超参 `N_MS=10000`（MES / iclr2020_MetaBO）、`N_MS=2000`（TAF-ME）固定，不可下调。
黑盒 T≥160、`n_episodes=200`、`n_workers=200` 时，单 worker 局部 AF 优化需 (T, N_MS) 级 float64 数组，
200 worker 常驻 → 单作业峰值 > 7 GB；本机物理内存 31 GB、commit 上限 45–66 GB，并发≥1 即 OOM。
每项已实测重试 2–4 次，单次耗时 4–7 小时后失败。**不是协议或算法错误，是内存硬约束。**

不可行清单（15 项）：

```
b2e_bb_0_MES
b2e_bb_0_TAF-ME
b2e_bb_1_MES
b2e_bb_1_TAF-ME
b2e_bb_2_MES
b2e_bb_2_TAF-ME
b2e_bb_3_MES
b2e_bb_3_TAF-ME
b2e_bb_4_MES
b2e_bb_4_TAF-ME
b2x_bb_0_TAF-ME
b2x_bb_1_TAF-ME
b2x_bb_2_TAF-ME
b2x_bb_3_TAF-ME
b2x_bb_4_TAF-ME
```

## 5 未完成（非不可行，可继续跑）

失败 ok=False（可重跑）：

- b2e_bb_0_iclr2020_MetaBO
- b2e_bb_2_iclr2020_MetaBO
- b2e_bb_3_iclr2020_MetaBO
- b2e_bb_4_iclr2020_MetaBO

未运行 49 项，全部为等总预算的非 FSAF 臂。

## 6 生成与复现

- 所有数字由脚本从 `out/b1`、`out/b2` 自动读取生成，不手工抄录。
- 生成脚本见 `research/issue21/scripts/`。
- 上游 FSAF 固定 `pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae`。
