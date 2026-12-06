# A3 论文断言核对

口径：author（R_best 同 episode 全臂共享偏移，论文 Table 2 / Figure 2 口径），p50，x100。
排名只统计轨迹数 >=20 的臂；FSAF 优先取 5-shot 适配结果（论文口径）。

## C1/C2/C3 黑盒五函数（T=80，step 80 的 p50）

| 函数 | 类型 | 排名（好→差，p50@80 x100） | 最优 AF | FSAF 名次/臂数 |
|---|---|---|---|---|
| STYBLINSKI_TANG_2D | smooth | MetaBO(0.00) > MetaBO-T(0.00) > GP-UCB(0.00) > FSAF(0.00) > EI(0.00) > TAF-ME(0.01) > MES(0.03) > PI(2.59) | MetaBO | 4/8 |
| egg_2D | many_local | EI(2.85) > TAF-ME(3.89) > GP-UCB(7.61) > MetaBO(10.14) > PI(10.29) > MES(10.57) > MetaBO-T(11.82) > FSAF(12.93) | EI | 8/8 |
| ackley_2D | many_local | TAF-ME(4.64) > FSAF(8.09) > PI(11.35) > EI(12.63) > MetaBO(14.04) > MetaBO-T(14.52) > MES(18.80) > GP-UCB(19.42) | TAF-ME | 2/8 |
| DIXON_PRICE_7D | valley | TAF-ME(0.19) > FSAF(0.27) > EI(0.28) > MetaBO-T(0.46) > MetaBO(0.46) > PI(0.57) > MES(1.42) > GP-UCB(3.51) | TAF-ME | 2/8 |
| POWELL_10D | smooth | TAF-ME(-1.86) > FSAF(0.00) > MetaBO-T(0.00) > EI(0.02) > MetaBO(0.45) > GP-UCB(0.87) > MES(2.94) > PI(3.24) | TAF-ME | 2/8 |

## C4/C5 GP 八格（T=100，3D step 50 / 5D step 100 的 p50）

| 格 | 排名（好→差，p50 x100） | 最优 AF | FSAF 名次/臂数 |
|---|---|---|---|
| Matern32_3D | EI(0.00) > FSAF(0.46) > MetaBO(0.61) > MetaBO-T(0.71) > MES(0.93) > GP-UCB(6.56) > PI(7.08) > TAF-ME(17.05) | EI | 2/8 |
| Matern32_5D | EI(0.00) > TAF-ME(2.98) > MetaBO-T(4.64) > PI(11.98) > MetaBO(14.90) > FSAF(17.19) > MES(24.95) > GP-UCB(43.77) | EI | 6/8 |
| RBF_3D | FSAF(0.00) > MetaBO(0.00) > MetaBO-T(0.00) > EI(0.00) > GP-UCB(0.00) > MES(0.41) > TAF-ME(1.74) > PI(4.26) | FSAF | 1/8 |
| RBF_5D | MetaBO(0.11) > EI(0.16) > FSAF(0.63) > MetaBO-T(0.97) > MES(3.67) > GP-UCB(5.70) > TAF-ME(10.26) > PI(11.11) | MetaBO | 3/8 |
| SM0306_3D | EI(1.11) > MetaBO(3.76) > FSAF(5.87) > MetaBO-T(7.16) > MES(7.71) > PI(8.08) > GP-UCB(16.46) > TAF-ME(25.92) | EI | 3/8 |
| SM0306_5D | EI(1.63) > PI(9.30) > MES(13.58) > MetaBO(21.17) > GP-UCB(21.47) > FSAF(22.29) > MetaBO-T(25.91) > TAF-ME(36.30) | EI | 6/8 |
| SM0204_3D | EI(1.02) > MetaBO(5.79) > MES(6.19) > MetaBO-T(6.76) > FSAF(7.56) > PI(8.02) > GP-UCB(18.64) > TAF-ME(30.05) | EI | 5/8 |
| SM0204_5D | PI(10.71) > EI(11.00) > MES(21.79) > MetaBO-T(25.12) > FSAF(26.47) > MetaBO(27.17) > GP-UCB(29.58) > TAF-ME(42.36) | PI | 5/8 |

## C5 专项：Matern32_5D 的 FSAF vs EI（p50 逐 step，x100）

| AF | step 40 | step 50 | step 60 | step 80 | step 100 |
|---|---|---|---|---|---|
| FSAF | 24.79 | 21.49 | 18.81 | 17.19 | 17.19 |
| EI | 16.78 | 8.22 | 2.81 | 0.17 | 0.00 |
| 差(FSAF-EI) | +8.01 | +13.27 | +15.99 | +17.02 | +17.19 |

论文断言：FSAF 在 40 样本后追不上 EI ⇒ 差应为正且随 step 增大。

