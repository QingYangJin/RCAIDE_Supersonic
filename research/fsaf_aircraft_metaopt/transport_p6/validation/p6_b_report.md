# P6 B 线独立审计：S4_09–S4_16 每任务候选池 + S4_14 定向补采（含首个可行点）

生成时间：2026-12-19T16:22:02+08:00 ｜ 模型：`transport-tutorial-v0.3` ｜ 新补采：S4_14 × 32 设计（N001–N032，4 轮）

## 0. 一页结论

- **16 任务独立候选池（不设共同可行门槛）**：既有 428 条 v0.3 记录 + P6 B 新 32 条 S4_14 定向记录 = **460 条有效 v0.3 记录**（P5 428 审计 0 errors；新 32 审计 0 errors；460 条 request_id 唯一、无重复 task/design）。可行 **224**，不可行 **236**。
- **重大结果：S4_14 找到可行设计**。P6 B 线 32 个定向点中 **16 个可行**：N011、N017、N018、N019、N020、N021、N022、N023、N025、N026、N027、N028、N029、N030、N031、N032。最佳 **N025 throttle_max=0.99574、fuel=11829.4 kg**；最低燃油可行 N027 11800.4 kg。**超越"每任务至少 10 个可行"的阶段目标（16 个）**。
- **逐任务 可行/有效**（P6 B 之后）：S4_09 33/33；S4_10 33/33；S4_11 10/83；S4_12 33/33；S4_13 33/33；S4_14 16/179；S4_15 33/33；S4_16 33/33。
- 既有 428 条（未含新补采）：可行 208，S4_14 0/147（最低 M018 1.0542），S4_11 10/83（最低 K027 0.9402）。
- **S4_14 最小归一化违反量（新 32 条）**：可行点 min_margin 0.00167–0.00426（由什么约束决定见下）；16 个新不可行点全部只有 throttle_margin 码，最小 1.00320 (N010)。新 32 个峰值仍 100% 在 climb_3（12894.6 m / M0.640）。
- **C 线 80 设计池并未在 16 任务跑过**：S4_09/10/12/13/15/16 只覆盖 32/80（缺 48 个/任务，共 288）；S4_11、S4_14 因 gap50 补齐为 80/80。全 16 任务 C80 观测 352/640，缺 288。

## 1. 审计方法与结果

- 输入（只读 P5 v0.3）：
  - `transport/runs/p5_16task`：S4_09,S4_10,S4_11,S4_12,S4_13,S4_14,S4_15,S4_16 × p5_designs_common33.csv
  - `transport/runs/p5_16task_gap`：S4_11,S4_14 × p5_designs_gap50.csv
  - `transport/runs/p5_16task_s414`：S4_14 × p5_designs_s414.csv
  - `transport/runs/p5_16task_s414_r2`：S4_14 × p5_designs_s414_r2.csv
  - 另：`p6_b_runs/S4_14_N001..N032`（P6 B 新，本报告第 5 节）。
- 有效 = `record.outcome==SOLVED` 且 `termination==CONVERGED` 且 `vlm_calls==30*n_mission_calls`、`points.json` 可回读；每条还复查：`model_version`、metadata（tables/文件/包版本与 P5 记录逐字相同）、task 四元组、17 维 x（与设计表 1e-12 内）、`feasible == (len(failure_codes)==0) == (objective_fuel_kg is not None)`、`throttle_margin == 1-throttle_max`、逐迭代 peak == points 最大值、7 边距符号 vs feasible。
- 审计结果（既有 428 条）：**errors=0**、重复 request_id=0、重复 (task,design)=0；metadata 全等；账本 `baseline.jsonl.transport.jsonl` 428 条各 1 行、request_id 一致、cache_hit=False、billable=True。
- 审计结果（新 32 条）：**errors=0**；32 条 metadata 与 P5 记录逐字相同；request_id 唯一且与旧 428 条无交集；cache_hit=False、billable=True；x 与设计表 1e-12 内一致。
- **归一化违反量**（同 C 线 `p6_data.py` 的 7 边距方案）：7 边距 = `throttle_margin`、`throttle_min`、`stall_margin/1.3`、`tank_margin_kg/design.fuel_kg`、`mtow_margin_kg/mtow_limit_kg`、`mzfw_margin_kg/mzfw_limit_kg`、`min_thrust_N/design.static_N`；violation=max(0,-min)。可行 violation=0。
- strata 是设计生成来源（focused/global/paired_x15/r2_*/s414*/s414r2*/p6_b_targeted），**不是无偏可行率**。

