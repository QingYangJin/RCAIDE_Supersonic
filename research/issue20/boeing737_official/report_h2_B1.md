# B1 质量账核查报告：kg/lb、MTOW/OEW/载荷/燃油、储备与更新开关

**Issue**：GitHub Issue #20 / ISSUE20-H2（B1 工作包）
**日期**：2026-12-05
**核查对象**：①仓库版 `tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py` @ `ec65e5a9`；②官方版 `research/boeing737_official/Boeing_737_800_official.py`（官网教程原文），各自在独立环境运行。
**结论一句话**：**两版的「质量账缺口」都不是物理结论，而是 RCAIDE 1.5.0 质量预处理把用户给定的 OEW/燃油覆盖掉造成的**——`overwrite_operating_empty_weight=True` 与 `update_fuel_mass=True` 是默认值，加上**官方脚本的油箱体积恒为 0（用了 1.5.0 不认的 `internal_volume` 扁平键）**，燃油被清零后再用 `max_takeoff − (OEW+payload)` 回填。**`takeoff` 一旦被显式赋值就永不被重算**，所以 `update_takeoff_weight` 在 1.5.0 里实际不存在该开关。

---

## 0. 结论速览

| 问题 | 结论 |
|---|---|
| kg/lb 混用是否造成错误 | **是，但只在仓库版的输入侧**。`max_fuel=70000 lbs`、`operating_empty=41412 lbs` 被正确换算为 31 751.47 / 18 784.17 kg（RCAIDE 的 `Units.lbs` 是单位对象，赋值即换算），数值没错；错的是**这些值随后被 Weights 分析覆盖**。 |
| 官方版 OEW/max_fuel 是否自洽 | **否**。62 746.4 + 20 897.0 = 83 643.4 kg > MTOW 79 015.8 kg，满油即超重，输入本身不可能同时满足。 |
| 官方版燃料为什么是 −0.00 | **油箱体积为 0**。脚本设的是 `fuel_tank.internal_volume`（扁平 Data 键，1.5.0 的 `Fuel_Tank` 没有该属性），而 `compute_fuel_mass` 只认 `volume_properties.net_volume`；脚本又从未设 lengths/widths/heights ⇒ net_volume = 0 ⇒ 燃油质量被写成 0。 |
| 仓库版为什么有 14 468 kg 缺口 | **仓库版连 fuel_tank 对象都没有**（grep `fuel_tank/Fuel_Tank/fuel_lines/busses` 全 0 命中），燃料网络为空 ⇒ 同样 fuel=0 ⇒ 回填 `max_takeoff − (OEW+payload)`。 |
| MTOW 是否参与求解 | **否**。扰动 max_takeoff/takeoff 79 000→78 210 kg，结果与基线**逐位相同**（首段 mass_start 仍 79 000.00）。原因：`takeoff` 非 None 时不重算（`mass_properties.py:191-192`），而 Weights 又把 OEW 换掉，整条链与用户设的 takeoff 脱钩。 |
| 燃油「账面」与「烧掉」是否一致 | **一致（H2 更正上一轮）**。`fuel_consumption` 字段是**累积油耗**（与 `cumulative_fuel_consumption` 逐点全等），独立积分必须用 `mass_rate`。用 mass_rate 积分：仓库版总账相对误差 **7.25e−4**，官方版 **1.44e−4**。上一轮报告里「燃油账差 −13 647.81 kg（−43.61%）」是错误口径，**作废**。 |
| 储备燃油 | RCAIDE 1.5.0 **无储备燃油（reserve fuel）建模**：没有 `reserve_fuel`/`fuel_reserves` 属性，任务结束后剩余燃油只是质量差，不被判定为储备。 |
| 落地燃油是否为零 | **不是**。燃油是动态状态：仓库版落地 47 706.11 kg（含剩余燃油），官方版 65 882.40 kg。不能用 vehicle_setup 的静态 `fuel` 字段推断落地油量。 |

---

## 1. 质量预处理的源码机制（RCAIDE-LEADS 1.5.0）

文件：`env_off/Lib/site-packages/RCAIDE/Library/Mission/Common/Pre_Process/mass_properties.py`

