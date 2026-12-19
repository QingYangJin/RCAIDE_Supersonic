# P6 B 线 · S4_14 小规模定向补采（N001–N008，事前冻结）

冻结时间：2026-12-19 16:00（任何 N job 之前）。输入仅 `validation/p6_b_audit.json` 的 147 条 S4_14 v0.3 记录。

## 1. 动机（审计发现）
- S4_14 147/147 可行=0；最低峰值油门 M018 1.0542（差 5.42%），全部 147 条峰值都在同一段 **climb_3**（12894.6 m / M0.640）。
- top20 都贴在同一角：x1=400（下限）、x2≈12（上限）、x15=0.4（上限），x9≈3、x10≈2 也贴界；其余坐标在局部有连续变化。
- 147 条上 17 维线性 OLS R²=0.967（rmse 0.093）；top20/top40 局部拟合 R²>0.985（top20 rmse 0.0002），局部系数认为还可再降。
- 这是**局部代理外推**，不是证明；新点仅用于定位可行方向/确认边界，负样本保留。

## 2. 8 个冻结设计（见 `p6_b_targeted.csv`，stratum=p6_b_targeted）
| id | 规则 | 线性代理预测 | 距已有147最近(d归一化17D) |
|---|---|---:|---|
| N001 | top20 质心 | 1.0606 | 0.153 (M006 1.0586) |
| N002 | lin20 盒最优 | 1.0320 | 0.380 (L026 1.0700) |
| N003 | lin40 盒最优（11 变量约束 top20 盒） | 1.0071 | 0.923 (L010 1.0780) |
| N004 | M018 + x3/x5/x13/x17 推至 top20 盒最优端 | 1.0464 | 0.258 (M018 1.0542) |
| N005 | M018 + x4/x7/x11/x12 推至 top20 盒最优端 | 1.0506 | 0.229 (M026 1.0571) |
| N006 | M018 + x6 置 top20 中位 29.33 | 1.0576 | 0.055 (M018 1.0542) |
| N007 | 147 条对角二次坐标下降最优点（强外推） | 0.7344 | 0.976 (L003 1.1216) |
| N008 | M018 + x3,x8 推到 top20 盒最小值 | 1.0468 | 0.168 (M018 1.0542) |

- 归一化 u=(x-lo)/span，边界 `tables/variables.csv`（x15≤0.40 保持）。全部点回读边界内；与 147 已有设计无重复（x 精确比较）。
- 设计生成脚本 `p6_b_targeted_design.py`；结果写 `p6_b_targeted.json`。

## 3. 资源门与执行
- 启动前实测：Python 训练进程 0 个（C 线 1000 步已结束 16:00），`GlobalMemoryStatusEx`: total 31.05 GiB, avail 18.40 GiB → 预留 max(4, 20%×31.05)=6.21 GiB；need = 6.21 + 4 workers×1.2 GiB = 11.01 GiB ≤ 18.40 → 放行。
- 每进程 `OMP_NUM_THREADS=OPENBLAS_NUM_THREADS=MKL_NUM_THREADS=NUMEXPR_NUM_THREADS=1`，`workers=4`（≤4 上限）。
- 命令：`D:\Anaconda\envs\RCAIDE\python.exe transport_p6/p6_b_s414_runner.py --workers 4 --execute`
- 输出：`validation/p6_b_runs/S4_14_N00x/{summary.json,points.json}` + `p6_b_runs_logs/`；资源快照 `p6_b_resource_snapshot.json`；运行摘要 `p6_b_targeted_runs_summary.json`。
- 依据：transport_p6 副本代码文件与 transport 哈希一致（design/backend/collect/evaluate/sizing/calibration/profile4/p5_probe），metadata 与 P5 v0.3 记录逐字相同（p6_b_envcheck：metadata equal True）。
- 预计预算：8 job × ~140–170 s；4 并发 wall ≈ 5–6 min；每 job 3–4 Mission、90–120 VLM；约 28 Mission / ~850 VLM / ~1200 s job-wall。
- 判据：先看是否出现 feasible（<=1 throttle 且无其他码）；无论结果如何记录，不推断全域无解。