# A0 参考构型与任务契约冻结（Issue #21 / A 工作包 P0）

生成时间：2026-12-07 | 分支：`research/airborne-mission-fsaf-benchmark` | 基点 `ec65e5a9a723bc52df8075a395fcaf9e0fd0fc2b`
本文件是 A 工作包的**契约基线**：A1/A2/A3 的任何结果都必须与这里冻结的构型、单位、输入、终止条件、闭合判据一致。

## 1 冻结对象与版本

| 项 | 冻结值 | 证据位置 |
|---|---|---|
| RCAIDE 版本 | **RCAIDE-LEADS 1.5.0**（PyPI wheel，1,740,555 B，sha256 `817732f16279357693635851a69fe6472df3e26396c58dba44a1a5aa9aea6ff3`） | `research/boeing737_official/env_off` |
| 模型载体 | 官方涡扇教程 **Boeing 737-800**（`Boeing_737_800_official.py`，1138 行，sha256 `8a0f9db8bd53b11078c72909079666995d5aa26c4bac85c2342a19487769bc26`） | 官网 Sphinx 抽取 |
| 上游教程原始版 | `tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py` @ `ec65e5a9` | 仓库只读，仅作对照 |
| Python | 3.11.15（`env_off/Scripts/python.exe`） | — |
| 发动机 | `turbofan` + `turbofan_2`（双发，官方脚本原样） | vehicle_setup |
| 翼型资源 | `transonic_wing_{inboard,outboard,root,tip}_section_airfoil.txt`（各 1161 B），**要求 cwd = `run/VnV/Vehicles`** | 已验证 |
| 单位制 | SI（`RCAIDE.Framework.Core.Units`）：质量 kg / 长度 m / 时间 s | — |
| 大气 | US_Standard_1976 | base_analysis |
| 行星 | Earth | base_analysis |
| 气动 | `Vortex_Lattice_Method` | base_analysis |
| 构型 | **cruise**（干净构型，无襟翼/缝翼/起落架） | configs_setup |

### 1.1 为什么用官方版而不是 repo 教程版

repo 版与官方版的实测差异（#20 B0 记录，此处引用为冻结依据）：

| 字段 | repo 教程版 | 官方版（本契约采用） |
|---|---|---|
| max_takeoff / takeoff | 79,000 kg | 79,015.8 kg |
| operating_empty | 41,412 lbs = **18,784.2 kg**（明显偏轻） | 62,746.4 kg |
| max_fuel | 70,000 lbs = **31,751 kg**（超实机 20,894 kg） | 20,897.0 kg |
| payload | 0.5 × max_payload = 10,500 kg | 未设（默认 0） |
| 货舱 | 前/后货舱建模 | `cargo=10000 kg`（不进质量链） |
| 任务剖面 | 11 段含地面，cruise 7,370 km | 11 段含地面，cruise 1000 nmi |
| overwrite_reference / update_wing_properties | 否 | **是** |
| weights.aircraft_type | 未设 | `Transport` |

两版 OEW 都不可信：官方 62,746.4 kg 实际约等于 MZFW（62,732 kg）而非 OEW（真实 737-800 OEW ≈ 41,413 kg）；repo 18,784 kg 远低于真值。**本契约采用「指定重量」路径（见 §2），不使用任何一版的 FLOPS 反推 OEW。**
## 2 质量输入路径（A1 的契约前提）

### 2.1 选定路径：指定重量（specified-weight）

契约规定以下开关一律关闭：

```python
weights.overwrite_operating_empty_weight = False   # 禁止用 weight_breakdown.empty.total 覆盖 OEW
weights.run_weights_analysis              = False   # 不跑 FLOPS 重量分析（其结果不作为输入）
weights.update_fuel_mass                  = False   # 禁止用 net_volume*density 覆盖指定燃油
weights.update_max_fuel_mass              = False
geometry.settings.update_max_fuel         = False
```

理由（源码证据，路径前缀 `env_off/Lib/site-packages/RCAIDE/`）：

