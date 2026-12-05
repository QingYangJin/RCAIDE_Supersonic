# A3 论文断言核对

口径：author（R_best 同 episode 全臂共享偏移，论文 Table 2 / Figure 2 口径），p50，x100。
排名只统计轨迹数 >=20 的臂；FSAF 优先取 5-shot 适配结果（论文口径）。

## C1/C2/C3 黑盒五函数（T=80，step 80 的 p50）

| 函数 | 类型 | 排名（好→差，p50@80 x100） | 最优 AF | FSAF 名次/臂数 |
|---|---|---|---|---|
| STYBLINSKI_TANG_2D | smooth | MetaBO(0.00) > GP-UCB(0.00) > EI(0.00) > TAF-ME(0.01) > MES(0.03) > PI(2.59) | MetaBO | - |
| egg_2D | many_local | TAF-ME(1.83) > EI(2.58) > GP-UCB(6.64) > PI(7.83) > MES(8.16) > MetaBO(9.25) | TAF-ME | - |
| ackley_2D | many_local | TAF-ME(4.64) > PI(11.35) > EI(12.63) > MetaBO(14.04) > MES(18.80) > GP-UCB(19.42) | TAF-ME | - |
| DIXON_PRICE_7D | valley | TAF-ME(0.19) > EI(0.28) > MetaBO(0.46) > PI(0.57) > MES(1.42) > GP-UCB(3.51) | TAF-ME | - |
| POWELL_10D | smooth | TAF-ME(-1.86) > EI(0.00) > MetaBO(0.02) > GP-UCB(0.58) > MES(2.44) > PI(2.90) | TAF-ME | - |

## C4/C5 GP 八格（T=100，3D step 50 / 5D step 100 的 p50）

| 格 | 排名（好→差，p50 x100） | 最优 AF | FSAF 名次/臂数 |
|---|---|---|---|
| Matern32_3D | EI(0.00) > FSAF(0.21) > MetaBO(0.61) > MES(0.93) > GP-UCB(6.56) > PI(7.08) > TAF-ME(17.05) | EI | 2/7 |
| Matern32_5D | FSAF(0.00) > EI(0.00) > TAF-ME(2.98) > PI(11.98) > MetaBO(14.63) > MES(24.95) > GP-UCB(43.77) | FSAF | 1/7 |
| RBF_3D | FSAF(0.00) > MetaBO(0.00) > EI(0.00) > GP-UCB(0.00) > MES(0.41) > TAF-ME(1.74) > PI(4.26) | FSAF | 1/7 |
| RBF_5D | MetaBO(0.00) > EI(0.05) > FSAF(1.12) > MES(3.58) > GP-UCB(5.70) > TAF-ME(10.26) > PI(10.88) | MetaBO | 3/7 |
| SM0306_3D | EI(1.08) > MetaBO(3.76) > MES(7.71) > PI(8.14) > FSAF(14.26) > GP-UCB(16.46) > TAF-ME(28.53) | EI | 5/7 |
| SM0306_5D | EI(1.63) > PI(9.30) > MES(13.58) > FSAF(18.52) > GP-UCB(21.47) > MetaBO(27.10) > TAF-ME(36.30) | EI | 4/7 |
| SM0204_3D | EI(1.12) > MetaBO(6.12) > MES(6.24) > PI(7.96) > FSAF(13.77) > GP-UCB(19.99) > TAF-ME(30.05) | EI | 5/7 |
| SM0204_5D | PI(10.71) > EI(12.47) > MES(21.79) > FSAF(24.43) > MetaBO(25.82) > GP-UCB(29.05) > TAF-ME(30.74) | PI | 4/7 |

## C5 专项：Matern32_5D 的 FSAF vs EI（p50 逐 step，x100）

| AF | step 40 | step 50 | step 60 | step 80 | step 100 |
|---|---|---|---|---|---|
| FSAF | 21.35 | 10.71 | 5.47 | 2.04 | 0.00 |
| EI | 16.78 | 8.22 | 2.81 | 0.17 | 0.00 |
| 差(FSAF-EI) | +4.57 | +2.48 | +2.66 | +1.87 | +0.00 |

论文断言：FSAF 在 40 样本后追不上 EI ⇒ 差应为正且随 step 增大。

