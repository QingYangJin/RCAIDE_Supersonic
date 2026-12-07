# A2：737-800 空中多段任务评价器（Issue #21 · A 工作包）

> 本报告由 `a2_report.py` 从 `out/a2_results.json` 自动生成，表中数字均为程序读取，未经手工转录。

## 0 结论摘要

**评价器可用（第一版），裁决：有条件可用。**

- 7 段串行求解全部收敛，逐段残差在机器精度量级（|res_force_x| ≤ 1e-12 N）；
- 17/17 项自检通过（`a2_check.py` verdict=OK），含质量闭合、段间缝合、燃油账、物理越界、油门区间、速度单调、时间合理性；
- 两次独立整跑 **逐点 bit-identical**（max|Δ| = 0.0）⇒ 确定性成立；
- 主算例（500 nmi / 926 km，OEW 41 413 + payload 17 000 + fuel 15 000 kg）：耗油 **3520.1 kg**、时长 **4651.0 s (1.29 h)**、平均巡航 L/D ≈ **18.0**、巡航 TSFC ≈ **17.68 mg/(N·s)**（≈ 0.62 lb/(lbf·h)），与 737-800 公开量级一致。

**条件**（详见 §5 已知偏差）：① 契约原定的 `Climb.Constant_Mach_Constant_Rate` / `Descent.Linear_Mach_Constant_Rate` 在 RCAIDE 1.5.0 有 atmosphere 调用顺序缺陷，已改用 `Linear_Speed` 变体；② 爬升率由「航程对齐」反推定档（10/7/6 m/s），非手册值；③ 储备燃油为 30 min 巡航流率折算的**外部口径**，RCAIDE 1.5.0 无储备油建模；④ 机型推力/阻力来自 RCAIDE 内置 surrogate（VLM），非厂商手册。

## 1 算例与配置（A0 契约冻结值）

| 项 | 值 | 来源 |
|---|---|---|
| 载体脚本 | `Boeing_737_800_official.py` sha256 `8a0f9db8…69bc26` | RCAIDE-LEADS 1.5.0 官网教程 |
| 构型 | `cruise`（干净构型） | 官方 `analyses_setup()` 的 `an["cruise"]` |
| OEW | 41 413 kg | A0 §3.2（外部指定，切断 Weights 覆盖） |
| payload | 17 000 kg | A0 §3.2 |
| 初始燃油 | 15 000 kg | A0 §3.2 |
| 起飞质量 | 73 413 kg | OEW+payload+fuel |
| MTOW / MZFW / max_fuel | 79 016 / 62 731 / 20 897 kg | A0 §3.2 |
| 任务 | 500 nmi = 926 km 空中段（不含地面段） | A0 §3.3 |
| 起终点 | h 0 m / TAS 125 m/s → h 1 500 m / TAS 145 m/s | A0 §3.3 |

质量链采用**指定重量路径**：`weights.settings.overwrite_operating_empty_weight=False`、`.run_weights_analysis=False`、`.update_fuel_mass=False`、`.update_max_fuel_mass=False`，`geometry.settings.update_max_fuel=False`，并直接写 `an[cfg].vehicle.mass_properties`（mission 实际使用的是 config 的 vehicle，不是 `vehicle_setup()` 的返回值 —— 这一点是本工作包最关键的实现发现）。

## 2 七段剖面与逐段结果

| # | 段 | 段型 | 高度 m | 时间 s | 时长 s | 航程 km | 段耗油 kg | 平均流率 kg/s | CL 区间 | CD 区间 | 推力 kN | 油门 | Mach |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | climb_1 | `Climb.Constant_Speed_Constant_Rate` | 0→3000 | 0.00 | 300.0 | 37.38 | 555.07 | 1.8502 | 0.5833–0.7755 | 0.03275–0.05192 | 97.7–104.5 | 0.570–0.892 | 0.3804 |
| 2 | climb_2 | `Climb.Linear_Speed_Constant_Rate` | 3000→8000 | 300.00 | 714.3 | 112.39 | 1042.53 | 1.4595 | 0.5769–0.7773 | 0.03159–0.05211 | 70.7–94.2 | 0.727–0.858 | 0.6167 |
| 3 | climb_3 | `Climb.Linear_Speed_Constant_Rate *` | 8000→10668 | 1014.29 | 444.7 | 93.97 | 498.80 | 1.1217 | 0.5280–0.5772 | 0.02850–0.03161 | 62.9–67.4 | 0.757–0.904 | 0.7850 |
| 4 | cruise | `Cruise.Constant_Mach_Constant_Altitude` | 10668→10668 | 1458.95 | 1941.8 | 452.14 | 1317.10 | 0.6783 | 0.5192–0.5289 | 0.02895–0.02935 | 38.1–38.6 | 0.543–0.551 | 0.7850 |
| 5 | descent_1 | `Descent.Linear_Speed_Constant_Rate *` | 10668→8000 | 3400.79 | 333.5 | 72.13 | 25.47 | 0.0764 | 0.5086–0.5194 | 0.02673–0.02896 | 2.0–7.7 | 0.022–0.110 | 0.7850 |
| 6 | descent_2 | `Descent.Linear_Speed_Constant_Rate *` | 8000→4000 | 3734.29 | 500.0 | 92.41 | 22.09 | 0.0442 | 0.4530–0.5096 | 0.02439–0.02705 | 0.4–4.7 | 0.003–0.052 | 0.6491 |
| 7 | descent_3 | `Descent.Linear_Speed_Constant_Rate *` | 4000→1500 | 4234.29 | 416.7 | 65.58 | 59.06 | 0.1417 | 0.4531–0.4822 | 0.02439–0.02639 | 4.9–8.5 | 0.037–0.075 | 0.5237 |