1. `Library/Mission/Common/Pre_Process/mass_properties.py:179-180`：`if overwrite_operating_empty_weight: operating_empty = weight_breakdown.empty.total` ⇒ 开则 OEW 被 FLOPS 结果替换。
2. `Library/Methods/Powertrain/Sources/Fuel_Tanks/compute_fuel_mass.py:74-76`：`if update_fuel_mass: fuel_tank.fuel.mass_properties.mass = net_volume * density` ⇒ 开则燃油被油箱几何替换。官方脚本给出的 `fuel_tank.internal_volume` 是**幽灵属性**（`Fuel_Tank` 类无此字段；`compute_prismatic_tank_volume` 只认 `lengths/widths/heights.external`，官方全为 0），net_volume 恒 0 ⇒ 燃油被清零。
3. `mass_properties.py:193-194`：`if takeoff is None: takeoff = OEW + payload + fuel` ⇒ **takeoff 显式给定则永不重算**，这是 #20 查出 14,468 kg 质量账缺口的机制根因。
4. `Library/Mission/Common/Initialize/weights.py:99`：第一段初始总质量取 `vehicle.mass_properties.takeoff`（不是自动求和）。

### 2.2 强制质量恒等式

评价器在每次运行前断言：

```
m_start = OEW + payload + fuel_start        （误差 < 1e-6 kg）
ZFW     = OEW + payload                     ≤ MZFW
m_start                                     ≤ MTOW
fuel_start                                  ≤ max_fuel
```

不满足则返回失败码 `INFEASIBLE_MASS`，**不允许通过改 takeoff 硬凑**。

### 2.3 冻结数值（本契约的参考构型）

| 量 | 值 | 来源/依据 |
|---|---|---|
| OEW | **41,413 kg** | 737-800 公开 OEW；与 repo 版 18,784、官方版 62,746 均不同，理由见 §1.1 |
| payload | **17,000 kg** | 170 pax × 100 kg/人（含行李），与官方 number_of_passengers=170 对齐 |
| fuel_start | **15,000 kg** | 500 nmi 中短程的合理载油；受 max_fuel=20,897 kg 约束 |
| m_start | **73,413 kg** | = 41,413 + 17,000 + 15,000；≤ MTOW 79,016 ✓ |
| ZFW | **58,413 kg** | ≤ MZFW 62,731 ✓ |
| max_fuel | 20,897 kg | 737-800 实机（26,020 L × 0.803 kg/L ≈ 20,894） |
| max_payload | 17,000 kg | 契约取值，使 payload 扰动有上界 |

**注意**：OEW 41,413 kg 是公开值，不是从本模型重量分析得出的。所有报告必须写明「OEW 为外部指定，非模型反推」，**不得声称绝对油耗已验证**。
## 3 任务契约

### 3.1 边界定义

- **起点**：已在空中，h₀ = 0 m，TAS₀ = 125 m/s（对应起飞离地后的爬升起点）
- **终点**：仍在空中，h_f = 1,500 m，TAS_f = 145 m/s（进近入口，**不接地**）
- **不含**：起飞滑跑、着陆滑跑、接地、轮胎摩擦、反推（Issue #21 明确排除）
- ⇒ 所有结果只能称「空中任务油耗」，**不能称「包含起降的完整航班油耗」**

### 3.2 参考任务选择

**选定：500 nmi（926 km）级中短程空中任务。**

选择依据：
1. 737-800 的典型运营航段为 1–3 h 国内/区域航线，500 nmi 落在最常见任务区间。
2. 原教程的 7,370 km（repo）与 1000 nmi（官方）是「长航程演示」口径，且 repo 目录名 5000nmi 与脚本内 7,370 km 自相矛盾 ⇒ **不继承**这些未经验证的航程。
3. 500 nmi 使 fuel_start=15,000 kg 有充分余量，避免任务因油量不足被判 infeasible，同时保留足够巡航占比（约 70% 航程在巡航）来考察巡航油耗。
4. 原 1000 nmi 算例保留为**对照算例**（§6），不用于宣称节油。

> 来源：Boeing Next-Generation 737 Airplane Characteristics for Airport Planning（737NG_REV_C.pdf）与 737-800 公开性能资料给出的 payload-range 图，支持 500 nmi 段处于最大业载区间内。

### 3.3 段序（A2 实现目标）

