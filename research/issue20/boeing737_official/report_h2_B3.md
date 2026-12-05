# RCAIDE 737-800 全任务剖面核查 — B3 口径勘误、独立复跑与扰动回归报告

- 核查对象（两套，均固定）：
  - **repo 版** `D:/RCAIDE/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py`（git blob `04f0bb88…`，与 `docs/upstream-manifest.json` 记录的 `upstream_blob_sha1` 一致）
  - **official 版** `D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py`（sha256 `8a0f9db8…`，由官网教程页 12 个 notebook 代码块原样拼成）
- 运行环境：repo = `D:/Anaconda/envs/RCAIDE`（RCAIDE-LEADS 1.5.0）；official = `D:/RCAIDE/research/boeing737_official/env_off`（RCAIDE-LEADS 1.5.0 wheel，最小依赖环境）
- 本报告回答 B3 的三个问题：**后处理口径是否可信 / 结果是否可复现 / 输入扰动是否真进入求解**。

## 0 结论速览

| 问题 | 结论 |
|---|---|
| 上一轮报告的「燃油账差 −13 647.81 kg（−43.61%）」 | **口径错误，作废**。`fuel_consumption` 字段是**累积油耗**，上一轮当瞬时流量做了积分。改用 `mass_rate` 独立积分后，两版燃油账都自洽（repo 相对误差 **7.25e-04**、official **1.44e-04**）。 |
| 独立复跑一致性 | official 两次整跑 **逐位一致**（11 段 × 9 字段 max_abs=0.0）；repo 两次整跑 11 段 mass_end 差 **全 0.0**。求解器确定、无随机性。 |
| 航程扰动 | 真实进入求解且响应合理（official：cruise 1000→900 nmi ⇒ 总航程 **−183.56 km**、耗油 −531.82 kg、落地质量 +531.82 kg）。 |
| 载荷（cargo）扰动 | **死参数，与 base 逐位相同**。 |
| 起飞重量（MTOW/takeoff）扰动 | **死参数，与 base 逐位相同**（两版独立印证）。 |
| 公开数据校核 | **未做**（无同工况公开数据；本报告只做内部一致性校核）。 |
| B3 验收口径 | **部分通过**：口径与复现性可信、扰动可分辨；但质量/载荷/起飞重量三条输入链存在死参数，使「按输入做灵敏度分析」不可信。 |

## 1 口径勘误：`fuel_consumption` 是累积量，不是瞬时流量

### 1.1 证据

两版 11 个段的 `conditions.energy.fuel_consumption` 与 `conditions.energy.cumulative_fuel_consumption` **逐点完全相等**（`b3_fuel_integral2.json` 中每段 `fc_equals_cum=true`）。

源码依据（`RCAIDE/Library/Mission/Common/Energy/Update/thrust.py`）：

```python
conditions.energy.fuel_consumption = np.dot(I, conditions.weights.vehicle.mass_rate)
```

`I` 是积分矩阵 ⇒ 写入的就是**累积**耗油。

### 1.2 上一轮错在哪

上一轮 `b_checks.py` 用 `np.trapezoid(fuel_consumption, t)` 做「燃油独立积分」，等于把累积量再积一次，于是得到 `integral / mass_drop` 高达 16～30 000 的荒谬比值，进而写出「燃油账差 −13 647.81 kg / −43.61%」。同时把 `vehicle_setup` 里静态配置的 `mass_properties.fuel` 当成了初始装载（该字段随后会被 Weights 预处理覆盖，见 B1 报告）。

**两处都作废。** H2 之后的任何引用都不得再使用 −13 647.81 kg 这个数。

## 2 修正后的燃油账（`b3_fuel_integral2.py` → `b3_fuel_integral2.json`）

方法：用 `conditions.weights.vehicle.mass_rate`（kg/s）对 `conditions.frames.inertial.time` 做 trapezoid 积分，与同段 `mass` 首末差比对。

### 2.1 repo 版（11 段）

