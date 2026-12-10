# Issue #21 B 工作包剩余事项登记

生成时间 2026-12-10 13:53:24（由 b_remaining.py 从结果 JSON 自动汇总，不手抄）

## 1 完成度

| 工作包 | 计划 | 成功 | 状态 |
| --- | --- | --- | --- |
| B1 原论文预算（13 格 x 8 臂 = 104 作业） | 104 | 104 | 已完成 |
| B2 扩展 horizon（b2x，104 作业） | 104 | 94 | 进行中 |
| B2 等总成本（b2e，91 作业） | 91 | 13 | 进行中 |

B1 交付自检：13/13 格七件套（png/pdf/csv/md/paired/traj/config）全部齐全，见 out/B1_figcheck.md。

## 2 B2 剩余队列（三分片，互不重叠）

| 分片 | 队列 | 总项 | 待跑 | 剩余串行工时 (h) |
| --- | --- | --- | --- | --- |
| TAF-ME 优先片 | _b2q_tafme2.json | 18 | 18 | 102.2 |
| 扩展黑盒余量片 | _b2q_ext_rest.json | 29 | 0 | 0.0 |
| 等成本余量片 | _b2q_eq_rest.json | 78 | 65 | 122.0 |

关键路径按等成本片并发 4 折算，预计完成 **2026-12-11 20:23**。

## 3 B1 附加项：再跑 2 套完整 1000 轮训练

Issue #21 B1 原文：若资源允许，再跑 2 套独立完整 1000 轮训练（共 3 套），但新训练不得阻塞首批图。

当前状态：**未执行**。`out/a1_seed_sweep_1000.json` 不存在。

已就绪的执行链：`b_train_gate.py` 守 `out/.b2v2_done`（B2 全部完成标记）后串行跑 seed 4 与 seed 5，
每套调 `a1_seed_sweep_par.py --iters 1000 --seeds N --concurrency 1`（6 worker、约 10 h/套），两套 rc==0 才写 `out/.train_2extra_done`。

历史尝试记录：2026-12-08 04:55 启动的 seed4 曾跑到 iter 80（weights/theta/params_0..80），随后被重复启动的新实例抢占资源中断；
其余 4 次 `_s4` 启动均只写 iter 0 即停。A0 已核实 checkpoint 不可等价续训（不存 optimizer/replay buffer/RNG），故必须整段重跑。

## 3b B2 失败项与补跑

失败作业逐条登记在 `out/B2_failures.md`；失败均为内存不足（numpy/GPy `_ArrayMemoryError`），不是协议或算法错误。

补跑机制：`b2_rescue.py` 只挑已存在且 ok=False、结果文件静置 >15min 的作业，在 avail≥8.5GB 时 concurrency=1 串行重跑，不改协议参数。

## 4 未完成的交付项汇总

1. B2 扩展 horizon 黑盒 5 格（B09–B13）臂数不齐 / 未跑；等成本 13 格全未出图 —— 由三分片继续跑，完成后 v4 守候器自动补图。
2. 图覆盖：原协议 13/13、扩展 14/13、等成本 13/13（扩展图中 B09–B12 为残缺臂图，跑齐后由 v4 守候器重画）。
3. `report_h2_B3_full.md` 与交付索引需在 B2 完成后由收尾链自动刷新（b_finalize_all.py）。
4. seed4 / seed5 两套完整 1000 轮训练（B1 附加项）——见第 3 节。

