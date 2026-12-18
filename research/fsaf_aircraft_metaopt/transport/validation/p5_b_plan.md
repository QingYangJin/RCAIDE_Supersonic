# P5 B 线补充设计覆盖诊断 — 事前冻结计划

> 本文件与 `validation/p5_b_joblist.json`、`validation/p5_b_plan.json` 在第一个诊断 job 之前写入并冻结（`frozen_at` 见 plan.json）。
> 运行开始后不修改批次顺序；结果与偏差另写 `validation/p5_b_*.json`。

## 1. 边界与不变量
- 工作目录 `D:\RCAIDE\research\fsaf_aircraft_metaopt\transport`；解释器 `D:\Anaconda\envs\RCAIDE\python.exe`。
- 原 LHS 表只读不改：`tables/tasks.csv`、`variables.csv`、`wings.csv`、`sha256.json` 的运行前 manifest 必须等于 `sha256.json`（每次 `p5_probe.py` 内 `verify()` 也会校验），运行后再核。
- 设计池固定为 `validation/p5_designs.csv` 的 51 个：H001–H032（focused；x1∈[400,520]、x15∈[0.375,0.40]）、G001–G016（global，17 维原边界）、D093/D022/M093（paired_x15，x15=0.40/0.40/0.39）。设计仅来自该表。
- 不使用 `wings.csv` 中 `use=='holdout'` 的任何行；不运行 X 设计；不运行非 source 任务（dev/test/probe/edge）。
- 只写 `runs/p5_b/`、`validation/p5_b_*`、`D:\RCAIDE\_p5b_*`；不覆盖旧 runs、不覆盖 `validation/p5_engine.json`。
- 不执行封存测试或正式排名。

## 2. 同指纹复用规则
- 环境指纹 = `collect.metadata()` 规范 JSON 的 SHA256（version、model、tables、files、packages）；`p5_probe` 每个 `summary.json` 自带 `metadata`，审计必须逐条等于该指纹。
- 只复用同指纹+同任务+同设计记录。上游 `validation/p5_engine.json` 的 10 条 attempts 里有 2 条是 `reference_area` AttributeError 的首轮错误尝试（已作废），有效诊断 8 条（outcome==SOLVED，model=`transport-tutorial-v0.3`，表哈希相同）。
- 池内 7 条直接引用、**不重跑**：S4_06 D022、D093；S4_07 D022、D093、H001、H002、M093。
- 池外 1 条仅作参考：S4_07 X093（X093 不在 p5_designs.csv，单独列出，不进入 51 池统计）。
- 上游只记录 x15（无完整 17 维 x、无 points/summary 原始文件）：已逐条核对 x15 与 p5_designs 相同；复用记录标 `upstream_v03_cited`，不冒充新跑审计记录，只在汇总中单列来源。新跑 401 条走逐项审计。

## 3. 事前固定批次顺序（不按结果重排）
- **B0（引用，不耗 job）**：上述 7 条池内上游记录 → 加入后 B1 覆盖 51×2=102。
- **B1（难任务边界诊断）**：设计按 `p5_designs.csv` 行序（D093, D022, M093, H001–H032, G001–G016），每个设计内任务序 `S4_06, S4_07`；跳过 B0 的 7 条 → **95 个新 job**。pilot 为 B1 的第 1 个待跑 job = `S4_06_M093`（与上游 `S4_07_M093` 同设计对照）。
- **B2**：同一设计行序，每个设计内任务序 `S4_01, S4_02, S4_03, S4_04` → **204 个新 job**。
- **B3**：同一设计行序，每个设计内任务序 `S4_05, S4_08` → **102 个新 job**。
- 合计 **401 新 job**；8 任务完整覆盖 51×8=408 条（401 new + 7 cited）。不追加其他设计/任务；不做无效全量扩张。
- job 键 `<task>_<design>`；输出目录 `runs/p5_b/<task>_<design>/`，目录已存在视为已完成（绝不覆盖）。
- 每个 job 记录 started_at/finished_at/rc/耗时；每批记录开始时间、worker 数、内存、完成数（`runs/p5_b/_logs/<B>/`）。