| 段 | Δmass (kg) | ∫mass_rate (kg) | 相对误差 |
|---|---|---|---|
| Takeoff_Ground_Run | 116.332612 | 116.336912 | 3.697e-05 |
| Takeoff_Climb | 14.503865 | 14.503898 | 2.274e-06 |
| Inital_Climb | 76.062821 | 76.062827 | 7.455e-08 |
| Climb_to_Cruise_1 | 826.420734 | 826.571283 | 1.822e-04 |
| Climb_to_Cruise_4 | 7 234.099583 | 7 253.723869 | 2.713e-03 |
| cruise | 21 315.511751 | 21 317.816474 | 1.081e-04 |
| descent_1 | 70.959949 | 71.452447 | 6.941e-03 |
| approach | 760.077537 | 760.082331 | 6.308e-06 |
| final_approach | 78.401284 | 78.401349 | 8.406e-07 |
| level_off_touchdown | 5.879364 | 5.879364 | 4.180e-10 |
| Landing | 795.644906 | 795.746908 | 1.282e-04 |
| **合计** | **31 293.894405** | **31 316.577664** | **7.248461e-04** |

### 2.2 official 版（11 段）

| 段 | Δmass (kg) | ∫mass_rate (kg) | 相对误差 |
|---|---|---|---|
| Takeoff | 162.537864 | 162.548208 | 6.364e-05 |
| climb_1 | 888.870738 | 888.951383 | 9.073e-05 |
| climb_2 | 999.582698 | 1 000.339999 | 7.576e-04 |
| climb_3 | 742.272415 | 742.365295 | 1.251e-04 |
| cruise | 5 569.435299 | 5 569.660918 | 4.051e-05 |
| descent_1 | 227.437977 | 227.501499 | 2.793e-04 |
| descent_2 | 133.939618 | 133.975642 | 2.690e-04 |
| descent_3 | 124.158067 | 124.174412 | 1.316e-04 |
| descent_4 | 127.738115 | 127.696234 | −3.279e-04 |
| descent_5 | 1 476.047754 | 1 476.047971 | 1.469e-07 |
| Landing | 2 681.377503 | 2 682.031060 | 2.437e-04 |
| **合计** | **13 133.398048** | **13 135.292620** | **1.442560e-04** |

### 2.3 判读

两版合计相对误差都在 **1e-4 量级**，逐段最大也只到 6.9e-03（repo `descent_1`，该段 Δmass 仅 71 kg，绝对差 0.49 kg，属梯形积分在小量上的相对放大，不是求解缺陷）。

⇒ **燃油质量流与质量变化在求解器内部是自洽的。** 上一轮所谓「燃油账不平」不成立。真正不平的是**质量输入链**（OEW 被覆盖、燃油被清零后回填、MTOW 与 cargo 死参数），已由 B1 报告定因。

## 3 独立复跑一致性（冻结容差后）

容差在复跑前冻结：逐点相对/绝对误差 1e-9、逐段 1e-8、总账 1e-8。

| 对象 | 方法 | 结果 |
|---|---|---|
| official | `b3_rerun_official.py` 独立整跑一次（`official_results_run2.pkl`），与首次结果逐段逐字段比对（`b3_rerun_compare.py` → `b3_rerun_compare.json`） | 11 段 × 9 字段（mass / time / range / alt / vel / mach / mass_rate / fuel_cons / cum_fuel）**max_abs = 0.0，max_rel_all = 0.0** ⇒ 逐位一致 |
| repo | 两次整跑（`out/repeat_diff.json`） | 11 段 mass_end `abs_diff` **全 0.0**；wall 146.07 s vs 149.59 s（时间不同、数值相同） |

结论：**求解器完全确定，无随机种子效应。** 后续任何「结果变了」都只能来自输入/配置/代码差异，不能归因于随机性——这对 B1/B2 的扰动解释很关键。

## 4 扰动实验

### 4.1 official 版四档（`b3_perturb_official.py` → `b3_perturb_official.jsonl`）

