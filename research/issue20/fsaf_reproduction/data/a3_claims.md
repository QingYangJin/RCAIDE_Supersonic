# A3 论文断言核对

口径：author（R_best 同 episode 全臂共享偏移，论文 Table 2 / Figure 2 口径），p50，x100。
排名只统计轨迹数 >=20 的臂；FSAF 优先取 5-shot 适配结果（论文口径）。

## C1/C2/C3 黑盒五函数（T=80，step 80 的 p50）

| 函数 | 类型 | 排名（好→差，p50@80 x100） | 最优 AF | FSAF 名次/臂数 |
|---|---|---|---|---|
| STYBLINSKI_TANG_2D | smooth | MetaBO(0.00) > FSAF(0.00) > GP-UCB(0.00) > EI(0.00) > TAF-ME(0.01) > MES(0.03) > PI(2.59) | MetaBO | 2/7 |
| egg_2D | many_local | TAF-ME(1.89) > EI(2.99) > GP-UCB(6.64) > MES(8.16) > MetaBO(9.98) > PI(11.20) > FSAF(11.98) | TAF-ME | 7/7 |
| ackley_2D | many_local | TAF-ME(4.64) > PI(11.35) > EI(12.63) > FSAF(13.24) > MetaBO(14.04) > MES(18.80) > GP-UCB(19.42) | TAF-ME | 4/7 |
| DIXON_PRICE_7D | valley | TAF-ME(0.19) > EI(0.28) > MetaBO(0.46) > PI(0.57) > FSAF(0.94) > MES(1.42) > GP-UCB(3.51) | TAF-ME | 5/7 |
| POWELL_10D | smooth | TAF-ME(-1.86) > FSAF(0.00) > EI(0.00) > MetaBO(0.28) > GP-UCB(0.87) > MES(2.44) > PI(2.94) | TAF-ME | 2/7 |

## C4/C5 GP 八格（T=100，3D step 50 / 5D step 100 的 p50）

| 格 | 排名（好→差，p50 x100） | 最优 AF | FSAF 名次/臂数 |
|---|---|---|---|
| Matern32_3D | EI(0.00) > FSAF(0.56) > MetaBO(0.61) > MES(0.93) > GP-UCB(6.56) > PI(7.08) > TAF-ME(17.05) | EI | 2/7 |
| Matern32_5D | FSAF(0.00) > EI(0.00) > TAF-ME(2.98) > PI(12.17) > MetaBO(14.90) > MES(24.95) > GP-UCB(43.77) | FSAF | 1/7 |
| RBF_3D | FSAF(0.00) > MetaBO(0.00) > EI(0.00) > GP-UCB(0.00) > MES(0.41) > TAF-ME(1.74) > PI(4.26) | FSAF | 1/7 |
| RBF_5D | FSAF(0.00) > MetaBO(0.00) > EI(0.16) > MES(3.67) > GP-UCB(5.80) > TAF-ME(10.26) > PI(11.09) | FSAF | 1/7 |
| SM0306_3D | EI(1.08) > MetaBO(3.76) > MES(7.71) > PI(8.08) > GP-UCB(16.46) > FSAF(17.51) > TAF-ME(26.15) | EI | 6/7 |
| SM0306_5D | EI(1.63) > PI(9.47) > MES(14.53) > GP-UCB(21.47) > FSAF(23.49) > MetaBO(25.60) > TAF-ME(36.30) | EI | 5/7 |
| SM0204_3D | EI(1.12) > MetaBO(5.79) > MES(6.40) > PI(8.21) > FSAF(10.54) > GP-UCB(19.27) > TAF-ME(30.05) | EI | 5/7 |
| SM0204_5D | PI(12.08) > EI(14.25) > FSAF(21.37) > MES(21.47) > MetaBO(25.82) > TAF-ME(29.11) > GP-UCB(31.35) | PI | 3/7 |

## C5 专项：Matern32_5D 的 FSAF vs EI（p50 逐 step，x100）

| AF | step 40 | step 50 | step 60 | step 80 | step 100 |
|---|---|---|---|---|---|
| FSAF | 20.00 | 14.80 | 10.47 | 0.52 | 0.00 |
| EI | 16.78 | 8.82 | 4.01 | 0.40 | 0.00 |
| 差(FSAF-EI) | +3.21 | +5.97 | +6.46 | +0.12 | +0.00 |

论文断言：FSAF 在 40 样本后追不上 EI ⇒ 差应为正且随 step 增大。