## 4. 执行与内存门
- 先 1 worker 跑 pilot；确认 summary/points 结构与审计通过、耗时/内存后，再 8 workers（ThreadPoolExecutor + subprocess；子进程 `OMP_NUM_THREADS=OPENBLAS_NUM_THREADS=MKL_NUM_THREADS=1`、`MPLBACKEND=Agg`、`PYTHONIOENCODING=utf-8`）。
- 内存：初始 `Get-Counter '\Memory\Available MBytes'` 读数 18178 MB（12:18）。运行中约每 15 s 采样可用物理内存；**<7000 MB 把有效 worker 降半；<4000 MB 暂停新 job 派发直到恢复；持续不足则停并报告**。
- 超时 900 s/job；超时或 summary.json 缺失记为基础设施失败，可在批内重试 1 次并记录。`outcome=='ERROR'` 是有效诊断结果（失败码）不重试；`SOLVED`+不可行亦为完成。
- `p5_probe.py` 对非 SOLVED 返回 rc=1，不算运行失败；完成以 summary.json 存在且 record 完整为准。

## 5. 统计定义（每批 + 累计，写 `validation/p5_b_batch*.json`）
- 完成/缺失/失败数、outcome 分布、**新增可行数**（只算新 job）、cited 上游单列。
- 失败码分布：原样计数每条记录 `failure_codes`（如 `throttle_margin`、异常等）；ERROR 与 SOLVED-infeasible 分列。
- 每任务可行数（新跑/含引用分别报）；按 stratum 分列可行率：focused H、global G、paired P——**定向诊断可行率单独报告，不与原均匀 LHS 混合**。
- 原均匀 LHS 参照：引用 `validation/p4_coverage_v03.json`（8 个 cover 设计 × 8 任务，64 请求、39 可行；按任务 7,7,6,4,8,1,0,6）。仅作对照，不混池。
- **共同可行设计数**：`common_feasible(S)=|{d: ∀t∈S feasible(t,d)}|`。B1 报 S4_06∩S4_07；累计报当前已覆盖任务集、以及 8 任务全覆盖后的 S4_01–S4_08 共同可行。同时报按任务可行数≥k 的分布。
- **目标**：每任务 LHS 补充池（H+G 共 48）内 ≥10 个可行（另报含 paired 的 51 池口径）；`gap=max(0,10−feasible_count)`。
- **覆盖偏差（事前定义）**：① 分层构成总变差距离 `TVD=0.5·Σ_s|share_feasible(s)−share_pool(s)|`（池构成 H=32/51，G=16/51，P=3/51）；② `rate_H−rate_G`（百分点）；③ x1、x15 的标准化均值差 `SMD=(mean_feas−mean_pool)/sd_pool`；④ 可行设计 x1/x15 范围；⑤ 原均匀 LHS 参照的每任务可行率单列对照。
- Mission/VLM：Σ n_mission_calls、Σ vlm_calls（SOLVED 每条轨迹 30 次 VLM）；`wall_s` 的 n/mean/median/p90/max；批次墙钟、内存 min/median/max。
- 审计（`_p5b_audit.py`，沿用 p5_audit.py 逻辑）：task/x 与 `tasks`/`p5_designs` 一致；request_id 唯一；SOLVED 时 termination=CONVERGED、vlm=30×轨迹数、n_mission_calls=轨迹数、每条轨迹 112 点、peak=max(最后轨迹 throttle)、peak 油门≈history[-1].throttle_max、feasible⇔fuel≠null⇔codes=[]；points.json sha256 记录；全部 summary 的 metadata 等于当前指纹；tables manifest 等于 sha256.json；设计均来自 p5_designs.csv、无 holdout；任务均 source。审计失败如实报告，不静默通过。

## 6. 批次闸门与停止条件
- B1 完成即结算：若 S4_06 与 S4_07 都 0 可行 → 停止扩张，保留证据并报告 Lead/A。
- 若内存/时间允许 → B2 → B3；每批结束同样结算。达到 8 任务×共同设计池达标即止；达不到如实报缺口，不扩无效全量。
- 粗估：B1 95 job ≈ 15–25 min（8 worker）；B2 ≈ 35–45 min；B3 ≈ 18–25 min。若时间只够 B1，就交付 B1 的 51 设计边界诊断。
- 计划后的任何偏离（如降 worker、停止、部分完成）在结果报告中注明原因，不回改本计划。

## 7. 交付物
- `validation/p5_b_plan.md`、`validation/p5_b_plan.json`、`validation/p5_b_joblist.json`（本计划）。
- `validation/p5_b_batch1.json`、`p5_b_batch2.json`、`p5_b_batch3.json`（逐批审计/汇总）、`validation/p5_b_audit.json`（总审计+最终口径）、`validation/p5_b_resources.json`（时钟/内存/耗时）。
- `runs/p5_b/<task>_<design>/{summary.json,points.json}`、`runs/p5_b/_logs/`。
- 脚本：`D:\RCAIDE\_p5b_plan.py`、`_p5b_runner.py`、`_p5b_audit.py`。