| 档位 | 修改 | mass_start→mass_end (kg) | fuel_burn (kg) | range (km) | time (s) | Δmass vs base | Δfuel | Δrange | wall (s) |
|---|---|---|---|---|---|---|---|---|---|
| base | — | 79 015.800→65 882.402 | 13 133.398 | 2 931.488 | 15 791.589 | — | — | — | 180.9 |
| distance_900nmi | `cruise.distance = 900 nmi` | 79 015.800→66 414.223 | 12 601.577 | 2 747.932 | 14 992.624 | **+531.821** | **−531.821** | **−183.556** | 180.5 |
| cargo_11000kg | `mass_properties.cargo = 11 000 kg` | 79 015.800→65 882.402 | 13 133.398 | 2 931.488 | 15 791.589 | **0.000000** | 0.000000 | 0.000000 | 181.0 |
| mtow_minus_1pct | `max_takeoff = takeoff = 78 225.642 kg` | 79 015.800→65 882.402 | 13 133.398 | 2 931.488 | 15 791.589 | **0.000000** | 0.000000 | 0.000000 | 185.8 |

**航程档**的逐段差异只有 cruise 一段变化（dt 8 037.776→7 233.998 s、dist 1 852.000→1 666.800 km、fuel 5 569.435→5 030.485 kg），其余 10 段与 base 逐位相同；Landing 因上游质量变小从 3 108.658 s 微变到 3 113.471 s。⇒ 距离是**真正参与求解**的自由输入。

### 4.2 repo 版两档（`out/perturb_valid.json` / `out/perturb_diff.json`）

| 档位 | 修改 | mass_end (kg) | range (km) | time (s) | Δ vs base |
|---|---|---|---|---|---|
| base | — | 47 706.105595 | 9 088.350943 | 40 752.656965 | — |
| A_distance_7000km | `cruise.distance = 7 000 km` | 48 675.303430 | 8 719.031037 | 39 154.030842 | Δmass **+969.198**、Δrange **−369.320**、Δtime **−1 598.626** |
| B_takeoff_78210kg | `max_takeoff = takeoff = 78 210 kg`（−1%） | 47 706.105595 | 9 088.350943 | 40 752.656965 | **与 base 逐位相同** |

### 4.3 两条「死参数」的独立证据

1. **cargo（official）**：payload 由 FLOPS 按 `number_of_passengers=170` 重算为 17 349.908 kg，`mass_properties.cargo` 不进质量链 ⇒ 改 10 000→11 000 kg 无任何影响。
2. **MTOW / takeoff（两版）**：`mass_properties.py:191-192` 只有在 `takeoff is None` 时才重算 `takeoff = operating_empty + payload + fuel`；两版脚本都显式给了 `takeoff`，且 OEW 随后被 Weights 覆盖（`overwrite_operating_empty_weight=True`）⇒ 用户设定的 MTOW 与状态初值脱钩。两个版本、两个独立环境给出同一结论，可排除单版本偶发。

### 4.4 未被扰动触发的项（说明为什么不做更多）

`initial_fuel` / `payload` 两项在本轮**未做独立扰动**：B1 已证明 `vehicle_setup` 里设的 `fuel` 会被 `compute_fuel_mass` 清零后由 `max_takeoff − OEW − payload` 回填（`mass_properties.py:186-188`），`payload` 由 FLOPS 重算——两者都不是「自由输入」，单独扰动只会重复得到死参数结论，不增信息量。真正需要的是**修复后的对照**（B1 已给开关矩阵 2×2 与 `run_weights=False` 共 5 组），不在 B3 重复。

## 5 后处理脚本排查表（B3 要求「先排查提取/统计脚本」）