```python
# :134-135
update_max_fuel_mass = weights_analysis.settings.update_max_fuel_mass
update_fuel_mass     = weights_analysis.settings.update_fuel_mass
compute_fuel_mass(analyses.vehicle, update_fuel_mass, update_max_fuel_mass)

# :179-180
if weights_analysis.settings.overwrite_operating_empty_weight:
    analyses.vehicle.mass_properties.operating_empty = analyses.vehicle.mass_properties.weight_breakdown.empty.total

# :186-188  (fuel 为 0 时回填)
if (analyses.vehicle.mass_properties.fuel == 0 or is None) and propulsion_architecture != 'Electric':
    analyses.vehicle.mass_properties.fuel = max_takeoff - (operating_empty + payload)

# :191-192  ★ 只有 takeoff 为 None 才重算
if takeoff is None:
    takeoff = operating_empty + payload + fuel

# :195-196
max_zero_fuel = operating_empty + max_payload
```

默认设置（`Framework/Analyses/Weights/Weights.py:81-90`）：

| 开关 | 默认值 |
|---|---|
| `run_weights_analysis` | True |
| `overwrite_operating_empty_weight` | **True** |
| `update_fuel_mass` | **True** |
| `update_max_fuel_mass` | False |
| `iterate_mtow` | False |

`compute_fuel_mass`（`Library/Methods/Powertrain/Sources/Fuel_Tanks/compute_fuel_mass.py`）遍历 `network.fuel_lines[].fuel_tanks` 与 `network.busses[].fuel_tanks`，累加 `fuel_tank.volume_properties.net_volume × fuel.density`，并在 `update_fuel_mass` 时把 `fuel_tank.fuel.mass_properties.mass` 直接改写为该乘积。**它完全不读 `internal_volume`**。

`compute_prismatic_tank_volume`：`inner_length = lengths.external − 2·wall_thickness`（wall 默认 1e−3），`net_volume = inner_length × inner_width × inner_height`。全 0 输入 ⇒ 0 体积。

预处理调用顺序（`Framework/Mission/Sequential_Segments.py:20`）：`geometry → mass_properties → aero → stability → energy → emissions → set_residuals_and_unknowns`。**单跑 mass_properties 不准确**，必须先跑 geometry。

---

## 2. 官方版实测：开关 2×2 矩阵

脚本 `b1_switch_matrix_faithful.py`（先 `geometry()` 再 `mass_properties()`），产物 `b1_switch_matrix_faithful.json`。

预处理前（各组相同）：max_takeoff 79 015.8 / takeoff 79 015.8 / OEW 62 746.4 / payload 0.0 / fuel 0.0 / max_fuel 20 897.0 / max_zero_fuel 62 732.0 / max_payload 0.0。Weights 分解四组一致：`wb_empty_total = 37 838.04132296861`、`wb_op_items = 2 492.795964456276`、`wb_payload_total = 17 349.9081525`。

| 组合 (ow / uf) | OEW | payload | fuel | takeoff | MZFW | 闭合 OEW+payload+fuel−takeoff |
|---|---|---|---|---|---|---|
| **默认（True/True）= 官方实跑** | 37 838.0413 | 17 349.9082 | **−6.4e−06** | 79 015.8 | 37 838.0413 | **−23 827.851** |
| ow=False | 62 746.4 | 17 349.9082 | −6.4e−06 | 79 015.8 | 62 746.4 | +1 080.508 |
| uf=False | 37 838.0413 | 17 349.9082 | −6.4e−06 | 79 015.8 | 37 838.0413 | −23 827.851（与默认同） |
| ow=F, uf=F | 62 746.4 | 17 349.9082 | **−1 080.508**（负油） | 79 015.8 | 62 746.4 | **0.0** |
| run_weights=False | 62 746.4 | 0.0 | −6.4e−06 | 79 015.8 | 62 732.0 | −16 269.400 |

**读法**：

1. 默认组合下燃油被清零、OEW 被换成 FLOPS 重算值 37 838.04 ⇒ 质量账不可能闭合（缺口 −23 827.85 kg）。这正是官方 notebook 打印的 `Fuel −0.00 / Takeoff 79 015.80`。
2. `uf=False` 与默认**完全相同**——因为燃油早在 `compute_fuel_mass` 里被按 0 体积写成 0，回填路径只看「fuel 是否为 0」，与 uf 无关。
3. `ow=F, uf=F` 时闭合为 0，但**燃油是负的 −1 080.508 kg**：`fuel = max_takeoff − OEW − payload = 79 015.8 − 62 746.4 − 17 349.908 = −1 080.508`。这说明三个数本身互相矛盾（OEW + payload 已超 MTOW）。
4. `run_weights=False` 保留用户 OEW，但 payload 保持 0 ⇒ 闭合 −16 269.4 kg。

