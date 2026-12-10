# Issue #21 条款-产物对照（自动生成）

本表逐条核对 Issue #21 正文（D:/RCAIDE/research/_issue21.md）的 B1/B2/B3/C 条款与本地产物，全部由脚本读盘判定，不手写。

| 条款 | 要求（摘要） | 状态 | 证据 |
|---|---|---|---|
| B1-1 | GP 八格每格每臂 100 个独立配对实例 | **PASS** | out/b1 ok=64/64 |
| B1-2 | 黑盒五函数每函数每臂 200 个独立配对实例 | **PASS** | out/b1 ok=104/104 |
| B1-3 | GP n=100 / 黑盒 n=200 实例数达标 | **PASS** | B01:100 B02:100 B03:100 B04:100 B05:100 B06:100 B07:100 B08:100 B09:200 B10:200 B11:200 B12:200 B13:200 |
| B1-4 | 原协议 horizon（GP T=100 / 黑盒 T=80） | **PASS** | B01:[100] B02:[100] B03:[100] B04:[100] B05:[100] B06:[100] B07:[100] B08:[100] B09:[80] B10:[80] B11:[80] B12:[80] B13:[80] |
| B1-5 | 资源允许时另做 2 套独立完整 1000 轮训练（共 3 套） | **NOT RUN** | out/a1_seed_sweep_1000.json 不存在（B2 抢占算力期间未启动，见 B_remaining.md） |
| B2-1 | 扩展 horizon GP T=200 / 黑盒 T=160，沿用 B1 配对种子 | **PARTIAL** | out/b2 extended ok=67/104 |
| B2-1b | 报告 25/50/80/100/160/200 等适用节点 | **PASS** | summary CSV 含 raw_p50_s80 列 |
| B2-2 | 等总预算 B=500 真实调用/任务/臂 | **PARTIAL** | out/b2 equal_cost ok=0/91 |
| B2-3 | MetaBO-T 官方适配超预算 -> 标不可执行并单列成本 | **PASS** | out/B2_budget_matrix.md:121 + b_report.py 3.2 节；30000 采样 >> 500 |
| B2-4 | 离线预训练成本单独报告 | **PASS** | B2_budget_matrix.md 注3 + report_h2_B3_full.md 5.x（MetaBO 1200 轮 PPO / MetaBO-T 微调层） |
| B2-5 | 并行耗时/缓存/失败重试/账面步 vs 真实调用分别登记 | **PASS** | rows=67 ok=67 retry=0 book=1460000 real=1923000 wall=61.11h |
| B2-6 | 配对置信区间/分位数/失败率/计算耗时 | **PARTIAL** | paired json 21/26 组合（B1 13/13 + B2 8/26） |
| B2-7 | 开跑前给出预算矩阵 | **PASS** | out/B2_budget_matrix.md（8,326,000 episode-step / 串行 227.3h / 冻结并发 41.7h） |
| B3-1 | 13 图号 original png+pdf | **PASS** | 13/13 |
| B3-2 | 13 图号 extended png+pdf（臂齐） | **PARTIAL** | 8/13 |
| B3-3 | 13 图号 equal_cost png+pdf（臂齐） | **PARTIAL** | 0/13 |
| B3-4 | 每图号 summary CSV/Markdown | **PASS** | B1 13/13 |
| B3-5 | 逐 episode 轨迹 | **PASS** | out/b3_traj 25 个 tar.gz |
| B3-6 | 每图号配置 | **PASS** | b1_config 13/13 + b2_config 26/26 |
| B3-7 | 生成脚本可交付 | **PASS** | research/issue21/scripts/b1_plot.py + b2_plot.py + b2_ledger.py 等 |
| B3-8 | 图内标注 IQR/n/checkpoint/适配档/预算/轴单位，负 regret 如实显示 | **PASS** | b1_plot/b2_plot 脚注 + 双 panel (author|raw) |
| B3-9 | 13/13 x 三类图完成索引 + 中文复现报告 | **PARTIAL** | out/b3_index.md + report_h2_B3_full.md |
| C-1 | 每轮注明代码 SHA / 运行命令 / 配置 / 原始数据 / 成功失败未运行数 / 开销 | **PASS** | out/B2_provenance.md + B_runstats.md + B2_ledger.md |

汇总：NOT RUN 1、PARTIAL 6、PASS 16（共 23 条）