| # | 怀疑点 | 排查方法 | 结论 |
|---|---|---|---|
| 1 | 质量对象取错 | 对比 `conditions.weights.vehicle.mass`（质量）、`mass_rate`（流量）、`vehicle.mass_properties.*`（静态配置快照）三处 | 前两者用于质量链与燃油积分（口径正确）；第三处**不能**当初始装载（上一轮错在此） |
| 2 | 燃油积分是否独立 | 用 `mass_rate` 独立积分与 Δmass 比对（本报告第 2 节） | 两版均自洽（1e-4 量级） |
| 3 | 速度取矢量分量还是模长 | Landing 首点 `freestream.velocity` 首值 145.0（配置值）vs `unknowns.ground_velocity` 首值 64.82（求解量） | **两处不同量，必须分开表述**；B2 已按此更正 |
| 4 | 加速度用差分还是谱微分 | `np.gradient(v, t)` 在 Chebyshev 非均匀网格上最大相对差 1.83；改用 `seg.state.numerics.time.differentiate`（谱微分矩阵 D@v）复核 | 11 段 `max_abs_err=max_rel_err=0.0` ⇒ 记录的加速度就是 D@v，**不能用 np.gradient 的差当缺陷证据** |
| 5 | 航程累计 | `frames.inertial.aircraft_range` 逐点单调性检查 | 两版全部段末值与报告 total 一致；repo 落地 range 9 088.35 km 含地面滑跑 |
| 6 | 时间轴 | 段间 `dt_gap` 检查 | 两版 10 个相邻段对 `dt_gap=0`（见 B2 报告 2.2） |

## 6 B3 验收口径

**部分通过。**

- 通过：口径勘误完成并可复算；两版燃油账自洽；两次独立整跑逐位一致；航程扰动真实进入求解且方向/量级合理。
- 未通过 / 保留：`cargo` 与 `MTOW/takeoff` 两条输入链是死参数，任何「按载荷或起飞重量做灵敏度/优化」的用法在当前版本上**不可信**；未做公开数据校核（无同工况公开数据），因此本报告的合理性判断**只到内部一致性层面**，不宣称与真实 737-800 性能吻合。

对下一轮「737 是否能作为单目标油耗优化评价器」的输入：**B3 本身不改变 B2 的判定（暂不可用）**，但补充了一条独立理由——即使忽略 Landing 病态，质量输入链的死参数也会让「以 MTOW/载荷为变量」的优化实验无法作为评价器使用。

## 附录 A 产物清单

| 文件 | 内容 |
|---|---|
| `b3_fuel_integral2.py` → `b3_fuel_integral2.json` | 两版 11 段燃油独立积分（`fc_equals_cum` 标记 + Δmass/∫mass_rate/rel） |
| `b3_rerun_official.py` → `official_results_run2.pkl` | official 独立第二次整跑（截断官方脚本到 `# BLOCK 19` 后 exec 前缀） |
| `b3_rerun_compare.py` → `b3_rerun_compare.json` | 两次整跑 11 段 × 9 字段逐点比对 |
| `b3_perturb_official.py` → `b3_perturb_official.jsonl` | official 四档扰动（断点续跑，按 case 名跳过） |
| `D:/RCAIDE/research/boeing737_check/out/baseline_full.json` | repo 版全字段提取（含 `mass_rate`） |
| `out/perturb_valid.json` / `out/perturb_diff.json` / `out/repeat_diff.json` | repo 版距离扰动 / MTOW 扰动 / 两次整跑比对 |

## 附录 B 复跑命令

```bash
# repo 版（D:/Anaconda/envs/RCAIDE）
cd /d/RCAIDE/research/boeing737_check && D:/Anaconda/envs/RCAIDE/python.exe extract_full.py

# official 版（三份脚本都必须 cwd=run/VnV/Vehicles）
cd /d/RCAIDE/research/boeing737_official/run/VnV/Vehicles
MPLBACKEND=Agg MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" PYTHONIOENCODING=utf-8 \
  ../../../env_off/Scripts/python.exe ../../../b3_rerun_official.py
MPLBACKEND=Agg MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" PYTHONIOENCODING=utf-8 \
  ../../../env_off/Scripts/python.exe ../../../b3_perturb_official.py

# 燃油积分（两版都用 env_off 的 python，只读既有 JSON/pkl）
cd /d/RCAIDE/research/boeing737_official && env_off/Scripts/python.exe b3_fuel_integral2.py
```
