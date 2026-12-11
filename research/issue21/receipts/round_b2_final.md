## B2：扩展 horizon 与等总预算对照（13 格 × 2 类图）

本轮回执对应 Issue #21 B2 条：**扩展评价 horizon**（GP T=200 / 黑盒 T=160，沿用 B1 的独立配对实例与重复数）与**等总预算**（B=500 次真实目标函数调用/任务/臂，含初始点、适配/支持采样，MetaBO-T 的 in-task 微调亦计费）两类曲线，覆盖全部 13 个图号。

全部数字由 `mk_b2_receipt.py` 从 `out/b2/<Bxx>_<mode>_summary.csv` 自动读取生成，不手工抄录。

### 1 扩展 horizon（GP T=200 / 黑盒 T=160）

| 图号 | 函数 | 臂数 | 终局排名（author p50@T ×100，越小越好） | 最优臂 |
|---|---|---|---|---|
| B01 | Matern-3/2 3D | 7 | FSAF 0.0000 = MetaBO 0.0000 = MetaBO-T 0.0000 = EI 0.0000 = GP-UCB 0.0000 < MES 0.3513 < PI 1.8139 | 并列（FSAF/MetaBO/MetaBO-T/EI/GP-UCB） |
| B02 | Matern-3/2 5D | 7 | EI 0.0000 < MetaBO-T 2.6193 < PI 3.1523 < MetaBO 4.3157 < FSAF 5.0799 < MES 12.9609 < GP-UCB 13.3762 | EI |
| B03 | RBF 3D | 7 | FSAF 0.0000 = MetaBO 0.0000 = MetaBO-T 0.0000 = EI 0.0000 = GP-UCB 0.0000 = MES 0.0000 < PI 1.4892 | 并列（FSAF/MetaBO/MetaBO-T/EI/GP-UCB/MES） |
| B04 | RBF 5D | 7 | FSAF 0.0000 = MetaBO 0.0000 = MetaBO-T 0.0000 = EI 0.0000 = GP-UCB 0.0000 < MES 0.9601 < PI 7.2336 | 并列（FSAF/MetaBO/MetaBO-T/EI/GP-UCB） |
| B05 | SM[0.2,0.4,0.8] 3D | 7 | FSAF 0.0000 = MetaBO 0.0000 = MetaBO-T 0.0000 < EI 0.0210 < MES 1.4247 < PI 5.3026 < GP-UCB 8.6977 | 并列（FSAF/MetaBO/MetaBO-T） |
| B06 | SM[0.2,0.4,0.8] 5D | 7 | EI 0.8746 < PI 5.1801 < FSAF 5.9252 < MetaBO-T 8.5287 < MES 8.5933 < MetaBO 16.1136 < GP-UCB 21.6305 | EI |
| B07 | SM[0.3,0.6,0.9] 3D | 7 | FSAF 0.0000 = MetaBO 0.0000 = MetaBO-T 0.0000 < EI 0.0814 < MES 0.9514 < PI 3.8879 < GP-UCB 9.5303 | 并列（FSAF/MetaBO/MetaBO-T） |
| B08 | SM[0.3,0.6,0.9] 5D | 7 | EI 0.3339 < PI 4.6169 < FSAF 8.5517 < MES 14.5036 < MetaBO 18.5891 < GP-UCB 20.4321 < MetaBO-T 24.5570 | EI |
| B09 | Styblinski-Tang 2D | 7 | MetaBO 0.0005 < MetaBO-T 0.0006 < GP-UCB 0.0009 < FSAF 0.0021 < EI 0.0056 < MES 0.0495 < PI 2.5100 | MetaBO |
| B10 | Eggholder 2D | 7 | EI 1.8163 < FSAF 3.2608 < MES 3.6595 < PI 4.6223 < MetaBO 4.9578 < MetaBO-T 5.8166 < GP-UCB 6.5611 | EI |
| B11 | Ackley 2D | 7 | FSAF 10.3110 < MetaBO 11.5052 < PI 12.0155 < EI 12.4525 < MetaBO-T 13.7442 < MES 15.9375 < GP-UCB 19.6286 | FSAF |
| B12 | Dixon-Price 7D | 7 | EI 0.2507 < MetaBO 0.3022 < FSAF 0.3046 < MetaBO-T 0.4006 < PI 0.4746 < MES 1.0829 < GP-UCB 2.3993 | EI |
| B13 | Powell 10D | 7 | FSAF 0.0000 = EI 0.0000 = GP-UCB 0.0000 < MetaBO 0.2668 < MetaBO-T 1.0629 < MES 2.8360 < PI 3.1799 | 并列（FSAF/EI/GP-UCB） |