## 2. 16 任务逐任务候选池（既有 428 条 v0.3；新 32 条单列）

| 任务 | 有效 | 可行 | 不可行 | 最低峰值油门 | 最低油门设计 | 最小归一化违反量 | 违反设计 |
|---|---:|---:|---:|---:|---|---:|---|
| S4_09 | 33 | 33 | 0 | 0.7156 | K013 | 0.0000 | — |
| S4_10 | 33 | 33 | 0 | 0.7025 | K013 | 0.0000 | — |
| S4_11 | 83 | 10 | 73 | 0.9402 | K027 | 0.0004 | D093 |
| S4_12 | 33 | 33 | 0 | 0.7061 | K029 | 0.0000 | — |
| S4_13 | 33 | 33 | 0 | 0.7930 | K017 | 0.0000 | — |
| S4_14 | 147 | 0 | 147 | 1.0542 | M018 | 0.0542 | M018 |
| S4_15 | 33 | 33 | 0 | 0.7405 | K007 | 0.0000 | — |
| S4_16 | 33 | 33 | 0 | 0.8458 | K017 | 0.0000 | — |
| **合计** | **428** | **208** | **220** | — | — | — | — |

**P6 B 新 32 条（全部 S4_14，独立 stratum p6_b_targeted）合并后**：

| 任务 | 有效 | 可行 | 最低峰值油门 | 最低油门设计 | 可行设计 |
|---|---:|---:|---:|---|---|
| S4_09 | 33 | 33 | 0.7156 | K013 | (33 个，见 JSON) |
| S4_10 | 33 | 33 | 0.7025 | K013 | (33 个，见 JSON) |
| S4_11 | 83 | 10 | 0.9402 | K027 | K001, K005, K009, K013, K014, K015, K018, K022, K029, K027 |
| S4_12 | 33 | 33 | 0.7061 | K029 | (33 个，见 JSON) |
| S4_13 | 33 | 33 | 0.7930 | K017 | (33 个，见 JSON) |
| S4_14 | 179 | 16 | 0.9957 | N025 | N025, N026, N019, N028, N029, N018, N031, N027, N011, N017, N021, N032, N020, N022, N030, N023 |
| S4_15 | 33 | 33 | 0.7405 | K007 | (33 个，见 JSON) |
| S4_16 | 33 | 33 | 0.8458 | K017 | (33 个，见 JSON) |
| **合计** | **460** | **224** | — | — | — |

**失败分布（既有 428 条，按 record.failure_codes，可多码）**

| 任务 | throttle_margin | tank_margin_kg | MTOW_EXCEEDED | stall_margin | STALL_MARGIN_INSUFFICIENT | MZFW_EXCEEDED |
|---|---:|---:|---:|---:|---:|---:|
| S4_09 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4_10 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4_11 | 72 | 39 | 8 | 5 | 5 | 0 |
| S4_12 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4_13 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4_14 | 147 | 11 | 7 | 7 | 7 | 3 |
| S4_15 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4_16 | 0 | 0 | 0 | 0 | 0 | 0 |
| 合计 | 219 | 50 | 15 | 12 | 12 | 3 |

- 首码（failure_codes[0]）：S4_11：feasible=10, tank_margin_kg=39, throttle_margin=34；S4_14：tank_margin_kg=11, throttle_margin=136。
- S4_14 的 147 条：136 条只有 throttle_margin，11 条多码（tank+throttle 4；tank+throttle+stall+MTOW+STALL 4；再加 MZFW 3）。S4_11 的 73 条不可行：34 条仅 throttle、30 条 tank+throttle、1 条仅 tank、8 条多码。
- P6 B 新 32 条：16 可行无码；16 不可行全部**仅** throttle_margin（无其他副码。这点比既有 147 条的 11 条多码更干净，因为新点都集中在角点，其它约束都宽裕）。