| # | 段类（RCAIDE 1.5.0 实类名） | 参数 | 说明 |
|---|---|---|---|
| 1 | `Climb.Constant_Speed_Constant_Rate` | h 0→3,000 m，TAS 125 m/s，ROC 6 m/s | 初始爬升 |
| 2 | `Climb.Linear_Speed_Constant_Rate` | h 3,000→8,000 m，TAS 125→190 m/s，ROC 6 m/s | 加速爬升 |
| 3 | `Climb.Constant_Mach_Constant_Rate` | h 8,000→10,668 m，Mach 0.785，ROC 4 m/s | 高空爬升 |
| 4 | `Cruise.Constant_Mach_Constant_Altitude` | h 10,668 m，Mach 0.785，distance = 总航程 − 其他段实走航程 | 巡航（外层配平） |
| 5 | `Descent.Linear_Mach_Constant_Rate` | h 10,668→8,000 m，Mach 0.785→0.72，ROD 4 m/s | 下降 |
| 6 | `Descent.Linear_Speed_Constant_Rate` | h 8,000→4,000 m，TAS 200→170 m/s，ROD 5 m/s | 下降减速 |
| 7 | `Descent.Constant_Speed_Constant_Rate` | h 4,000→1,500 m，TAS 145 m/s，ROD 3 m/s | 进近下降 |

**总空中航程约束 = 926 km（500 nmi）**，由 §5 的巡航距离配平迭代满足。

段数按物理需要定为 7 段（不强制官方 11 段）；**不使用 `Ground.Takeoff` / `Ground.Landing`**（Issue #21 明确排除地面段）。

注：RCAIDE 1.5.0 **没有 Descent.Constant_Mach_Constant_Rate 类**（已实测该模块不存在），故第 5 段用 `Descent.Linear_Mach_Constant_Rate`（mach_number_start=None 会自动继承上一段末值，mach_number_end 指定）。

### 3.4 每段统一控制变量（沿用官方脚本写法）

```python
segment.flight_dynamics.force_x = True
segment.flight_dynamics.force_z = True
segment.assigned_control_variables.throttle.active = True
segment.assigned_control_variables.throttle.assigned_propulsors = [['starboard_propulsor','port_propulsor']]
segment.assigned_control_variables.pitch_angle.active = True
segment.analyses.extend(analyses['cruise'])
```

> 注意：必须用 `segment.analyses.extend(...)` 而非 `append(...)`，后者会因 Vehicle 分析容器无 `tag` 属性报 `AttributeError: 'Vehicle' object has no attribute 'tag'` —— 已实测踩坑。

### 3.5 储备油定义

RCAIDE 1.5.0 **没有储备燃油建模**（#20 B3 已核）。契约定义：

- 末端余油 `fuel_end ≥ reserve`，其中 `reserve = 30 min × 巡航段平均燃油流率`
- 巡航段流率取本次运行实测值，不预设；若 `fuel_end < reserve` ⇒ 运行判 **INFEASIBLE_FUEL**
- 该定义写入结果 JSON 的 `constraints.reserve_kg / constraints.fuel_end_kg / constraints.reserve_margin_kg`

### 3.6 环境与包线

| 项 | 值 |
|---|---|
| 大气 | ISA（US_Standard_1976），无风、无温度偏差 |
| 巡航高度 | 10,668 m (35,000 ft) |
| 巡航 Mach | 0.785 |
| 最大 Mach | 0.82 |
| 最小 TAS（空中） | 100 m/s（防失速代理判据） |
| 最大高度 | 12,000 m |
## 4 评价器合同（A2/A3 实现依据）

### 4.1 输入

```json
{
  "oew_kg": 41413.0,
  "payload_kg": 17000.0,
  "fuel_start_kg": 15000.0,
  "total_air_range_km": 926.0,
  "cruise_altitude_m": 10668.0,
  "cruise_mach": 0.785,
  "climb_rate_1_ms": 6.0,
  "climb_rate_2_ms": 6.0,
  "climb_rate_3_ms": 4.0,
  "descent_rate_1_ms": 4.0,
  "descent_rate_2_ms": 5.0,
  "descent_rate_3_ms": 3.0,
  "start_altitude_m": 0.0,
  "start_tas_ms": 125.0,
  "end_altitude_m": 1500.0,
  "end_tas_ms": 145.0,
  "reserve_minutes": 30.0
}
```

### 4.2 输出

