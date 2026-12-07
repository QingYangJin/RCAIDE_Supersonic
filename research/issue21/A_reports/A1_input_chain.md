# A1：重量、油箱、推进与输入链核查（Issue #21 / A 工作包）

> 本报告由 `a1_report.py` 从 `out/a1_verify.json` 与 `out/a1_supply.json` 自动生成，表中数字均为程序读取，未经手工转录。

## 0 结论摘要

**A1 验收通过：指定重量路径在 vehicle → configs → analyses → mission 各层均已生效，9/9 项质量恒等式与容量检查全部 PASS（verdict=OK）。**

- 质量恒等式 m_start = OEW + payload + fuel_start = **73413.000 kg** 精确成立（误差 0.0）；
- 油箱容量由几何反算得到 **20897.0 kg**（net_volume 25.991294 m³ × 804 kg/m³），不再为 0；
- 燃料供给链完整：`fuel_line.assigned_propulsors` 解析出 **2** 个 propulsor，无悬挂引用；
- 7 个 config 的 mass_properties 与 tank 全部一致（同一组冻结值）；

**A1 最重要的两条实现发现**（都已写入 A0 契约前提，后续工作包必须遵守）：

1. mission 实际使用的是 `analysis.vehicle`（config 对象），**不是** `vehicle_setup()` 返回的 base vehicle —— 两者 `mass_properties` 不是同一对象（实测 `veh is cfgs['base'] = False`、`an['cruise'].vehicle is cfgs['cruise'] = True`）。所以改质量必须改 `an[cfg].vehicle.mass_properties`。
2. `Fuel_Tank` 在 RCAIDE 1.5.0 中**没有 `internal_volume` 属性**（官方脚本 :636 设的是幽灵属性）；`net_volume` 只能由 `lengths/widths/heights.external` 经 `compute_prismatic_tank_volume` 算出，直接赋值会被 `geometry.compute_fuel_volume()` 覆盖回 0。

## 1 核查层次

| 层 | 对象 | 核查项 | 结论 |
|---|---|---|---|
| vehicle | `vehicle_setup()` 返回值 | OEW/fuel/payload/takeoff 是否被下游读取 | 否（仅作为 config 的模板） |
| configs | `configs_setup(veh)` 的 7 个 config | 每个 config 的 `vehicle.mass_properties` | 全部可用且一致 |
| analyses | `analyses_setup(cfgs)` 的 7 个 analysis | `weights.settings` 开关是否被写入 | 是（在 `weights.settings` 下，非 Data 层） |
| mission | 每段 `seg.analyses` 指向的 analysis | 段初始化读 takeoff | 是（`Initialize/weights.py:99`） |
| results | `mission.evaluate()` 输出 | 质量率/燃油累积字段 | 与质量差闭合（rel 7.8e-16） |

## 2 开关语义与实际生效值（before → after）

六个开关全部位于 `analysis.weights.settings`（写成 `analysis.weights.overwrite_operating_empty_weight` 是无效的，会落到 Data 层）。

| 开关 | before | after | 语义 |
|---|---|---|---|
| `overwrite_operating_empty_weight` | True | False | OEW 覆盖 |
| `run_weights_analysis` | True | False | 跑 FLOPS 重量分析 |
| `update_fuel_mass` | True | False | 燃油被 net_volume*density 覆盖 |
| `update_max_fuel_mass` | False | False | max_fuel 被容量覆盖 |
| `iterate_mtow` | False | False | MTOW 迭代 |
| `geometry.settings.update_max_fuel` | True | False | 几何更新时改写 max_fuel |

**before 状态就是官方脚本的原样状态**：`overwrite_operating_empty_weight=True` → OEW 被 FLOPS 结果 62,746.4 kg 覆盖；`update_fuel_mass=True` → 燃油被 net_volume(=0)×density 清零；`takeoff` 显式给定 79,015.8 kg 且永不重算 ⇒ 质量账缺口。三条叠加正是 #20 查到 14,468 kg 缺口的完整机制。