**每任务 by_round / by_stratum 覆盖（既有 428 条）**

| 任务 | common33 | gap50 | L | M | 已测设计去重后 | 其中来自 C80 池 |
|---|---:|---:|---:|---:|---:|---:|
| S4_09 | 33 | 0 | 0 | 0 | 33 | 32 |
| S4_10 | 33 | 0 | 0 | 0 | 33 | 32 |
| S4_11 | 33 | 50 | 0 | 0 | 83 | 80 |
| S4_12 | 33 | 0 | 0 | 0 | 33 | 32 |
| S4_13 | 33 | 0 | 0 | 0 | 33 | 32 |
| S4_14 | 33 | 50 | 32 | 32 | 147 | 80 |
| S4_15 | 33 | 0 | 0 | 0 | 33 | 32 |
| S4_16 | 33 | 0 | 0 | 0 | 33 | 32 |

- 六个饱和任务 by_stratum：r2_local_perturb 16/16 可行、r2_model_guided 15/15、focused 1/1、paired_x15 1/1；全部来自同一批强筛选的 33 个 common33 设计，**不构成 16 任务空间的无偏估计**。
- S4_11 by_stratum：focused 0/32、global 0/16、paired 0/3、r2_local 3/16、r2_model 7/16 → 可行集中在 r2 模型引导；gap50 仅 K027 可行。
- S4_14 既有 147 by_stratum：全部 9 个 stratum 均 0 可行；s414_local 最低 1.061、s414r2_local 最低 1.0542；模型引导类最低 1.0799/1.0924。新增 p6_b_targeted 16/32 可行（定向 stratum，不是自然分布）。

**逐轮核对（issue #30 B 段）**

| 轮次 | 预期 | 实际 | 可行 | 最低峰值油门 | 说明 |
|---|---:|---:|---:|---|---|
| gap50 × S4_11/S4_14 | 100 | 100 | 1 | 0.9402 (S4_11 K027) | S4_11 +1 → 10/83；S4_14 +0 → 0/83；min 1.1189 K027 |
| L001–L032 × S4_14 | 32 | 32 | 0 | 1.0610 (L016) | 32 条全仅 throttle_margin |
| M001–M032 × S4_14 | 32 | 32 | 0 | 1.0542 (M018) | 32 条全仅 throttle_margin |
| **P6 B N001–N008** | 8 | 8 | 0 | 1.03164 (N003) | 8 全仅 throttle_margin；N002 1.0346 |
| **P6 B N009–N016** | 8 | 8 | 1 | 0.99667 (N011) | N011 首可行；N010 1.0032 差 0.32%；N009 1.0084 |
| **P6 B N017–N024** | 8 | 8 | 7 | 0.99593 (N019) | 仅 N024 1.00366 不可行 |
| **P6 B N025–N032** | 8 | 8 | 8 | 0.99574 (N025) | 全部可行；最低燃油 N027 11800.4 kg |

- 100 项 gap 补测全部归档、无缺项/多余：gap50 100/100；L 32/32；M 32/32
- 顺序：gap50 先 S4_11 50 个、后 S4_14 50 个（request_id 时间戳单调）；L/M 在 4 worker 并发下 request_id 时间序非严格文件序（L 5 个逆序对、M 10 个），属并发正常；L/M 请求时间均晚于对应 plan 冻结时间。P6 B 每轮均在 plan 之后（plan 先写，见第 6 节时间线）。
- 预算（既有 428 条）：wall 合计 60584.5 s；Mission 1410；VLM 42300。逐轮：common33 36420.5 s/846/25380；gap50 14506.7 s/337/10110；L 4756.4 s/111/3330；M 4900.9 s/116/3480。
- 预算（P6 B 新 32 条）：wall 合计 3569.8 s；Mission 123；VLM 3690。4 轮分别为 8/0 可行(N1)、8/1(N2)、8/7(N3)、8/8(N4)。