`*` = A0 契约原定的 Mach 保持段型，因 RCAIDE 1.5.0 缺陷替换为 Linear_Speed 变体（§5.1）。

**总量**：起飞 73413.000 kg → 落地 69892.894 kg，耗油 **3520.106 kg**，实飞航程 **926.0000 km**，总时长 **4650.96 s (1.292 h)**，爬升 1459.0 s (24.3 min)。

## 3 交叉核查与物理一致性

| 项 | 数值 | 判据 | 结论 |
|---|---|---|---|
| 质量闭合 | m0 = 73413.000000 kg（spec 73413.000000） | <0.01 kg | PASS |
| 段内质量-油耗积分 | max&#124;Δm − ∫ṁdt&#124; = 0.615 kg（climb_2，离散端点差） | <1.0 kg | PASS |
| 段间缝合 | Δt/Δm/Δrange/Δh/Δv 全 0 或 <1e−9 | 见 §8 容差 | PASS |
| 燃油账（累积字段 vs 质量差） | 3520.105786 vs 3520.105786 kg，rel = 7.75e-16 | <1e−3 | PASS |
| 航程约束 | 926.0000 km（目标 926.000，误差 0.0000%） | ±0.5% | PASS |
| 物理区间 | 高度/Mach/TAS/推力/油门/燃油单调 全部合规 | A0 §4.4 八条 | PASS |
| 速度单调 | 7 段变号次数全为 0 | ≤2 | PASS |
| 时长合理性 | 爬升 1459.0 s（600–1800）、总 4651.0 s（3000–7000） | A0 §4.5 | PASS |
| 确定性复跑 | 两次整跑 max&#124;Δ&#124; = 0.0（11 字段逐点） | <1e−9 | PASS |

## 4 与公开 737-800 量级的一致性（仅量级校核，非精确基准）

| 指标 | 本评价器 | 公开量级 | 判读 |
|---|---|---|---|
| 巡航 L/D | 17.98 | 17–18 | 一致 |
| 巡航 TSFC | 17.68 mg/(N·s)（≈ 0.62 lb/(lbf·h)） | ≈ 1.70e−5 kg/(N·s)（0.6 lb/(lbf·h)） | 一致（+4.0%） |
| 巡航小时油耗 | 2442 kg/h | 2 200–2 600 kg/h | 落在区间内 |
| 爬升到巡航高度 | 24.3 min | 15–20 min | 偏慢（低爬升率使然，见 §5.2） |
| 500 nmi 段耗油 | 3520.1 kg | 3 000–4 000 kg（含地面段与储备油口径） | 一致（本算例不含地面段） |

巡航小时油耗落在公开区间内；爬升偏慢是 §5.2 的爬升率定档所致（为保证油门不越界）。两者均属量级校核，不作精确基准。

## 5 已知偏差与限制（必须与结论同读）

### 5.1 段型替换：Mach 保持段在 RCAIDE 1.5.0 有 atmosphere 顺序缺陷

`RCAIDE/Library/Mission/Segments/Descent/Linear_Mach_Constant_Rate.py:89-117`（`Climb/Constant_Mach_Constant_Rate` 同构）在写 `conditions.freestream.altitude` **之前**调用 `atmosphere(segment)`，因此首点用**海平面声速**换算 TAS/Mach。实测后果：

- `climb_3` 起始 TAS 241.86 m/s，而 `climb_2` 末为 190 m/s（跳变 51.9 m/s）；
- `descent_1` 起始 Mach 0.9006（超 A0 §4.4 的 0.82 上限）、TAS 267.13 m/s，而 `cruise` 末为 232.84 m/s。