```json
{
  "status": "valid | infeasible | failed",
  "failure_codes": [],
  "fuel_burn_kg": 0.0,
  "fuel_burn_integral_kg": 0.0,
  "mass_closure_kg": 0.0,
  "range_total_km": 0.0,
  "time_total_s": 0.0,
  "segments": [ { "tag": "...", "t": [], "altitude_m": [], "tas_ms": [], "mach": [],
                  "range_km": [], "mass_kg": [], "cum_fuel_kg": [],
                  "thrust_N": [], "drag_N": [], "lift_N": [], "throttle": [],
                  "residual_force_x": [], "converged": true } ],
  "constraints": { "reserve_kg": 0.0, "fuel_end_kg": 0.0, "reserve_margin_kg": 0.0, "max_mach": 0.0 },
  "checks": { "mass_closure": true, "fuel_closure": true, "range_closure": true,
              "continuity": true, "convergence": true, "physical": true },
  "timing": { "wall_s": 0.0, "n_solver_calls": 0 }
}
```

### 4.3 成功/失败码

| 码 | 触发条件 |
|---|---|
| `OK` | 全部检查通过 |
| `INFEASIBLE_MASS` | m_start ≠ OEW+payload+fuel_start（>1e-6）或超 MTOW/MZFW/油容量 |
| `INFEASIBLE_FUEL` | fuel_end < reserve 或 fuel_end < 0 |
| `INFEASIBLE_RANGE` | 巡航配平迭代 20 次未收敛到 926 km（±0.5%） |
| `FAIL_CONVERGENCE` | 任一 required 段 converged=False |
| `FAIL_PHYSICAL` | 非有限值 / N<0 / 速度非物理 / 超包线（见 §4.4） |
| `FAIL_CONTINUITY` | 段间 Δt/Δm/Δrange/Δh/Δv 超容差（见 §4.5） |
| `FAIL_EXCEPTION` | 求解器抛异常（记录 traceback 摘要） |

### 4.4 物理可行性判据

任一触发即 `FAIL_PHYSICAL`：

1. 任一段任一网格点出现 NaN / Inf
2. 法向力 N < 0（#20 B2 查到地面段 ground_forces 无钳位缺陷；空中段同样检查）
3. TAS < 100 m/s（空中段，防失速代理）
4. Mach > 0.82
5. 高度 < 0 或 > 12,000 m
6. 推力 < 0（空中段不允许负推力）
7. 油门指令超出 [0, 1]
8. 燃油累积单调不减

### 4.5 闭合与容差

| 检查 | 判据 | 容差 |
|---|---|---|
| 质量闭合 | abs(Δm_field − ∫(−mdot)dt) | < 1e-6 × m_start 或 < 0.01 kg |
| 燃油闭合 | Σ(逐段质量差) 与 Σ∫(质量流率) | 相对 1e-3 |
| 航程闭合 | 各段实走航程之和 vs 926 km | ±0.5% |
| 段间时间连续 | Δt | ≤ 1e-9 s |
| 段间质量连续 | Δm | ≤ 1e-6 kg |
| 段间航程连续 | Δrange | ≤ 1e-6 m |
| 段间高度连续 | Δh | ≤ 1e-6 m |
| 段间速度连续 | Δv | ≤ 1e-6 m/s（除显式加速段设计点） |
| 收敛 | 所有段 converged == True | 布尔 |
| 确定性 | 同一输入两次整跑 | max abs Δ < 1e-9 |

**燃油积分口径（#20 B3 勘误结论，必须遵守）**：

- `conditions.energy.fuel_consumption` 是**累积油耗**，不是瞬时流量（源码 `Library/Mission/Common/Update/thrust.py`：其值为 `np.dot(I, mass_rate)`，I 为积分矩阵）。
- 独立积分必须用 `conditions.weights.vehicle.mass_rate` 对 `conditions.frames.inertial.time` 做 trapezoid。
- **禁止对 fuel_consumption 二次积分**。

## 5 巡航距离配平迭代（外层）

1. 先跑 6 个非巡航段（或用上一轮巡航距离作初值），得到其航程和 `R_non_cruise`
2. 巡航距离 = 926 − `R_non_cruise`
3. 整跑；若 |ΣR − 926| / 926 > 0.5%，用新 `R_non_cruise` 重算，最多 20 次
4. 记录每轮内外层迭代次数、容差、耗时、每次成本（写入 `timing`）