**S4_11 关键设计**：可行 10 = K001,K005,K009,K013,K014,K015,K018,K022,K029,K027；top5 [['K027', 0.9402], ['K009', 0.9448], ['K013', 0.9616], ['K014', 0.9637], ['K029', 0.9681]]。最接近不可行 D093 1.00045；不可行最低油门 0.99748。

## 3. 80 设计训练池（C 线 H/G/K）在 S4_09–S4_16 的覆盖

C80 = H001–H032 + G001–G016 + K001–K032（8 源任务 S4_01–08 的训练池；C 线 640 请求/438 可行）。**不能假定 16 个新任务已跑过。** 按"同 v0.3 + 同 task + 同 x"核对既有观测：

| 任务 | C80 观测数 | 缺 | C80 中可行 | 观测到的轮次 |
|---|---:|---:|---:|---|
| S4_09 | 32 | 48 | 32 | common33=32 |
| S4_10 | 32 | 48 | 32 | common33=32 |
| S4_11 | 80 | 0 | 10 | common33=32, gap50=48 |
| S4_12 | 32 | 48 | 32 | common33=32 |
| S4_13 | 32 | 48 | 32 | common33=32 |
| S4_14 | 80 | 0 | 0 | common33=32, gap50=48 |
| S4_15 | 32 | 48 | 32 | common33=32 |
| S4_16 | 32 | 48 | 32 | common33=32 |
| **合计** | **352** | **288** | **202** | |

- S4_11、S4_14：80 个 C80 设计全观测（gap50 补齐；S4_11 10 可行、S4_14 0 可行，加 P6 B 定向 16 可行）。
- S4_09/10/12/13/15/16：只观测 32 个 C80 设计（H002 + K001–K032），缺 **48**（H001,H003–H032,G001–G016,K027）。C80 覆盖 32/80。
- 复用判据：同 model_version + 同 task + 同 17 维 x；代理预测/合成数据/其他版本不算真值。除这四个 P5 轮次目录外，未发现其他含 v0.3 S4_09–16 记录的文件（validation 其他 json 大多为 v0.2 或只覆盖 S4_01–08）。

## 4. S4_14 诊断

### 4.1 既有 147 条（0 可行）
- **峰值位置**：147/147 的峰值段都是 **climb_3**、峰值高度 **12894.6 m**、Mach **0.640**（= 任务 cruise_alt_m / cruise_mach，爬升顶点）。P6 B 新 32 条同样 100% climb_3。
- 147 条段级最大峰值油门：climb_1 1.4454、climb_2 1.4075、climb_3 3.5030、cruise 2.8867、descent_1 0.7499、descent_2 0.2248、descent_3 0.3060。**只有 climb_3 是全局瓶颈**；top20 的 cruise 仅 0.59–0.62。
- **角点**：top20 中 9 个 x1=400、7 个 x2≈12、10 个 x15=0.4；前 10 的 x1∈[400,400.8]、x15=0.4、x2∈[11.91,12]；M018 同时贴 5 个边界（x1=400、x2=12、x15=0.4、x9=3、x10=2）。
- **局部仍可下降**：top40 线性拟合 R²=0.9854 / rmse=0.0024；top20 R²=0.9997 / rmse=0.0002；147 条全线性 R²=0.9666 / RMSE 0.093。OLS 指出沿 x6↓、x3↓、x8↓、x16↑ 等方向还有 0.02–0.03 的下降空间（但绝对预测偏乐观约 0.025）。
- **其它约束不是问题**：M018 时 tank margin 16509 kg、MTOW +62365 kg、MZFW +47116 kg、stall ratio 1.964（阈值 1.3）、throttle_min 0.083、reserve_margin 2.0 kg。top10 的 throttle_min 0.07–0.09、stall 1.93–2.06。
- 峰值差距：M018 = 5.42%（1.0542）；不是全域无解的证明。