覆盖：**13/13 格有数据**；其中 **8/13 格臂集齐备**（缺臂格号见上表臂数列）。

### 2 等总预算（B=500 次真实调用）

计费规则（预注册）：`total_calls = n_init + adapt_cost + T`，其中 `adapt_cost(FSAF) = 5-shot × T_shot=50 = 250`，其余臂 0；GP `n_init=10`，黑盒 `n_init` 分别为 5/5/0/0/10（Styblinski/Eggholder/Ackley/Dixon-Price/Powell）。表中 `T` 列为该臂实际执行的优化步数。

| 图号 | 函数 | 臂数 | 终局排名（raw p50@T ×100，越小越好） | 最优臂 |
|---|---|---|---|---|
| B01 | Matern-3/2 3D | 6 | GP-UCB -8.2857 < EI -8.1800 < FSAF -7.4129 < MetaBO -7.3710 < PI -6.6467 < MES -6.4521 | GP-UCB |
| B02 | Matern-3/2 5D | 7 | TAF-ME -49.3608 < EI -47.2507 < GP-UCB -44.7248 < PI -43.3857 < MetaBO -31.9967 < FSAF -30.4130 < MES -28.6462 | TAF-ME |
| B03 | RBF 3D | 5 | FSAF -5.1420 = EI -5.1420 = GP-UCB -5.1420 < MetaBO -5.0794 < PI -2.5831 | 并列（FSAF/EI/GP-UCB） |
| B04 | RBF 5D | 1 | FSAF -23.9540 | FSAF |
| B05 | SM[0.2,0.4,0.8] 3D | 1 | FSAF -5.1232 | FSAF |
| B06 | SM[0.2,0.4,0.8] 5D | 1 | FSAF -31.4155 | FSAF |
| B07 | SM[0.3,0.6,0.9] 3D | 1 | FSAF -5.2518 | FSAF |
| B08 | SM[0.3,0.6,0.9] 5D | 1 | FSAF -31.1507 | FSAF |
| B09 | Styblinski-Tang 2D | 1 | FSAF 0.0021 | FSAF |
| B10 | Eggholder 2D | 1 | FSAF -17.6115 | FSAF |
| B11 | Ackley 2D | 1 | FSAF 9.9202 | FSAF |
| B12 | Dixon-Price 7D | 1 | FSAF 0.2849 | FSAF |
| B13 | Powell 10D | 1 | FSAF -81.3567 | FSAF |

覆盖：**13/13 格有数据**；其中 **1/13 格七臂齐备**（B02 已齐，B01 六臂，B03 五臂，B04–B13 仅 FSAF 一臂）。**臂数不齐的格不得用于跨臂比较**，逐格见 B2_CURRENT_STATUS.md。

注：等总预算口径下 FSAF 的横轴整体右移 250 次调用（适配成本前置），因此只能用 raw 口径比较（author/R_best 要求同臂集同预算同适配档，等成本曲线轨迹不等长，不适用）。这一点在 `b2_plot.py` 的图表说明中已预先登记。

### 3 每题独立交付物

每格每类图均含：`Bxx_<mode>.png` / `.pdf`（单面板 p25–p75 带）、`Bxx_<mode>_summary.csv` / `.md`（逐臂 raw/author/audit p50、sr1/sr10 达标率、bootstrap 95% CI、达标步数、wall）、`Bxx_<mode>_paired.json`（配对检验）。均推送至分支 `research/airborne-mission-fsaf-benchmark` 的 `research/issue21/figures|tables|data/`。

