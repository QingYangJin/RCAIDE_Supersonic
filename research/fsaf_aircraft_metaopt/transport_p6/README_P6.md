# P6 — v0.3 8×80 TC-FSAF / FSAF-4 / FSAF-5 三变体训练与配对回放，及 A/B 线

工作机执行 issue #30（2026-12-19）。独立目录 `research/fsaf_aircraft_metaopt/transport_p6`，基于 P5 `research/p5-workstation` 基线 `3ba7dd07a975` 的副本；P5 `transport/` 保持只读。分支 `research/p6-workstation`。

## C 线（P0）
- **数据**：`p6_data.py` 重建 v0.3 固定池（每任务 H001–032、G001–016、K001–032 共 80 设计；8 源任务共 640 唯一请求，438 可行，202 不可行）。索引 SHA256 `12c3dd27045f1e291710eade77d2e30dd3830203a0c042e37cd3c7582e91f264` 通过；638 条来自 v0.3 原始 summary，另 2 条 S4_07 H001/H002 来自同请求号同一模型的 `p5_engine.json` citation；逐项审计 `validation/p6_data_audit.json`，0 errors。
- **训练**：`p6_train.py --variant {tc,fsaf4,fsaf5} --theta710 <path> --output runs/p6_* --steps N [--snapshot]`，每步 3 任务，每任务 32 初始+16 support+16 query=64 不重复。三组同从已验证 theta_710 `2179ae93…` 启动（seed=20261217，inner=5，lr=1e-3，target 每 5 步同步）；`tc` = 5 特征 + 8 潜变量编码器；`fsaf4` = 原版 4 特征无编码；`fsaf5` = #29 式 5 特征无编码。
- **训练结果**（100/500/1000 步，累计 300/1500/3000 回合）：100 步快照 SHA256 见 `validation/p6_eval_step100.json`；三组 ckpt SHA256 完整列于 `p6_eval_step{100,500,1000}.json`、`runs/p6_*/receipt.json`。训练日志 `validation/p6_*_to*.log`。
- **配对回放**：`p6_report.py --step {100,500,1000}` → `validation/p6_eval_step*.json`（摘要）及 `p6_eval_step*/{tc,fsaf4,fsaf5}.json`（逐回合 details，本地）。8 任务 × 3 种子（113–115），Frozen/Adapted 同顺序同前缀；包含每任务命中率、首次可行、最小违反、采样可行率、最优可行油耗、配对差/胜负、48→64 增益、后 16 动作差异、换任务 argmax/top5/Spearman。
- **100→500→1000 步（Frozen 采样可行率）**：TC 0.7318→0.7409→0.7520；FSAF-4 0.7109→0.7122→0.7546；FSAF-5 0.7350→0.6940→0.7559。1000 步 TC 对 FSAF-4 油耗 1 胜 23 平 0 负（S4_08 低 5.99 kg）；TC 对 FSAF-5 全平。所有 24 回合命中可行，最小违反 0；`first_feasible_after_48_count=0`。换任务 argmax 变化：TC 5/168(Frozen)/4/168(Adapted)，非编码组 0/168。仅源任务回顾，不作迁移或封存结论。

## A 线
`validation/p6_a_report.md`（完整 358 行）；`p6_a_points.json`（8 例×112 点逐点+派生列）、`p6_a_summary.json`、`p6_a_inventory.json`、`p6_a_attribution.json`、`p6_a_calibration.json`、`p6_a_climb_rule.json`、`p6_a_versions.json`。只读既有 v0.3 记录，0 新 Mission/VLM。S4_14/K027 θmax 1.118890，峰值 climb_3 i=15，缺口 6,648.6 N（10.62%）；lapse 0.1782 vs S4_11/K027 0.2121（−16.0%）为同 x 设计跨任务差异主因；不是单双发/质量/数值问题。R-EXCESS-0.98 对 K027 仍 fail（地板 2.4% 不足），不能改标签。高空推力 lapse 无独立公开 deck，未改系数。

## B 线
`validation/p6_b_report.md`（完整）；`p6_b_audit.json`（既有 428 条审计）、`p6_b_new_runs_audit.json`（新 32 条审计）、`p6_b_pool_summary.json`、`p6_b_pool80_coverage.json`、`p6_b_targeted_plan.md`/`r2`/`r3`/`r4` 事前计划、`p6_b_new_runs.csv`、`p6_b_budget_plan.json` 等。P6 B 4 轮 32 新测（S4_14 N001–N032）：**16 可行**（N011 首个；N025 θmax 0.99574；N027 最低油 11800.4 kg）；16 不可行仅 throttle_margin。合并 16 任务 460 条有效/224 可行，S4_14=16/179；新 32 条是定向 stratum，不入 C 线训练池。新 32 条 123 Mission / 3690 VLM，4 worker BLAS=1。C80 池在 16 任务的覆盖 352/640，六任务各缺 48（288）未跑。原始运行 `validation/p6_b_runs/S4_14_N001..N032/`（本地，未提交大目录）。

## 复现命令（工作机）
```
$py='D:\RCAIDE\research\fsaf_reproduction\env2\Scripts\python.exe'  # torch 2.8.0+cu128, numpy 1.23.5
$d='D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6'
$theta='D:\RCAIDE\research\fsaf_reproduction\checkpoints\iter_0710\theta_710'
python p6_data.py                      # 审计 + 生成 p6_v03_pool.npz
& $py -m unittest -v test_p6        # 7 项检查
& $py p6_train.py --variant tc --theta710 $theta --output runs\p6_tc --steps 1000 --snapshot
& $py p6_train.py --variant fsaf4 --theta710 $theta --output runs\p6_fsaf4 --steps 1000 --snapshot
& $py p6_train.py --variant fsaf5 --theta710 $theta --output runs\p6_fsaf5 --steps 1000 --snapshot
& $py p6_report.py --step 100
```
训练检查点/回执保留在 `runs/p6_*`（本地，.gitignore 忽略 runs/ 与 20MB 级 .pt 快照）；验证摘要与可复现代码均提交。