### 4.2 定向补采结果（详见第 5 节）
- 第一轮（线性外推）：8 点 0 可行，最佳 N003 1.03164，把缺口从 5.42% 缩到 3.16%；预测排序方向对，但幅度偏乐观。
- 第二轮（更强外推）：N011 **首个可行** 0.99667（fuel 11831.2 kg），N010 1.00320（差 0.32%）、N009 1.00838、N016 1.01036 都逼近 1。
- 第三轮（围绕 N011 局部）：7/8 可行，N019 0.99593；N024（x16→11.5 且 x14→1.0）不可行 1.00366 → 可行域有限、不是随便内点。
- 第四轮（围绕可行岛推边界）：8/8 可行，N025 0.99574（最佳），N026 0.99578、N028 x4→0.36 仍可行 0.99626、N029 x14→0.90 仍可行 0.99636、N030 x16→12.4 仍可行 0.99821、N031 x6→17 仍可行 0.99654、N032 x3→0.38 仍可行 0.99685。
- **可行岛位置（16 个可行点的实际坐标范围）**：全部 16 点固定为 x1=400、x2=12、x5=0.25、x8=0.2、x9=3、x10=2、x13=0.85、x15=0.4、x17=0.65（都是边界值）；变化的是 x3 0.35–0.40、x4 0.30–0.36、x6 15–18、x7 10–13.6、x11 5.895–6、x12 8.882–9、x14 0.85–0.90、x16 12.4–13.0。可行 16 点的最小归一化边距 0.00167–0.00426（全部来自 throttle_margin 的正余量；其它约束都宽裕：tank ≥17748 kg、MTOW ≥58696 kg、MZFW ≥43404 kg、stall ≥2.015、reserve≈2.00 kg）。
- **可行点燃油**：16 个可行点 fuel 11800.4–11876.8 kg，最低燃油 **N027 11800.4 kg**；最佳油门 N025 0.99574 / 11829.4 kg。
- **A 线建议（不变）**：既然 v0.3 内已找到 16 个可行点，S4_14 不再是零可行；但余量仅 0.17–0.43%（throttle margin 0.00167–0.00426）。若 A 线做 climb_3 末端推力校准，应重点看「climb_3 末端可用推力 vs 需求」在 1% 量级是否稳健，以及 x1/x2/x15/x9/x10 贴界带来的可行域脆弱性。不要再做无方向广搜。

## 5. P6 B 线定向补采（S4_14 × 32，4 轮）

### 5.1 资源门与执行（实测）
- 启动前（16:02）训练进程 0（C 线 1000 步已于 16:00 结束）；`GlobalMemoryStatusEx` total 31.05 GiB、avail 18.43 GiB；预留 max(4, 20%×31.05)=6.21 GiB；4 worker need=6.21+4×1.2=11.01 ≤ 18.43 → 放行。每轮启动时都重查（avail 18.19–18.39 GiB）。
- 每进程 `OMP/OPENBLAS/MKL/NUMEXPR_NUM_THREADS=1`；workers=4（≤4 上限）；每轮 8 个 job、2 批×4；运行后内存 avail 17.4–18.3 GiB（4 worker 只占用 ~1 GB）。
- 4 轮 run wall：N1 165 s（外含中断重启）、N2 239.3 s、N3 241.2 s、N4 241.4 s；单轮内 job wall 合计见第 5.2 节表。
- 所有输出在 `transport_p6/validation/p6_b_runs/S4_14_N00x/{summary.json,points.json,baseline.jsonl.transport.jsonl,airfoils}` 与 `p6_b_runs_logs/`；`transport/` 未写。
- 中断记录：N001/N002 首跑时执行会话 120 s 超时，N003–N006 的首次目录无 summary（只有 airfoils）→ 移到 `p6_b_runs_incomplete_timeout/` 隔离（不删除），重跑后补齐。N001/N002 首次已完整落盘并复用（未重跑）。每轮结果均审计有效。

### 5.2 32 个新点明细（含规则与预测）

