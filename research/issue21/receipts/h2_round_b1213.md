## B3 逐图交付：B12/B13：Dixon-Price 7D 与 Powell 10D（黑盒）原协议复现完成 — B1 满 13/13

本批交付 2 个基准图号：B12, B13。每图独立编号，含 PNG/PDF 图、summary 表（CSV+MD）、paired 数据与生成脚本；三口径（raw / audit / author-R_best）定义见 B0 预注册。

统一配置：上游固定 [pinghsieh/FSAF@7aeae0f](https://github.com/pinghsieh/FSAF/tree/7aeae0fd9797bfb91c50c49ca895e760624b56ae)；FSAF 权重为本项目自训 1000 轮（run `2026-12-05-15-09-43`，weights_710 sha256 `29559a80…1f81572b`），论文冻结口径 5-shot 适配（li=5 → theta_4）；每格每臂的独立配对实例数见 summary 表（GP n=100、黑盒 n=200），GP T=100 / 黑盒 T=80。

### 论文 Table 2 对账（本批已完成的格子）

复现口径 = author/R_best 的 p50；论文口径 = Table 2 的 p50 行；7 臂顺序 FSAF/MetaBO/MetaBO-T/EI/PI/GP-UCB/MES。论文值由 `_paper_all.py` 从 paper/fsaf_text.txt 自动解析（禁止手抄）。

| 图号 | 函数 | 论文节点 | 论文 p50 (7 臂) | 复现 p50 (7 臂) | 论文最优 | 复现最优 | rho@步1 | rho@步2 |
|---|---|---|---|---|---|---|---|---|
| B01 | Matern-3/2 3D | 25/50 | 0.25 / 1.10 / 0.65 / 0.36 / 7.26 / 13.20 / 3.05 | 0.1633 / 0.0136 / 0.0000 / 0.0892 / 9.5808 / 16.2594 / 1.4370 | FSAF | MetaBO-T | 0.679 | 0.867 |
| B02 | Matern-3/2 5D | 50/100 | 15.40 / 31.69 / 19.01 / 8.68 / 17.61 / 64.86 / 21.72 | 14.7341 / 22.4136 / 18.0492 / 3.2028 / 17.7513 / 63.7324 / 18.6846 | EI | EI | 1.000 | 0.500 |
| B03 | RBF 3D | 25/50 | 0.00 / 0.00 / 0.00 / 0.00 / 4.59 / 0.00 / 0.37 | 0.0000 / 0.0000 / 0.0000 / 0.0000 / 2.4069 / 0.0000 / 0.0461 | FSAF | FSAF | 1.000 | 1.000 |
| B04 | RBF 5D | 50/100 | 0.31 / 0.89 / 0.85 / 0.10 / 9.76 / 24.31 / 4.17 | 0.0000 / 0.0000 / 0.0000 / 0.8264 / 12.0953 / 26.7219 / 2.9896 | EI | FSAF | 0.741 | 0.875 |
| B05 | SM[0.2,0.4,0.8] 3D | 25/50 | 7.80 / 10.88 / 6.47 / 4.57 / 10.34 / 23.83 / 14.97 | 3.5368 / 1.7480 / 3.6132 / 4.2623 / 9.0806 / 23.5636 / 9.4704 | EI | MetaBO | 0.500 | 0.927 |
| B06 | SM[0.2,0.4,0.8] 5D | 50/100 | 46.04 / 54.93 / 57.05 / 38.09 / 46.90 / 54.77 / 42.62 | 29.2260 / 35.0458 / 32.0818 / 26.3840 / 15.7048 / 36.5597 / 31.0561 | EI | PI | 0.607 | 0.857 |
| B07 | SM[0.3,0.6,0.9] 3D | 25/50 | 3.28 / 2.19 / 3.97 / 2.60 / 8.76 / 20.46 / 10.69 | 2.7361 / 0.3705 / 0.3101 / 1.7132 / 6.8613 / 18.9462 / 8.9279 | MetaBO | MetaBO-T | 0.786 | 0.927 |
| B08 | SM[0.3,0.6,0.9] 5D | 50/100 | 25.44 / 58.90 / 43.67 / 27.56 / 26.81 / 37.17 / 37.91 | 23.3746 / 30.8397 / 35.3566 / 19.2898 / 17.1978 / 34.8025 / 32.2021 | FSAF | PI | 0.643 | 0.679 |

#### B12 Dixon-Price 7D（黑盒函数）

- 图：[B12_original.png](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B12_original.png) ｜ [PDF](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B12_original.pdf)
- 表：[summary.md](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B12_summary.md) ｜ [summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B12_summary.csv)
- 数据：[paired.json](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/data/B12_paired.json)

![B12](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B12_original.png)

**节点排名（author 口径 p50@s50，越小越好）**：TAF-ME 0.2682 < EI 0.2689 < FSAF 0.3525 < MetaBO-T 0.4501 < PI 0.4746 < MetaBO 0.4806 < MES 1.9761 < GP-UCB 3.7424

**终局排名（author 口径 p50@T）**：TAF-ME 0.2289 < EI 0.2536 < FSAF 0.3525 < MetaBO-T 0.4501 < PI 0.4746 < MetaBO 0.4806 < MES 1.7442 < GP-UCB 3.3901

| 臂 | n | author p50@T (x100) | raw p50@T (x100) | audit p50@T (x100) | author p50@s50 | author p50@s100 | wall (s) |
|---|---|---|---|---|---|---|---|
| FSAF | 200 | 0.3525 | 0.3525 | 0.3529 | 0.3525 | nan | 1491 |
| MetaBO | 200 | 0.4806 | 0.4806 | 0.4806 | 0.4806 | nan | 1056 |
| MetaBO-T | 200 | 0.4501 | 0.4501 | 0.4515 | 0.4501 | nan | 1027 |
| EI | 200 | 0.2536 | 0.2536 | 0.2536 | 0.2689 | nan | 624 |
| PI | 200 | 0.4746 | 0.4746 | 0.4752 | 0.4746 | nan | 503 |
| GP-UCB | 200 | 3.3901 | 3.3901 | 3.3909 | 3.7424 | nan | 492 |
| MES | 200 | 1.7442 | 1.7442 | 1.7450 | 1.9761 | nan | 1229 |
| TAF-ME | 200 | 0.2289 | 0.2289 | 0.2289 | 0.2682 | nan | 4695 |

**配对差（d = FSAF − 对手，×100；正 = FSAF 更差）**

| 对手 | n | mean | median | sd | Wilcoxon p | 方向 |
|---|---|---|---|---|---|---|
| MetaBO | 200 | -0.136 | -0.120 | 0.415 | 1.13e-05 | FSAF 更优（显著） |
| MetaBO-T | 200 | -0.128 | -0.065 | 0.394 | 5.43e-05 | FSAF 更优（显著） |
| EI | 200 | +0.106 | +0.088 | 0.281 | 4.41e-07 | FSAF 更差（显著） |
| PI | 200 | -0.137 | -0.136 | 0.340 | 1.14e-08 | FSAF 更优（显著） |
| GP-UCB | 200 | -3.112 | -2.931 | 1.831 | 1.88e-34 | FSAF 更优（显著） |
| MES | 200 | -1.509 | -1.351 | 1.058 | 7.69e-34 | FSAF 更优（显著） |
| TAF-ME | 200 | +0.110 | +0.104 | 0.333 | 2.77e-07 | FSAF 更差（显著） |

#### B13 Powell 10D（黑盒函数）

- 图：[B13_original.png](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B13_original.png) ｜ [PDF](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B13_original.pdf)
- 表：[summary.md](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B13_summary.md) ｜ [summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B13_summary.csv)
- 数据：[paired.json](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/data/B13_paired.json)

![B13](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B13_original.png)

**节点排名（author 口径 p50@s50，越小越好）**：FSAF 0.0000 < TAF-ME 0.3107 < EI 0.8676 < MES 3.3001 < MetaBO-T 3.5522 < MetaBO 3.7255 < GP-UCB 4.9336 < PI 5.0670

**终局排名（author 口径 p50@T）**：FSAF 0.0000 < EI 0.0000 < TAF-ME 0.0000 < MetaBO 1.1859 < MetaBO-T 1.3591 < GP-UCB 1.4473 < MES 2.9501 < PI 3.9021

| 臂 | n | author p50@T (x100) | raw p50@T (x100) | audit p50@T (x100) | author p50@s50 | author p50@s100 | wall (s) |
|---|---|---|---|---|---|---|---|
| FSAF | 200 | 0.0000 | -81.3567 | 121.4609 | 0.0000 | nan | 1571 |
| MetaBO | 200 | 1.1859 | -80.2853 | 126.6352 | 3.7255 | nan | 1103 |
| MetaBO-T | 200 | 1.3591 | -81.3527 | 122.6580 | 3.5522 | nan | 1154 |
| EI | 200 | 0.0000 | -82.4626 | 121.9241 | 0.8676 | nan | 668 |
| PI | 200 | 3.9021 | -80.8107 | 126.0579 | 5.0670 | nan | 582 |
| GP-UCB | 200 | 1.4473 | -80.3652 | 124.6972 | 4.9336 | nan | 590 |
| MES | 200 | 2.9501 | -80.9722 | 126.1767 | 3.3001 | nan | 1306 |
| TAF-ME | 200 | 0.0000 | -82.7915 | 122.4146 | 0.3107 | nan | 4099 |

**配对差（d = FSAF − 对手，×100；正 = FSAF 更差）**

| 对手 | n | mean | median | sd | Wilcoxon p | 方向 |
|---|---|---|---|---|---|---|
| MetaBO | 200 | -2.229 | +0.000 | 10.271 | 0.00124 | FSAF 更优（显著） |
| MetaBO-T | 200 | -3.939 | +0.000 | 13.089 | 0.000112 | FSAF 更优（显著） |
| EI | 200 | +1.180 | +0.000 | 8.769 | 0.518 | 不显著 |
| PI | 200 | -2.351 | -2.262 | 10.590 | 4.78e-08 | FSAF 更优（显著） |
| GP-UCB | 200 | -0.568 | +0.000 | 10.554 | 0.021 | FSAF 更优（显著） |
| MES | 200 | -4.938 | +0.000 | 14.258 | 8.99e-08 | FSAF 更优（显著） |
| TAF-ME | 200 | +1.357 | +0.000 | 8.660 | 0.169 | 不显著 |