---

## 3. 仓库版实测：质量账缺口 14 468.37 kg 的完整链条

脚本 `D:/RCAIDE/research/boeing737_check/b1_repo_mass_chain.py` → `out/b1_repo_mass_chain.json`。

| 阶段 | max_takeoff | takeoff | OEW | payload | fuel | max_fuel | max_zero_fuel |
|---|---|---|---|---|---|---|---|
| vehicle_setup 后 | 79 000.0 | 79 000.0 | **18 784.167** | 10 500.0 | **15 875.733** | 31 751.466 | 62 732.0 |
| geometry+mass_properties 预处理后 | 79 000.0 | 79 000.0 | **36 385.547** | 10 500.0 | **17 646.080** | 31 751.466 | 57 385.547 |

- OEW 从 18 784.167 → 36 385.547（+17 601.38 kg，被 FLOPS 重算覆盖）
- fuel 从 15 875.733 → 17 646.080（+1 770.35 kg，被 `max_takeoff − OEW − payload` 回填）
- 闭合：36 385.547 + 10 500 + 17 646.080 = **64 531.627 kg**，比 takeoff 79 000.0 少 **14 468.373 kg** ⇒ 这就是上一轮报告里的「质量账缺口 14 468.37 kg」。
- 输入侧换算核验：41 412 lbs × 0.45359237 = 18 784.167 kg ✓；70 000 lbs × 0.45359237 = 31 751.466 kg ✓ ⇒ **lb→kg 换算本身正确**，缺口感来自覆盖而非单位。
- 仓库版 `vehicle.networks` 结构与官方版相同（只有 `fuel` 网络），但**没有任何 fuel_tank 对象**（`grep fuel_tank` 全 0 命中），燃料网络为空 ⇒ `compute_fuel_mass` 返回 0 ⇒ 触发回填。

---

## 4. 程序化断言（Issue #20 B1 要求的四条）

以下断言在官方版上实测（`b1_switch_matrix_faithful.json` + `b1_stage.json`）：

| 断言 | 实测结果 |
|---|---|
| A1: OEW + Payload + Fuel = 实际起飞质量 | **默认组合 FAIL**：37 838.04 + 17 349.91 + (−0.00) = 55 187.95 ≠ 79 015.80（差 −23 827.85）。ow=F&uf=F 组合 PASS 但燃油为负。 |
| A2: 各质量上限 | **FAIL**：payload 17 349.91 > max_payload 0.0（触发警告）；OEW+max_fuel = 83 643.4 > MTOW 79 015.8。 |
| A3: 燃油流量独立积分 = 质量变化 | **PASS**：官方总账 Σdmass 13 133.398 kg vs Σ∫mass_rate 13 135.293 kg，相对误差 **1.443e−4**；仓库 31 293.894 vs 31 316.578，**7.248e−4**。 |
| A4: 储备定义 | **N/A**：RCAIDE 1.5.0 无储备燃油建模，无对应属性可断言。 |

补充断言（落地燃油非零）：仓库版落地 47 706.11 kg、官方版 65 882.40 kg，均远高于 OEW，说明燃油是**动态状态**而非静态配置快照；不能用 `vehicle.mass_properties.fuel` 推断落地油量。

---

## 5. 两个「合法路径」的区分（Issue #20 B1 明确要求）

Issue #20 要求区分「指定可信重量」与「根据构型重新计算重量」两条合法路径，**不直接强制关闭所有覆盖开关**。核查结论：