## 3 质量恒等式与容量检查（9 项）

| 检查项 | 数值 | 判据 | 结论 |
|---|---|---|---|
| `sum_components_eq_takeoff` | 73413.000000 | OEW+payload+fuel vs takeoff | PASS |
| `takeoff_eq_spec` | 73413.000000 | vs frozen contract | PASS |
| `mzfw_le_takeoff` | 62731.000000 | MZFW <= takeoff | PASS |
| `oew_plus_maxfuel_le_mtow` | 62310.000000 | OEW+max_fuel <= MTOW | PASS |
| `fuel_le_max_fuel` | 15000.000000 | start fuel <= capacity | PASS |
| `tank_capacity_ge_fuel` | 20897.000000 | net_volume*density >= fuel | PASS |
| `tank_mass_eq_fuel` | 15000.000000 | tank fuel mass == vehicle fuel | PASS |
| `fuel_positive` | 15000.000000 | no negative fuel | PASS |
| `end_fuel_nonneg` | 11479.894214 | fuel_start - fuel_used | PASS |

**数值来源**：`after.base.mass` —— OEW **41413.0** / payload **17000.0** / fuel **15000.0** / takeoff **73413.0** / max_takeoff **79016.0** / max_zero_fuel **62731.0** / max_fuel **20897.0** kg。

**末端燃油**（读 a2_results_v2.json）：初始 15000.0 kg − 消耗 3520.106 kg = **11479.894 kg**，非负且未超容量 ⇒ 500 nmi 任务在 15,000 kg 初始燃油下可行。

## 4 油箱几何与 net_volume（A1 修掉的硬伤）

### 4.1 根因

`Fuel_Tank` 类无 `internal_volume` 字段；`compute_prismatic_tank_volume` 只认 `lengths/widths/heights.external`（`Library/Methods/Powertrain/Sources/Fuel_Tanks/Non_Integral_Tank/compute_prismatic_tank_volume.py`）：

```python
inner_length = l - 2*t; inner_width = w - 2*t; inner_height = h - 2*t
fuel_tank.volume_properties.net_volume   = inner_length*inner_width*inner_height
fuel_tank.volume_properties.gross_volume = l*w*h
```

官方脚本三个几何字段全为 0 ⇒ net_volume = 0 ⇒（在 `update_fuel_mass=True` 时）燃油被 `net_volume*density` 清零。直接把 `net_volume` 写成 `fuel/density` 也不行：`geometry.compute_fuel_volume()`（`Framework/Analyses/Geometry/Geometry.py:44`，默认开）会再用几何字段重算一遍，覆盖回 0。

### 4.2 修法（`a2_mission.py:52-67` `set_tank_geometry`）

按目标容量反算几何：`target_nv = target_kg/density`，取 W=1.90 m、H=2.20 m、壁厚 1e-3 m，

```python
inner_l = target_nv / ((W-2T)*(H-2T));  lengths.external = inner_l + 2T
tk.compute_volume(vehicle.wings, vehicle.fuselages, fuel_line.fuel_tanks)   # 用平台方法重算
```

实测（target = max_fuel = 20,897 kg）：net_volume = **25.991294 m³**、gross_volume = 26.050716 m³、反算容量 = **20897.0 kg**、相对误差 0。

**几何与质量分离**：油箱几何按 `max_fuel` 定容（容量 20,897 kg），燃油质量按 `fuel_start` 定（15,000 kg）—— 这才是契约要求的语义（容量是上界，装载量是输入）。

### 4.3 各 config 一致性

