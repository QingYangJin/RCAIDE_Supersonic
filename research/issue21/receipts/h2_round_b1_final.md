## B1 原论文预算复现：13/13 格全部完成（104/104 作业）

本轮为 **B1 收官轮**：`out/_b1jobs_gp.json`(64) + `out/_b1jobs_bb.json`(40) 共 104 个作业全部 ok=True，无跳过、无失败。GP 每格每臂 100 个独立配对实例（`--n-episodes 100 --n-workers 100`），黑盒每格每臂 200 个（`--n-episodes 200 --n-workers 200`）。

### 1 全 13 格终局排名（author 口径 p50@T ×100，越小越好）

| 图号 | 函数 | 臂数 | 终局排名（arm: 值） | 最优臂 |
|---|---|---|---|---|
| B01 | Matern-3/2 3D | 7 | FSAF 0.0000 = MetaBO 0.0000 = MetaBO-T 0.0000 = EI 0.0000 < MES 0.5942 < GP-UCB 0.6716 < PI 3.8015 | 并列（FSAF/MetaBO/MetaBO-T/EI） |
| B02 | Matern-3/2 5D | 7 | EI 0.0000 < MetaBO 1.4883 < MetaBO-T 1.5690 < PI 7.2050 < FSAF 7.2113 < MES 14.2635 < GP-UCB 31.8135 | EI |
| B03 | RBF 3D | 7 | FSAF 0.0000 = MetaBO 0.0000 = MetaBO-T 0.0000 = EI 0.0000 = GP-UCB 0.0000 = MES 0.0000 < PI 1.8006 | 并列（FSAF/MetaBO/MetaBO-T/EI/GP-UCB/MES） |
| B04 | RBF 5D | 7 | FSAF 0.0000 = MetaBO 0.0000 = MetaBO-T 0.0000 = EI 0.0000 < MES 2.1297 < GP-UCB 2.2461 < PI 9.6144 | 并列（FSAF/MetaBO/MetaBO-T/EI） |
| B05 | SM[0.2,0.4,0.8] 3D | 7 | FSAF 0.0000 = MetaBO 0.0000 = MetaBO-T 0.0000 < EI 0.3863 < MES 2.7129 < PI 5.1742 < GP-UCB 17.9396 | 并列（FSAF/MetaBO/MetaBO-T） |
| B06 | SM[0.2,0.4,0.8] 5D | 7 | EI 3.7822 < PI 7.8957 < FSAF 9.1590 < MES 11.4002 < MetaBO-T 14.2785 < MetaBO 17.0306 < GP-UCB 27.4541 | EI |
| B07 | SM[0.3,0.6,0.9] 3D | 7 | FSAF 0.0000 = MetaBO 0.0000 = MetaBO-T 0.0000 < EI 0.5044 < MES 3.2820 < PI 4.5951 < GP-UCB 15.7288 | 并列（FSAF/MetaBO/MetaBO-T） |
| B08 | SM[0.3,0.6,0.9] 5D | 7 | EI 6.1943 < PI 8.6935 < FSAF 12.2935 < MetaBO-T 17.1332 < MetaBO 18.0459 < GP-UCB 18.9941 < MES 21.5518 | EI |
| B09 | Styblinski-Tang 2D | 8 | MetaBO 0.0005 < MetaBO-T 0.0009 < GP-UCB 0.0016 < EI 0.0093 < TAF-ME 0.0098 < FSAF 0.0100 < MES 0.0856 < PI 2.7692 | MetaBO |
| B10 | Eggholder 2D | 8 | TAF-ME 1.9438 < EI 8.4085 < PI 8.5442 < FSAF 8.7638 < MES 10.4475 < MetaBO 11.1617 < GP-UCB 11.5528 < MetaBO-T 14.1098 | TAF-ME |
| B11 | Ackley 2D | 8 | TAF-ME 3.7749 < FSAF 10.2381 < PI 12.2809 < EI 12.5231 < MetaBO 12.8606 < MetaBO-T 14.1754 < MES 17.8057 < GP-UCB 20.1500 | TAF-ME |
| B12 | Dixon-Price 7D | 8 | TAF-ME 0.2289 < EI 0.2536 < FSAF 0.3525 < MetaBO-T 0.4501 < PI 0.4746 < MetaBO 0.4806 < MES 1.7442 < GP-UCB 3.3901 | TAF-ME |
| B13 | Powell 10D | 8 | FSAF 0.0000 = EI 0.0000 = TAF-ME 0.0000 < MetaBO 1.1859 < MetaBO-T 1.3591 < GP-UCB 1.4473 < MES 2.9501 < PI 3.9021 | 并列（FSAF/EI/TAF-ME） |