### 4 覆盖边界

1. 扩展 horizon 只是评价 horizon 加长（GP 100→200、黑盒 80→160），协议其余部分（臂集、初始化、适配档、独立配对实例）与 B1 完全相同。
2. 等总预算的 `B=500` 按真实目标函数调用计；离线预训练成本（MetaBO 的 1200 轮 PPO、本项目的 1000 轮 FSAF 训练）不计入，与论文口径一致。
3. MetaBO-T 的 in-task 微调成本按论文口径计入，但其离线元训练数据成本同样不计。
4. 负 simple regret 在 raw 口径如实显示，不做裁剪。
5. 本轮 13/13 格三类图全部产出。

### 6 逐格可打开链接（分支 research/airborne-mission-fsaf-benchmark）

每格每类均含：图 PNG/PDF、逐臂 summary CSV/MD、配对检验 JSON、逐 episode 轨迹 tar.gz。下表 `—` 表示该文件尚未产出。

| 图号 | 扩展 horizon 图 | 扩展 表 | 等总预算 图 | 等总预算 表 |
|---|---|---|---|---|
| B01 | [B01_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B01_extended.png) | [B01_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B01_extended_summary.csv) | [B01_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B01_equal_cost.png) | [B01_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B01_equal_cost_summary.csv) |
| B02 | [B02_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B02_extended.png) | [B02_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B02_extended_summary.csv) | [B02_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B02_equal_cost.png) | [B02_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B02_equal_cost_summary.csv) |
| B03 | [B03_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B03_extended.png) | [B03_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B03_extended_summary.csv) | [B03_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B03_equal_cost.png) | [B03_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B03_equal_cost_summary.csv) |
| B04 | [B04_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B04_extended.png) | [B04_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B04_extended_summary.csv) | [B04_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B04_equal_cost.png) | [B04_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B04_equal_cost_summary.csv) |
| B05 | [B05_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B05_extended.png) | [B05_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B05_extended_summary.csv) | [B05_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B05_equal_cost.png) | [B05_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B05_equal_cost_summary.csv) |
| B06 | [B06_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B06_extended.png) | [B06_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B06_extended_summary.csv) | [B06_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B06_equal_cost.png) | [B06_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B06_equal_cost_summary.csv) |
| B07 | [B07_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B07_extended.png) | [B07_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B07_extended_summary.csv) | [B07_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B07_equal_cost.png) | [B07_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B07_equal_cost_summary.csv) |
| B08 | [B08_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B08_extended.png) | [B08_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B08_extended_summary.csv) | [B08_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B08_equal_cost.png) | [B08_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B08_equal_cost_summary.csv) |
| B09 | [B09_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B09_extended.png) | [B09_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B09_extended_summary.csv) | [B09_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B09_equal_cost.png) | [B09_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B09_equal_cost_summary.csv) |
| B10 | [B10_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B10_extended.png) | [B10_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B10_extended_summary.csv) | [B10_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B10_equal_cost.png) | [B10_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B10_equal_cost_summary.csv) |
| B11 | [B11_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B11_extended.png) | [B11_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B11_extended_summary.csv) | [B11_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B11_equal_cost.png) | [B11_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B11_equal_cost_summary.csv) |
| B12 | [B12_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B12_extended.png) | [B12_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B12_extended_summary.csv) | [B12_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B12_equal_cost.png) | [B12_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B12_equal_cost_summary.csv) |
| B13 | [B13_extended.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B13_extended.png) | [B13_extended_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B13_extended_summary.csv) | [B13_equal_cost.png](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B13_equal_cost.png) | [B13_equal_cost_summary.csv](https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B13_equal_cost_summary.csv) |

轨迹与配对数据在 `research/issue21/data/`，生成脚本在 `research/issue21/scripts/`。