| config | net_volume m³ | density | 容量 kg | 油箱燃油 kg | mp.fuel kg | mp.takeoff kg | 几何 l×w×h m |
|---|---|---|---|---|---|---|---|
| base | 25.991294 | 804 | 20897.0 | 15000.0 | 15000.0 | 73413.0 | 6.2322×1.90×2.20 |
| cruise | 25.991294 | 804 | 20897.0 | 15000.0 | 15000.0 | 73413.0 | 6.2322×1.90×2.20 |
| takeoff | 25.991294 | 804 | 20897.0 | 15000.0 | 15000.0 | 73413.0 | 6.2322×1.90×2.20 |
| cutback | 25.991294 | 804 | 20897.0 | 15000.0 | 15000.0 | 73413.0 | 6.2322×1.90×2.20 |
| landing | 25.991294 | 804 | 20897.0 | 15000.0 | 15000.0 | 73413.0 | 6.2322×1.90×2.20 |
| short_field_takeoff | 25.991294 | 804 | 20897.0 | 15000.0 | 15000.0 | 73413.0 | 6.2322×1.90×2.20 |
| reverse_thrust | 25.991294 | 804 | 20897.0 | 15000.0 | 15000.0 | 73413.0 | 6.2322×1.90×2.20 |

7 个 config 全同 ⇒ 任何段用哪个 analysis 都读到同一组质量与容量。

## 5 燃料供给绑定

`Turbofan` 实例**没有** `fuel_line` 属性（`dir()` 里无任何 fuel/line 字段）⇒ 绑定方向只能是 `fuel_line.assigned_propulsors`，由 `Framework/Networks/Network.py:106` 的 `for propulsor_group in fuel_line.assigned_propulsors` 驱动燃油流量累加。

| 项 | 值 |
|---|---|
| fuel_line tag | `fuel_line` |
| active | True |
| assigned_propulsors | `[["starboard_propulsor", "port_propulsor"]]` |
| 解析到的 propulsor | `["starboard_propulsor", "port_propulsor"]` |
| 悬挂引用 | `[]` |
| 该 line 下油箱数 | 1 |

⇒ 两个 propulsor（星/左）都挂在同一条 fuel_line 上、共用一个油箱，燃油流量能正确汇总到 `conditions.energy.fuel_lines[...].fuel_mass_flow_rate`，与 A2 的燃油账闭合（rel 7.8e-16）互相印证。

## 6 载荷分项与乘客/货物字段

| 字段 | 值 | 说明 |
|---|---|---|
| `weights.aircraft_type` | `Transport` | Weights 分析分支（Transport 走运输类重量估算） |
| `mp.max_payload` | 17000.0 kg | 契约设定为 payload 上界 |
| `mp.cargo` | 10000.0 kg | 官方脚本 cargo=10,000；**不参与**质量链（见 §7.2） |

`number_of_passengers` 与 `cargo` 只在 Weights 分析路径（`run_weights_analysis=True` / `overwrite_operating_empty_weight=True`）下才影响结果；走指定重量路径后两者都是**不生效的输入**。这一点必须在任何宣称「载荷敏感性」的结论前说明。

## 7 扰动有效性

### 7.1 静态层：payload 与 fuel 分别改动都进入 takeoff

| 算例 | payload kg | fuel kg | m_start kg | ZFW kg |
|---|---|---|---|---|
| base | 17000 | 15000 | 73413.0 | 58413.0 |
| payload_down | 10000 | 15000 | 66413.0 | 51413.0 |
| fuel_down | 17000 | 8000 | 66413.0 | 58413.0 |
| both_down | 10000 | 8000 | 59413.0 | 51413.0 |

四条算例的 m_start 各不相同 ⇒ payload 与 fuel 都能通过 `m_start` 进入求解。

### 7.2 动力学层：等 m_start 的两个算例结果逐点相同（重要结论）

`payload_10000`（payload 10,000 / fuel 15,000）与 `fuel_8000`（payload 17,000 / fuel 8,000）的 m_start 都是 **66413.0 kg**。两次整跑 12 个逐点字段 max|Δ| = **0.0**。

⇒ **RCAIDE 的空中任务求解只看总质量 m_start，不看它由 OEW/payload/fuel 怎样拆出**（`Initialize/weights.py:99` 取 `mass_properties.takeoff`；之后质量率只由推力与 TSFC 决定）。所以：

