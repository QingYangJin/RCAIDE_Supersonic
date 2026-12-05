# A3 论文断言核对

口径：author（R_best 同 episode 全臂共享偏移，论文 Table 2 / Figure 2 口径），p50，x100。
排名只统计轨迹数 >=20 的臂；FSAF 优先取 5-shot 适配结果（论文口径）。

## C1/C2/C3 黑盒五函数（T=80，step 80 的 p50）

| 函数 | 类型 | 排名（好→差，p50@80 x100） | 最优 AF | FSAF 名次/臂数 |
|---|---|---|---|---|
| STYBLINSKI_TANG_2D | smooth | MetaBO(0.00) > GP-UCB(0.00) > FSAF(0.00) > EI(0.00) > TAF-ME(0.01) > MES(0.03) > PI(2.59) | MetaBO | 3/7 |
| egg_2D | many_local | TAF-ME(1.83) > EI(2.71) > GP-UCB(7.61) > MES(8.69) > PI(8.88) > MetaBO(9.86) > FSAF(12.22) | TAF-ME | 7/7 |
| ackley_2D | many_local | TAF-ME(4.64) > FSAF(8.09) > PI(11.35) > EI(12.63) > MetaBO(14.04) > MES(18.80) > GP-UCB(19.42) | TAF-ME | 2/7 |
| DIXON_PRICE_7D | valley | TAF-ME(0.19) > FSAF(0.27) > EI(0.28) > MetaBO(0.46) > PI(0.57) > MES(1.42) > GP-UCB(3.51) | TAF-ME | 2/7 |
| POWELL_10D | smooth | TAF-ME(-1.86) > FSAF(0.00) > EI(0.00) > MetaBO(0.45) > GP-UCB(0.87) > MES(2.58) > PI(3.24) | TAF-ME | 2/7 |

## C4/C5 GP 八格（T=100，3D step 50 / 5D step 100 的 p50）

| 格 | 排名（好→差，p50 x100） | 最优 AF | FSAF 名次/臂数 |
|---|---|---|---|
| Matern32_3D | EI(0.00) > FSAF(0.46) > MetaBO(0.61) > MES(0.93) > GP-UCB(6.56) > PI(7.08) > TAF-ME(17.05) | EI | 2/7 |
| Matern32_5D | EI(0.00) > TAF-ME(2.98) > PI(10.40) > FSAF(11.96) > MetaBO(13.45) > MES(22.20) > GP-UCB(41.55) | EI | 4/7 |
| RBF_3D | FSAF(0.00) > MetaBO(0.00) > EI(0.00) > GP-UCB(0.00) > MES(0.41) > TAF-ME(1.74) > PI(4.26) | FSAF | 1/7 |
| RBF_5D | MetaBO(0.00) > EI(0.16) > FSAF(0.63) > MES(3.58) > GP-UCB(5.70) > TAF-ME(10.26) > PI(10.88) | MetaBO | 3/7 |
| SM0306_3D | EI(1.11) > MetaBO(2.80) > FSAF(3.45) > MES(7.62) > PI(8.04) > GP-UCB(16.46) > TAF-ME(25.92) | EI | 3/7 |
| SM0306_5D | EI(1.63) > PI(8.97) > MES(13.58) > MetaBO(21.17) > GP-UCB(21.36) > FSAF(22.29) > TAF-ME(36.30) | EI | 6/7 |
| SM0204_3D | EI(0.89) > MetaBO(5.79) > MES(6.19) > FSAF(7.56) > PI(7.95) > GP-UCB(18.64) > TAF-ME(30.05) | EI | 4/7 |
| SM0204_5D | EI(9.08) > PI(10.71) > MES(21.79) > MetaBO(25.82) > FSAF(26.47) > GP-UCB(29.05) > TAF-ME(42.36) | EI | 5/7 |

## C5 专项：Matern32_5D 的 FSAF vs EI（p50 逐 step，x100）

| AF | step 40 | step 50 | step 60 | step 80 | step 100 |
|---|---|---|---|---|---|
| FSAF | 24.17 | 17.19 | 15.38 | 11.96 | 11.96 |
| EI | 15.99 | 7.21 | 1.99 | 0.00 | 0.00 |
| 差(FSAF-EI) | +8.18 | +9.98 | +13.38 | +11.96 | +11.96 |

论文断言：FSAF 在 40 样本后追不上 EI ⇒ 差应为正且随 step 增大。