| id | 轮 | 规则 | 预测 | throttle_max | 可行 | fuel kg |
|---|---|---|---:|---:|---|---:|
| N001 | P6B1 | centroid_top20 | 1.0606 | 1.06029 | 否 | — |
| N002 | P6B1 | lin20_box | 1.0320 | 1.03460 | 否 | — |
| N003 | P6B1 | lin40_box_restricted | 1.0071 | 1.03164 | 否 | — |
| N004 | P6B1 | m018_slack_push | 1.0464 | 1.04803 | 否 | — |
| N005 | P6B1 | m018_rest_push | 1.0506 | 1.05261 | 否 | — |
| N006 | P6B1 | m018_x6_median | 1.0576 | 1.05740 | 否 | — |
| N007 | P6B1 | quad_diag_opt | 0.7344 | 1.05379 | 否 | — |
| N008 | P6B1 | m018_x3_x8_low | 1.0468 | 1.04597 | 否 | — |
| N009 | P6B2 | lin20_box_v2 | 0.9827 | 1.00838 | 否 | — |
| N010 | P6B2 | lin40_box_v2 | 0.9744 | 1.00320 | 否 | — |
| N011 | P6B2 | n003_strong_coef_push | 0.9846 | 0.99667 | **是** | 11831.2 |
| N012 | P6B2 | n003_small_push | 1.0277 | 1.03023 | 否 | — |
| N013 | P6B2 | n003_x7_x11_x12_push | 1.0321 | 1.03312 | 否 | — |
| N014 | P6B2 | centroid_top20_v2 | 1.0540 | 1.05274 | 否 | — |
| N015 | P6B2 | quad_diag_opt_v2 | 1.0471 | 1.03755 | 否 | — |
| N016 | P6B2 | half_n003_n011 | 1.0081 | 1.01036 | 否 | — |
| N017 | P6B3 | n011_x4_min | 0.9953 | 0.99672 | **是** | 11834.3 |
| N018 | P6B3 | n011_x14_min | 0.9948 | 0.99648 | **是** | 11838.8 |
| N019 | P6B3 | n011_x16_max | 0.9959 | 0.99593 | **是** | 11821.9 |
| N020 | P6B3 | n011_x7_x11_x12_bounds | 0.9955 | 0.99758 | **是** | 11802.7 |
| N021 | P6B3 | n011_all_free_to_bounds | 0.9945 | 0.99678 | **是** | 11804.2 |
| N022 | P6B3 | n011_x6_18 | 0.9998 | 0.99762 | **是** | 11849.6 |
| N023 | P6B3 | n011_x3_040 | 1.0010 | 0.99833 | **是** | 11876.8 |
| N024 | P6B3 | n011_x16_115_x14_10 | 1.0019 | 1.00366 | 否 | — |
| N025 | P6B4 | n019_x14_085 | — | 0.99574 | **是** | 11829.4 |
| N026 | P6B4 | n025_x4_030 | — | 0.99578 | **是** | 11832.4 |
| N027 | P6B4 | n025_x7_x11_x12_bounds | — | 0.99664 | **是** | 11800.4 |
| N028 | P6B4 | n019_x4_036 | — | 0.99626 | **是** | 11816.3 |
| N029 | P6B4 | n019_x14_090 | — | 0.99636 | **是** | 11805.7 |
| N030 | P6B4 | n019_x16_124 | — | 0.99821 | **是** | 11851.6 |
| N031 | P6B4 | n019_x6_17 | — | 0.99654 | **是** | 11833.7 |
| N032 | P6B4 | n019_x3_038 | — | 0.99685 | **是** | 11842.4 |

**32 条新点逐轮汇总**：

| 轮 | n | 可行 | 最低 throttle_max | Mission | VLM | job wall s |
|---|---:|---:|---:|---:|---:|---:|
| P6B1 | 8 | 0 | 1.03164 | 28 | 840 | 785.1 |
| P6B2 | 8 | 1 | 0.99667 | 31 | 930 | 908.2 |
| P6B3 | 8 | 7 | 0.99593 | 32 | 960 | 939.6 |
| P6B4 | 8 | 8 | 0.99574 | 32 | 960 | 936.9 |
| **合计** | **32** | **16** | **0.99574** | **123** | **3690** | **3569.8** |

- 32 条全部 SOLVED/CONVERGED、0 errors；16 条可行无码；16 条不可行仅 throttle_margin。
- 16 个可行设计的 min_margin 0.00167–0.00426；16 个不可行中最近 N010 1.00320（差 0.32%）、N024 1.00366。
- 32 条 metadata 与 P5 逐字相同、tables 哈希与 tables/sha256.json 一致；新 32 条与旧 428 条 request_id 无交集；x 与相应设计表 1e-12 内；points/peaks 一致。