- 「载荷扰动」与「初始燃油扰动」在本平台上**不是两个独立的物理自由度**，只有 m_start 是；
- 这不违反 A1 要求（两个扰动都能进入求解），但任何「同 m_start 下 payload 换 fuel」的对比都没有意义，必须报告为等价；
- 若将来要区分，只能让 payload 通过 ZFW/MZFW 约束或让 fuel 通过容量/末端油约束起作用 —— 当前构型两者都不触及约束。

### 7.3 工程含义

A3 的扰动矩阵中 payload 组与 fuel 组的响应必须按「组内单调、组间可重合」解读：payload 10,000 与 fuel 8,000 的结局完全相同，是平台语义而非数值巧合（已用逐点对比证实）。

## 8 与 Issue #21 · A1 验收条款的逐条对照

| 条款 | 落实情况 | 证据 |
|---|---|---|
| 逐层核查质量生效值，选定路径 | ✅ 选「指定重量」路径，7 层全查 | §1、§2 |
| 检查 Weights 覆盖/重算开关语义 | ✅ 六开关全关，实测 before/after | §2 |
| 油箱几何/net_volume/密度/容量 | ✅ 几何反算修好 0 容量 | §4 |
| 推进网络与燃料供给绑定 | ✅ fuel_line → 2 propulsor，无悬挂 | §5 |
| 载荷分项与乘客/货物字段 | ✅ 已查明走指定路径后不生效 | §6 |
| 禁止用不存在的油箱字段 | ✅ 不再使用 `internal_volume` | §4.1 |
| 禁止负燃油 | ✅ 初始 15,000 kg、末端 11479.9 kg | §3 |
| 禁止无解释的质量缺口 | ✅ 恒等式误差 0.0，缺口机制已定因 | §2、§3 |
| 禁止硬编码 takeoff 掩盖不闭合 | ✅ takeoff 由三项相加得出，且断言校验 | §3 |
| 载荷/初始燃油可独立扰动进入求解 | ✅ 四算例 m_start 各异 | §7.1 |
| MTOW 仅作约束 | ✅ OEW+max_fuel = 62310.0 ≤ 79016.0 | §3 |

## 9 已知边界与遗留

1. OEW 41,413 kg 是**外部指定值**，不是本模型重量分析的结果 ⇒ 所有油耗结论都是「给定 OEW 下的内部一致解」，不能宣称真实 737-800 绝对油耗已获验证。
2. 油箱用一个等效棱柱体代表（1.9×2.2×L），只保证容量等价；真实 737 的机翼整体油箱分段与重心影响未建模。
3. payload 与 fuel 的动力学等价性（§7.2）是 RCAIDE 空中任务实现的结构性特征，不是本评价器的选择；要打破必须引入 ZFW/MZFW 约束路径或分段耗油约束，属于后续工作。
4. `cargo` 字段在当前路径下完全无效；若上游要求货物计入，需回到 Weights 分析路径并重新承担其全部不一致风险。

## 10 脚本与产物清单

| 文件 | 说明 |
|---|---|
| `a1_verify.py` | 逐层核查 + 9 项断言（build 阶段 2.5 s，只做预处理不跑 mission） |
| `a1_supply.py` | 燃料供给链、载荷字段、各 config 油箱一致性、扰动探针 |
| `out/a1_verify.json` | before/after 全快照 + identity + checks + verdict + a2_refuel |
| `out/a1_supply.json` | fuel_lines / propulsors / payload_fields / configs / disturb_probe |
| `report_h2_A1.md` | 本报告 |

本报告所有数字来自 `out/a1_verify.json` 与 `out/a1_supply.json`；`set_tank_geometry` 的实际生效由 `a2_results_v2.json` 的整跑结果反向验证（与 v1 在 11 个逐点字段上 max|Δ| = 8.7e-11）。