### 2 论文 Table 2 对账（B01–B08 八格，论文只覆盖 GP 合成函数）

| 指标 | 值 |
|---|---|
| 覆盖格数 | 8/8 |
| 两节点 Spearman 均值 | 0.7866（n=16） |
| 最优臂一致（首节点） | 2/8 |
| 最优臂一致（第二节点） | 6/8 |

逐格 rho（首/次节点）：B01 0.679/0.867；B02 1.000/0.500；B03 1.000/1.000；B04 0.741/0.875；B05 0.500/0.927；B06 0.607/0.857；B07 0.786/0.927；B08 0.643/0.679

### 3 每图独立交付物

13 格每格均含：`Bxx_original.png`/`.pdf`（(a) author/R_best 口径 + (b) raw 口径双面板，25–75% IQR 带，标题标注 T 与 n）、`Bxx_summary.md`/`.csv`（逐臂 raw/author/audit p50、sr1/sr10、CI、wall）、`Bxx_paired.json`（Wilcoxon 配对检验）、`b3_traj/Bxx.tar.gz`（逐 episode 轨迹）。全部经 `_push_issue21.py` 推送到分支 `research/airborne-mission-fsaf-benchmark` 的 `research/issue21/`。

索引：`research/issue21/tables/B_delivery_index.md`；中文报告：`research/issue21/B_reports/report_h2_B3_full.md`。

### 4 覆盖边界（不隐藏）

1. FSAF 权重为本项目自训 1000 轮（run `2026-12-05-15-09-43`），非作者权重（上游未发布 FSAF 权重）；评测口径为论文冻结的 5-shot 适配（li=5 → theta_4）。
2. MetaBO 用的是仓库自带 `iclr2020_weight/*_1200` 预训练权重，其 1200 轮 PPO 成本未计入；TAF-ME 源模型同为仓库自带 pkl。
3. 负 simple regret 如实显示（raw 口径）：上游 `function_gym.get_reward` 的 y_max 在离散候选集取，连续域可更高。author 口径按作者 `plot_results.py:42-87` 的 R_best 规则在同 episode 全臂内平移，不改相对排名。
4. 论文 Table 2 只覆盖 B01–B08；B09–B13 黑盒在论文中以 Figure 2 定性曲线呈现，不做数值对账。
5. HPO 与 MetaBO-T 的 in-task 微调成本未复现（详见 B0 预注册与本报告第 5 节）。

### 4.1 已发布的逐图回执（同一 issue #21）

- [Round 2（A0–A3 + B01–B04）](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/21#issuecomment-7487053265)
- [Round 3 第一批（B01–B04、B07）](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/21#issuecomment-7488470648)
- [第六批 B08](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/21#issuecomment-7489753550)
- [第七批 B09](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/21#issuecomment-7490212444)
- [B10](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/21#issuecomment-7490918427)
- [B05](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/21#issuecomment-7491641444)
- [B06](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/21#issuecomment-7493200042)
- [B11](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/21#issuecomment-7493821559)
- [B12/B13](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/21#issuecomment-7495966796)

### 5 下一步

B2（扩展 horizon GP T=200 / 黑盒 T=160 + 等总预算 B=500）已由 `b2_pipeline2.py` 单点驱动启动，四批共 195 个作业、约 8,326,000 episode-step，按冻结并发折算 ~41 h 墙钟；完成后出 13 格 × 2 类图并另行回执。