## 6. 时间线与事前计划

- P6 B plan 文件均在对应轮 job 之前写：p6_b_targeted_plan.md（16:01）→ N001 16:02；p6_b_targeted_r2_plan.md（16:08）→ N009 16:08:40；r3 plan（16:13）→ N017 16:13:23；r4 plan（16:17）→ N025 16:17:54。
- design 生成脚本（r3、r4）均在跑前根据前轮结果重拟合并冻结（r3.json 16:13:05，r4.json 16:17:40）。
- 运行摘要现每轮独立：`p6_b_targeted_runs_summary.json`（r1，N001–N008）、`p6_b_targeted_r2_runs_summary.json`、`p6_b_targeted_r3_runs_summary.json`、`p6_b_targeted_r4_runs_summary.json`（r4 原样）。r2/r3 曾以 r1 名覆写，已按各 run summary 重建 r1/r2/r3（`source` 字段注明重建、wall_s 由 per-run summary 重加，r3 保持原 runner 摘要）；r2/r3 资源快照被覆盖缺失，已标 unavailable（启动 avail 18.19/18.39 GiB 见 agent log）；r1/r4 快照在 `p6_b_resource_snapshot.json`/`_r4.json`。**完整逐点记录以 p6_b_new_runs_audit.json / p6_b_new_runs.csv（32 条）为准。**

## 7. 按任务独立的候选池清单与补齐方案

- 现状（460 条）：S4_09/10/12/13/15/16 各 33 有效、33 可行；S4_11 83 有效、10 可行；S4_14 179 有效、16 可行。
- 距"每任务 80 设计有效候选"：六任务各缺 48 个 C80 → **288 job**；S4_11、S4_14 的 C80 已 80/80（另有 L/M/N 定向）。
- 预算（按实测 428 条均值）：C80 补齐 288 job ≈ 909 Mission / 27,269 VLM / **2.72 h@4w**（~5.4 h@2w）；+ 6 任务各 32 个新广域/边界设计 192 job ≈ 1.9 h@4w；合计 ≈ 4.6 h@4w、约 60k VLM 量级。
  - **P6-B-1**：fill the 48 missing C80 designs for S4_09,S4_10,S4_12,S4_13,S4_15,S4_16 (288 jobs) — gives all 16 tasks the complete C80 80-design pool; reuse judged same model/task/design only（jobs=288，约 2.8 h@4w）
  - **P6-B-2**：new task-specific wide LHS + boundary samples for S4_09,S4_10,S4_12,S4_13,S4_15,S4_16 (~16 global + 16 focused each = 32×6=192 jobs); then consider S4_11 (only 10/83 feasible) and S4_14 (0/155) for targeted boundary design（jobs=192，约 1.9 h@4w）
  - **P6-B-3**：only if feasible floor needed: S4_14 boundary search already done N=8+8; stop unless A-line model/calibration changes or a new mechanism is found. S4_11 needs local boundary fill toward >=10 + coverage (10/83 feasible now).（jobs=0 (S4_14) / 32-48 (S4_11 boundary)，约 ~0.3-0.5 h@4w）
- 优先级：P0 S4_11（10/83 刚好达标，先补局部边界至 ≥20 与广域覆盖）；P1 六个饱和任务补 48 C80（288 job，成本最低、信息最大，检验设计在 16 任务的可迁移性；仍是偏置池）；P2 新任务特定 LHS/边界。S4_14 已 16 可行，暂不需要再追可行性，可择机用部分点做边界确认。
- 执行前必须先跑资源门；每进程 BLAS=1；不并发 >4；不占 C 线训练资源（本次新补采在 C 线 1000 步结束后做，训练进程 0）。

## 8. 未完成项与限制

