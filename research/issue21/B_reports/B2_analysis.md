# B2 三档对照分析（自动生成）

口径：原协议与扩展 horizon 用 author（R_best）p50@T；等总预算用 raw p50@T（轨迹不等长，author 不适用）。单位 ×100。

## 1 逐格：原协议 vs 扩展 horizon

| 图号 | 函数 | 原协议最优臂 | 扩展最优臂 | 原协议归零臂 | 扩展归零臂 | 臂数(原/扩) |
| --- | --- | --- | --- | --- | --- | --- |
| B01 | Matern-3/2 3D | 并列（EI/FSAF/MetaBO-T/iclr2020_MetaBO） | 并列（EI/FSAF/GP-UCB/MetaBO-T/iclr2020_MetaBO） | 4 | 5 | 7/7 |
| B02 | Matern-3/2 5D | EI | EI | 1 | 1 | 7/7 |
| B03 | RBF 3D | 并列（EI/FSAF/GP-UCB/MES/MetaBO-T/iclr2020_MetaBO） | 并列（EI/FSAF/GP-UCB/MES/MetaBO-T/iclr2020_MetaBO） | 6 | 6 | 7/7 |
| B04 | RBF 5D | 并列（EI/FSAF/MetaBO-T/iclr2020_MetaBO） | 并列（EI/FSAF/GP-UCB/MetaBO-T/iclr2020_MetaBO） | 4 | 5 | 7/7 |
| B05 | SM[0.2,0.4,0.8] 3D | 并列（FSAF/MetaBO-T/iclr2020_MetaBO） | 并列（FSAF/MetaBO-T/iclr2020_MetaBO） | 3 | 3 | 7/7 |
| B06 | SM[0.2,0.4,0.8] 5D | EI | EI | 0 | 0 | 7/7 |
| B07 | SM[0.3,0.6,0.9] 3D | 并列（FSAF/MetaBO-T/iclr2020_MetaBO） | 并列（FSAF/MetaBO-T/iclr2020_MetaBO） | 3 | 3 | 7/7 |
| B08 | SM[0.3,0.6,0.9] 5D | EI | EI | 0 | 0 | 7/7 |
| B09 | Styblinski-Tang 2D | iclr2020_MetaBO | GP-UCB | 0 | 1 | 8/2 |
| B10 | Eggholder 2D | TAF-ME | PI | 0 | 0 | 8/2 |
| B11 | Ackley 2D | TAF-ME | GP-UCB | 0 | 0 | 8/1 |
| B12 | Dixon-Price 7D | TAF-ME | GP-UCB | 0 | 0 | 8/1 |
| B13 | Powell 10D | 并列（EI/FSAF/TAF-ME） | — | 3 | 0 | 8/0 |

## 2 等总预算（B=500 real calls）vs 扩展 horizon 终局 raw p50

| 图号 | 函数 | 扩展 raw 最优臂 | 等成本 raw 最优臂 | 等成本臂数 |
| --- | --- | --- | --- | --- |
| B01 | Matern-3/2 3D | GP-UCB | — | 0 |
| B02 | Matern-3/2 5D | EI | — | 0 |
| B03 | RBF 3D | 并列（FSAF/GP-UCB） | — | 0 |
| B04 | RBF 5D | GP-UCB | — | 0 |
| B05 | SM[0.2,0.4,0.8] 3D | EI | — | 0 |
| B06 | SM[0.2,0.4,0.8] 5D | PI | — | 0 |
| B07 | SM[0.3,0.6,0.9] 3D | iclr2020_MetaBO | — | 0 |
| B08 | SM[0.3,0.6,0.9] 5D | PI | — | 0 |
| B09 | Styblinski-Tang 2D | GP-UCB | — | 0 |
| B10 | Eggholder 2D | PI | — | 0 |
| B11 | Ackley 2D | GP-UCB | — | 0 |
| B12 | Dixon-Price 7D | GP-UCB | — | 0 |
| B13 | Powell 10D | — | — | 0 |

## 3 覆盖统计

- 扩展 horizon summary 存在：12/13
- 等成本 summary 存在：0/13
