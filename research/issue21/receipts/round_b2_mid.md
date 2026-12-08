# B2 中期回执：extended horizon（GP T=200）8/8 格完成

本轮为 Issue #21 B2 工作包的分批交付之一。B1 原协议（GP T=100 / 黑盒 T=80）13 格已于上一轮全部交付；本轮交付 **extended horizon 的 GP 全部 8 格**（T=200，与 B1 相同的 100 个独立配对实例 seed 100–199）。

## 1 口径与本轮数据规模

| 项 | 值 |
|---|---|
| 训练 checkpoint | 710 轮（1000 轮档的 71%），FSAF 5-shot 适配 |
| GP horizon | T=200（B1 原协议 T=100 的 2 倍） |
| 每格每臂独立配对实例 | n=100（seed 100–199 固定） |
| 臂集 | 7 臂：FSAF / MetaBO(iclr2020 预训练 1200 轮) / MetaBO-T / EI / PI / GP-UCB / MES |
| 参考最优口径 | 离散候选集近似（非全局最优），author = 论文 R_best 修正口径 |

## 2 逐格结果（author 口径 p50 @ T=200，×100）

| 格 | 函数 | 归零臂数 T=200 | 归零臂数 T=100 | 排序（数值小者优） |
|---|---|---|---|---|
| B01 | Matern-3/2 3D | 5 | 4 | FSAF 0.0000 = iclr2020_MetaBO 0.0000 = MetaBO-T 0.0000 < ... |
| B02 | Matern-3/2 5D | 1 | 1 | EI 0.0000 < MetaBO-T 2.6193 < PI 3.1523 < ... |
| B03 | RBF 3D | 6 | 6 | FSAF 0.0000 = iclr2020_MetaBO 0.0000 = MetaBO-T 0.0000 < ... |
| B04 | RBF 5D | 5 | 4 | FSAF 0.0000 = iclr2020_MetaBO 0.0000 = MetaBO-T 0.0000 < ... |
| B05 | SM[0.2,0.4,0.8] 3D | 3 | 3 | FSAF 0.0000 = iclr2020_MetaBO 0.0000 = MetaBO-T 0.0000 < ... |
| B06 | SM[0.2,0.4,0.8] 5D | 0 | 0 | EI 0.8746 < PI 5.1801 < FSAF 5.9252 < ... |
| B07 | SM[0.3,0.6,0.9] 3D | 3 | 3 | FSAF 0.0000 = iclr2020_MetaBO 0.0000 = MetaBO-T 0.0000 < ... |
| B08 | SM[0.3,0.6,0.9] 5D | 0 | 0 | EI 0.3339 < PI 4.6169 < FSAF 8.5517 < ... |

## 3 读数（程序生成）

- 延长 horizon 后有 **2/8** 格的归零臂数增加（T=100 → T=200）。
- 最优臂在两种 horizon 下一致的格数：**8/8**。
- 归零臂数指 author 口径 p50 记为 0.0000 的臂数；并列时按同一名次计。

## 4 图与数据（可直接打开）

| 格 | extended 图 | summary 表 | 逐 episode 轨迹 |
|---|---|---|---|
| B01 | [PNG](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B01_extended.png) / [PDF](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B01_extended.pdf) | [CSV](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B01_extended_summary.csv) / [MD](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B01_extended_summary.md) | [tar.gz](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/data/B01_extended.tar.gz) |
| B02 | [PNG](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B02_extended.png) / [PDF](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B02_extended.pdf) | [CSV](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B02_extended_summary.csv) / [MD](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B02_extended_summary.md) | [tar.gz](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/data/B02_extended.tar.gz) |
| B03 | [PNG](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B03_extended.png) / [PDF](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B03_extended.pdf) | [CSV](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B03_extended_summary.csv) / [MD](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B03_extended_summary.md) | [tar.gz](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/data/B03_extended.tar.gz) |
| B04 | [PNG](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B04_extended.png) / [PDF](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B04_extended.pdf) | [CSV](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B04_extended_summary.csv) / [MD](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B04_extended_summary.md) | [tar.gz](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/data/B04_extended.tar.gz) |
| B05 | [PNG](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B05_extended.png) / [PDF](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B05_extended.pdf) | [CSV](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B05_extended_summary.csv) / [MD](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B05_extended_summary.md) | [tar.gz](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/data/B05_extended.tar.gz) |
| B06 | [PNG](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B06_extended.png) / [PDF](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B06_extended.pdf) | [CSV](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B06_extended_summary.csv) / [MD](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B06_extended_summary.md) | [tar.gz](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/data/B06_extended.tar.gz) |
| B07 | [PNG](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B07_extended.png) / [PDF](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B07_extended.pdf) | [CSV](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B07_extended_summary.csv) / [MD](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B07_extended_summary.md) | [tar.gz](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/data/B07_extended.tar.gz) |
| B08 | [PNG](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B08_extended.png) / [PDF](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/figures/B08_extended.pdf) | [CSV](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B08_extended_summary.csv) / [MD](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B08_extended_summary.md) | [tar.gz](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/data/B08_extended.tar.gz) |

图内标注：n=100 独立配对任务/臂；FSAF checkpoint 710，5-shot 适配；horizon T=200；填色带 = 25–75 IQR；y 轴中位 simple regret ×100。raw 口径的负 regret 在 (b) 面板如实显示。

## 5 当前进度与剩余

| 批次 | 规模 | 状态 |
|---|---|---|
| B1 原协议（GP T=100 / 黑盒 T=80） | 13 格 × 7–8 臂 | **已完成并逐格交付** |
| B2 extended GP（T=200） | 8 格 × 7 臂 = 56 | **8/8 格完成（本轮）** |
| B2 extended 黑盒（T=160） | 5 格 × 8 臂 = 40 | 运行中 |
| B2 equal_cost（B=500 实调用） | 13 格 × 7 臂 = 91 | 运行中 |

## 6 资源与并发说明

评测单进程工作集约 1.1–2.3 GB（实测 ctypes EnumProcesses + GetProcessMemoryInfo），本机 31.1 GB 内存是硬约束；CPU 长期只需 30–50%。因此并发按内存自适应调节（`a3_run_jobs.py` 的 `--min-free-gb/--resume-gb`），当前两分片合计 10 并发、可用内存稳定在 10 GB 上下。

---

全部数字由 `write_b2_mid.py` 从 `out/b2/*_extended_summary.csv` 与 `out/b1/*_summary.csv` 自动读取生成，未手工抄录。