- 未做 16×80 全量采集（288 个缺的 C80 job 没跑）；未做 16 任务新的广域 LHS/边界分层设计（仅给方案）。
- 未做 v0.4 候选下重测（v0.4 只改结构限值，S4_14 的瓶颈是 throttle；v0.4 不改 throttle）；未做 A 线完整 climb_3 推力缺口归因（只从 points/边距做了边界诊断）。
- S4_11 未做新补采（既有 10/83 达标边界证据足够）。
- 新 32 条全部是 S4_14 定向 stratum（p6_b_targeted）：不是 16 任务 80 设计池的一部分，也不能当无偏可行率；不得用它们改变 C 线 8 任务训练/评估。
- runner 摘要曾串名（r2/r3 覆写 r1）：已重建 r1/r2/r3 摘要（p6_b_targeted_runs_summary.json 为 r1：N001–N008，8 项、wall 785.1 s 由 run summary 重加）并保留 r4 原件；r2/r3 resource snapshot 缺失已标 unavailable。**以 p6_b_new_runs_audit.json 的 32 条及 runs 目录 summary.json 为准。**
- 所有结论只适用 v0.3、17 维边界、x15≤0.40、2 发、任务域不变；不适用 v0.4/v0.2 其他模型；**不可断言全域无解**（S4_14 现已找到 16 个可行点）。
- 数据时间：既有 428 条到 2026-12-19 14:46；P6 B 32 条约 16:02–16:22。

## 9. 文件清单

- `transport_p6/validation/p6_b_audit.json`
- `transport_p6/validation/p6_b_records.csv`
- `transport_p6/validation/p6_b_pool80_coverage.json`
- `transport_p6/validation/p6_b_s414_boundary.json`
- `transport_p6/validation/p6_b_targeted.json`
- `transport_p6/validation/p6_b_targeted.csv`
- `transport_p6/validation/p6_b_targeted_r2.json`
- `transport_p6/validation/p6_b_targeted_r2.csv`
- `transport_p6/validation/p6_b_targeted_r3.json`
- `transport_p6/validation/p6_b_targeted_r3.csv`
- `transport_p6/validation/p6_b_targeted_r4.json`
- `transport_p6/validation/p6_b_targeted_r4.csv`
- `transport_p6/validation/p6_b_new_runs_audit.json`
- `transport_p6/validation/p6_b_new_runs.csv`
- `transport_p6/validation/p6_b_pool_summary.json`
- `transport_p6/validation/p6_b_budget_plan.json`
- `transport_p6/validation/p6_b_resource_snapshot.json`
- `transport_p6/validation/p6_b_resource_snapshot_r2.json`
- `transport_p6/validation/p6_b_resource_snapshot_r3.json`
- `transport_p6/validation/p6_b_resource_snapshot_r4.json`
- `transport_p6/validation/p6_b_rounds_timeline.json`
- `transport_p6/validation/p6_b_targeted_runs_summary.json`
- `transport_p6/validation/p6_b_targeted_r2_runs_summary.json`
- `transport_p6/validation/p6_b_targeted_r3_runs_summary.json`
- `transport_p6/validation/p6_b_targeted_r4_runs_summary.json`
- `transport_p6/validation/p6_b_targeted_plan.md`
- `transport_p6/validation/p6_b_targeted_r2_plan.md`
- `transport_p6/validation/p6_b_targeted_r3_plan.md`
- `transport_p6/validation/p6_b_targeted_r4_plan.md`
- `transport_p6/validation/p6_b_report.md`
- runs：`transport_p6/validation/p6_b_runs/S4_14_N001..N032/`；logs：`p6_b_runs_logs/`；中断隔离：`p6_b_runs_incomplete_timeout/`
- 脚本：`transport_p6/p6_b_audit.py`、`p6_b_s414_boundary.py`、`p6_b_sensitivity.py`、`p6_b_targeted_design.py`、`p6_b_targeted_r2_design.py`、`p6_b_targeted_r3_design.py`、`p6_b_targeted_r4_design.py`、`p6_b_s414_probe.py`、`p6_b_s414_runner.py`、`p6_b_s414_r2_probe.py`、`p6_b_s414_r2_runner.py`、`p6_b_s414_r3_probe.py`、`p6_b_s414_r3_runner.py`、`p6_b_s414_r4_probe.py`、`p6_b_s414_r4_runner.py`、`p6_b_new_runs_audit.py`、`p6_b_combine.py`、`p6_b_plan.py`、`p6_b_report.py`、`p6_b_envcheck.py`