**严禁**通过缩短航程/降低载荷/放宽终点要求来「优化」油耗。

## 6 对照算例（不用于宣称节油）

| 算例 | 航程 | 用途 |
|---|---|---|
| A-ref-500nmi | 926 km | **主契约算例** |
| A-ref-1000nmi | 1,852 km | 对照，验证长航程下模型行为 |
| A-ref-official-11seg | 官方 11 段原样（含地面） | 只读历史对照，**不参与 A 验收** |
## 7 repo / official 差异清单（A0 交付要求）

| # | 项 | repo 教程版 | 官方版 | 本契约处理 |
|---|---|---|---|---|
| D-A1 | max_takeoff | 79,000 kg | 79,015.8 kg | 采用 79,016 kg 上限 |
| D-A2 | operating_empty | 18,784.2 kg | 62,746.4 kg | **两者都不用**，外部指定 41,413 kg |
| D-A3 | max_fuel | 31,751 kg | 20,897 kg | 采用 20,897 kg |
| D-A4 | payload | 10,500 kg | 0（默认） | 指定 17,000 kg |
| D-A5 | 货舱建模 | 前/后货舱 | cargo=10000（死参数） | 不建模，payload 显式包含 |
| D-A6 | geometry 设置 | 无 overwrite_reference | overwrite_reference=True, update_wing_properties=True | 采用官方设置 |
| D-A7 | aircraft_type | 未设 | Transport | 采用官方 |
| D-A8 | 任务段数 | 11（含地面） | 11（含地面） | **改 7 段空中剖面** |
| D-A9 | cruise 距离 | 7,370 km | 1,000 nmi | **改 926 km** |
| D-A10 | 质量链开关 | 默认 True/True | 默认 True/True | **显式关掉两个覆盖** |
| D-A11 | 油箱几何 | Fuel_Tank 无尺寸 | Fuel_Tank 无尺寸（internal_volume 是幽灵属性） | 指定 fuel.mass，不用 net_volume |
| D-A12 | Descent Mach 段 | — | 无 Constant_Mach_Constant_Rate 类 | 用 Linear_Mach_Constant_Rate 替代 |
| D-A13 | 分析容器 append | append() | append() | **改 extend()**（append 会 AttributeError） |

## 8 误差容差与「可用性」裁决标准（A3 用）

| 裁决 | 条件 |
|---|---|
| **可用** | 全部 7 段收敛且过物理检查；质量/燃油/航程三链闭合；初末速度高度一致；≥2 次整跑满足确定性容差；6 项扰动全部有效 |
| **有条件可用** | 上述全部满足，但存在 1 项已记录的口径限制（OEW 外部指定 / 无储备油建模 / 无真实油耗外部校核） |
| **暂不可用** | 任一：段不收敛 / 物理检查失败 / 某链不闭合 / 扰动无效 |

**未通过明确阻塞，不硬签 GO。**

## 9 本契约的已知边界（必须写进最终报告）

1. **OEW 41,413 kg 是外部指定值**，不是本模型重量分析结果 ⇒ 绝对油耗只能作同构型下的相对比较，不得声称已与真实 737-800 绝对油耗对齐。
2. **RCAIDE 1.5.0 无储备燃油建模**，reserve 是本契约的外部定义（30 min 巡航流率）。
3. **无风、无温度偏差**，实际航线油耗会有偏差。
4. **气动为 VLM**，跨声速阻力预测精度有限（巡航 M0.785 已接近 VLM 适用上界）。
5. **不建模**：客舱增压引气、防冰引气、APU、滑油、发动机衰减。
6. 外部校核只能给**量级区间**（公开资料巡航油耗约 2.2–2.6 t/h），不能当精确基准。

## 10 后续工作包与本契约的接口

| 工作包 | 输入 | 输出 | 依赖 |
|---|---|---|---|
| A1 | §1 构型 + §2 质量路径 | 质量/油箱/推进链生效值审计 + 修复后的单段可跑通 | 本契约 |
| A2 | §3 段序 + §4 合同 | 7 段评价器 + 逐段轨迹 + 闭合检查 | A1 |
| A3 | §4 合同 + §8 验收 | 扰动矩阵 + 回归测试 + 8 类图 + 裁决 | A2 |