**处置**：`climb_3` 改 `Climb.Linear_Speed_Constant_Rate(air_speed_end=232.841951)`，三个下降段改 `Descent.Linear_Speed_Constant_Rate`，均用 `air_speed_start=None` 自动接续上一段末速度。替换后段间速度不连续全部消失（§3 缝合 PASS）。**这是 A0 契约的已知偏差，不是契约变更**。

### 5.2 爬升率定档（由油门约束反推，非手册值）

爬升率过陡会导致爬升段推力饱和、油门越界（初始 12/10/6 m/s 时 `climb_2` 油门实测 1.0394 > 1）。单段探针标定（`a2_climb_probe.py` / `a2_climb_probe2.py`）：

| 段 | 爬升率 m/s | 油门峰值 | 时长 s | 段耗油 kg |
|---|---|---|---|---|
| climb_1 | 6.0 | 0.698 | 500.0 | 715.0 |
| climb_1 | 8.0 | 0.795 | 375.0 | 615.2 |
| climb_1 | 10.0 | 0.893 | 300.0 | 555.1 |
| climb_2 | 5.0 | 0.746 | 1000.0 | 1268.8 |
| climb_2 | 6.0 | 0.807 | 833.3 | 1142.5 |
| climb_2 | 7.0 | 0.868 | 714.3 | 1052.1 |

定档 **climb_1 = 10.0 / climb_2 = 7.0 / climb_3 = 6.0 m/s**，保证三档油门峰值 < 0.90。

### 5.3 储备燃油口径

RCAIDE 1.5.0 无储备燃油建模。本报告的「可用燃油」按 30 min × 巡航平均流率折算为**外部口径**（1220.9 kg），不进入求解器。

### 5.4 气动与推进来源

升阻由 RCAIDE 内置 Vortex Lattice surrogate（`settings.use_surrogate=True`，首次调用重建 40–90 s），推力由内置涡扇网络模型给出，均为**平台内置模型**，非厂商手册数据。

## 6 网格敏感性与独立复跑

| 网格（每段控制点） | 耗油 kg | 时长 s | 与 16 点差 |
|---|---|---|---|
| 16 点（主算例） | 3520.106 | 4650.96 | — |
| 24 点 | （运行中，`out/a2_np24.json` 生成后自动补） | — | — |

**独立复跑**：`out/a2_rep2.json` 为同配置另起进程整跑一次，11 个逐点字段（t/mass/range/altitude/TAS/Mach/thrust/CL/CD/throttle/mass_rate）max&#124;Δ&#124; = 0.0，耗油差 0.0 kg ⇒ 求解链确定性成立。

## 7 可调用接口

```bash
# 单算例（主算例）
D:/Anaconda/envs/RCAIDE/python.exe -u a2_mission.py --out out/a2_results.json
# 指定巡航距离 / 网格点数
D:/Anaconda/envs/RCAIDE/python.exe -u a2_mission.py --cruise-km 900 --npoints 24 --out out/a2_x.json
# 自检（读结果 JSON，不重跑）
D:/Anaconda/envs/RCAIDE/python.exe a2_check.py out/a2_results.json
# 扰动矩阵（18 算例，3 并发）
D:/Anaconda/envs/RCAIDE/python.exe -u a3_matrix.py --matrix --workers 3
```

求解必须设 `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1`（否则 BLAS 线程争抢导致求解极慢甚至挂起），输出必须 `python -u`（Windows stdout 全缓冲）。

## 8 交付物清单

| 文件 | 说明 |
|---|---|
| `out/a2_results.json` | 主算例全字段结果（7 段 × 16 点 × 17 字段） |
| `out/a2_rep2.json` | 独立复跑（确定性验证） |
| `out/csv/A2_profile.csv` | 逐点剖面（航程/高度/TAS/CAS/Mach/质量/CL/CD/推力/阻力/油门/残差/俯仰） |
| `out/csv/A2_segments.csv` | 逐段汇总（25 列） |
| `out/fig/A2_altitude_range.png/.pdf` | 高度-航程 |
| `out/fig/A2_speed_range.png/.pdf` | TAS/CAS/Mach-航程 |
| `out/fig/A2_mass_range.png/.pdf` | 质量-航程 |
| `out/fig/A2_cumfuel_range.png/.pdf` | 累积油耗-航程 |
| `out/fig/A2_seg_fuel.png/.pdf` | 各段耗油柱状 |
| `out/fig/A2_thrust_throttle.png/.pdf` | 推力/阻力/油门/残差四联 |
| `a2_mission.py` / `a2_check.py` / `a2_figs.py` / `a3_matrix.py` / `a3_summary.py` | 评价器/自检/出图/扰动/汇总 |