1. **RCAIDE 1.5.0 的设计意图**是让 Weights 分析（FLOPS 经验公式）从构型重算 OEW，覆盖用户给的 `operating_empty`。这是合法路径，**不是 bug**。
2. **但官方脚本同时做了两件互相矛盾的事**：既给了 OEW/max_fuel 的具体数值（暗示「可信重量」路径），又从不设油箱几何（让重算路径把燃油算成 0）。两条路径的证据链都断在半路。
3. **仓库版**走的是"完全重算"路径（无油箱对象），但保留了用户给的 takeoff=79 000 与 payload=10 500 ⇒ takeoff 永不重算（:191-192），且 OEW 被覆盖后 takeoff 变成孤立常量 ⇒ **这就是缺口**。
4. **结论**：报告不主张"关掉覆盖开关"，而是指出**必须二者择一并补全缺失对象**：
   - 路径 A（可信重量）：`ow=False, uf=False` + 显式给出与 MTOW 一致的 OEW/payload/fuel，并设好油箱几何使 `max_fuel` 可信；
   - 路径 B（构型重算）：保留默认开关 + **补齐油箱几何（lengths/widths/heights 或 integral tank 段定义）** + 接受 FLOPS 重算的 OEW + 让 `takeoff` 保持 None 以便重算。
   现状是两条路径都不完整，因此账不闭合。

---

## 6. kg/lb 与航程/储备定义核对

- **单位换算**：`Units.lbs` / `Units.ft` / `Units.knots` / `Units.nmi` 是 RCAIDE 的单位对象，赋值时即换算为 SI。实测 41 412 lbs → 18 784.167 kg、70 000 lbs → 31 751.466 kg、3 500 nmi → 6 482 km、36 000 ft → 10 972.8 m，换算系数与标准值一致（0.45359237 / 0.3048 / 1.852）。
- **航程定义**：两版都用 `design_range = 3 500 nmi`（6 482 km）作为设计航程**声明**，但任务剖面里写的巡航距离完全不同：仓库版 7 370 km、官方版 1 000 nmi（1 852 km）。声明值与任务值不一致（仓库版任务距离是声明值的 1.14 倍，官方版只有 0.29 倍）。
- **储备燃油**：RCAIDE 1.5.0 的任务求解不建模 reserve fuel。落地剩余燃油 = 起始质量 − 耗油 − OEW − payload 的残差，不是"储备"。报告不做储备合规判断。
- **MTOW 与 max_landing**：两版都只把 `max_takeoff` 当上限，`max_landing` 为 None（无着陆重量限制建模）。

---

## 7. 上一轮报告的错误口径更正（H2 必改）

| 上一轮（report.md）说法 | H2 核查结论 |
|---|---|
| 「燃油账差 −13 647.81 kg（−43.61%）」 | **错误口径**。当时把 `fuel_consumption`（累积量）当瞬时流量做 `trapz`，并把 vehicle_setup 的静态 `fuel` 当初始装载。按 `mass_rate` 正确积分后两版燃油账均自洽（7.25e−4 / 1.44e−4）。 |
| 「质量账缺口 14 468.37 kg」 | **数值正确，但归因要改**：不是单位错误，是 Weights 覆盖 + 空燃料网络导致的回填不一致（本文 §3）。 |
| 「RCAIDE 1.5.0 无储备燃油建模」 | 维持。 |
| 「payload 与 max_takeoff 是死参数」 | **修正为**：`takeoff` 在非 None 时是死参数（:191-192），payload 由 FLOPS 从乘客数重算，用户给的 payload 只在回填公式里当输入。 |

---

## 8. 产物清单

| 文件 | 说明 |
|---|---|
| `b1_switch_matrix_faithful.py` → `b1_switch_matrix_faithful.json` | 官方版 2×2 开关矩阵（先 geometry 后 mass_properties） |
| `b1_stage.json` | 官方版 vehicle_setup / analyses_setup 两阶段质量快照 |
| `b1_mass_probe.py` / `b1_fuel_probe.py` | 早期探测脚本（保留） |
| `D:/RCAIDE/research/boeing737_check/b1_repo_mass_chain.py` → `out/b1_repo_mass_chain.json` | 仓库版质量链（setup → 预处理 → 首段质量） |
| `b3_fuel_integral2.py` → `b3_fuel_integral2.json` | 两版燃油独立积分（正确口径） |

## 9. 复跑命令

官方版开关矩阵：
```bash
cd /d/RCAIDE/research/boeing737_official/run/VnV/Vehicles
MPLBACKEND=Agg MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" \
  PYTHONIOENCODING=utf-8 ../../../env_off/Scripts/python.exe ../../../b1_switch_matrix_faithful.py
```

仓库版质量链：
```bash
cd /d/RCAIDE/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission
MPLBACKEND=Agg MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" \
  D:/Anaconda/envs/RCAIDE/python.exe D:/RCAIDE/research/boeing737_check/b1_repo_mass_chain.py
```
