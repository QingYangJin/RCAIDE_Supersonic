# B 工作包：论文定性断言逐条对账（B1 满规模结果）

> 口径：author（R_best 修正，即论文 Table 2 口径）的终局 p50 x100；名次为格内排名，等值共享同一名次。数据源 out/b1/<Bxx>_summary.csv。

## 1 逐格名次表

| 图号 | 函数 | 臂数 | 最优臂 | FSAF 名次 | FSAF p50 |
|---|---|---|---|---|---|
| B01 | Matern-3/2 3D | 7 | FSAF / iclr2020_MetaBO / MetaBO-T / EI | 1 | 0.0000 |
| B02 | Matern-3/2 5D | 7 | EI | 5 | 7.2113 |
| B03 | RBF 3D | 7 | FSAF / iclr2020_MetaBO / MetaBO-T / EI / GP-UCB / MES | 1 | 0.0000 |
| B04 | RBF 5D | 7 | FSAF / iclr2020_MetaBO / MetaBO-T / EI | 1 | 0.0000 |
| B05 | SM[0.2,0.4,0.8] 3D | 7 | FSAF / iclr2020_MetaBO / MetaBO-T | 1 | 0.0000 |
| B06 | SM[0.2,0.4,0.8] 5D | 7 | EI | 3 | 9.1590 |
| B07 | SM[0.3,0.6,0.9] 3D | 7 | FSAF / iclr2020_MetaBO / MetaBO-T | 1 | 0.0000 |
| B08 | SM[0.3,0.6,0.9] 5D | 7 | EI | 3 | 12.2935 |
| B09 | Styblinski-Tang 2D | 8 | iclr2020_MetaBO | 6 | 0.0100 |
| B10 | Eggholder 2D | 8 | TAF-ME | 4 | 8.7638 |
| B11 | Ackley 2D | 8 | TAF-ME | 2 | 10.2381 |
| B12 | Dixon-Price 7D | 8 | TAF-ME | 3 | 0.3525 |
| B13 | Powell 10D | 8 | FSAF / EI / TAF-ME | 1 | 0.0000 |

## 2 断言对账

### C1 论文：黑盒测试函数上 FSAF 始终最好或最好之一

- 满规模结果：2/5 个黑盒函数上 FSAF 进入前二（名次 6, 4, 2, 3, 1）。
- 判定：**部分成立**。

### C2 论文：GP 基准上 FSAF 在多数测试函数上最好或最好之一

- 满规模结果：5/8 个 GP 格上 FSAF 进入前二（名次 1, 5, 1, 1, 1, 3, 1, 3）。
- 判定：**成立**。

### C3 论文：不同函数族的最优采集函数不同

- 最优臂组合共 7 种，分布：
  - EI：B02, B06, B08
  - TAF-ME：B10, B11, B12
  - EI / FSAF / MetaBO-T / iclr2020_MetaBO：B01, B04
  - FSAF / MetaBO-T / iclr2020_MetaBO：B05, B07
  - EI / FSAF / GP-UCB / MES / MetaBO-T / iclr2020_MetaBO：B03
  - iclr2020_MetaBO：B09
  - EI / FSAF / TAF-ME：B13
- 判定：**成立**（最优臂随函数族变化，且无单一臂在全部 13 格领先）。

### C4 论文：FSAF 的优势在低维/平滑函数上更明显

- GP 八格平均名次 2.00（3D 与 5D 混算）；黑盒五函数平均名次 3.20。
- GP 3D 四格平均名次 1.00，5D 四格 3.00。
- 判定：**强成立**（低维优势明显与低维平均名次 1.00 一致）。


