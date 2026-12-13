# G4/G5 剩余项字段可用性审计（Issue #23 §4/§5/§6）

> 由 `_fieldprobe.py` 在 x0 @ D01 上实跑一次 Mission 后采集，未手工转录。

## 0 结论

| 剩余要求 | 字段是否可用 | 状态 |
|---|---|---|
| G4 CG 随燃油消耗迁移 | ✅ `weights.vehicle.global_center_of_gravity`（**首轮探针用错字段名**）| **可修复** |
| G4 质量链用更新后 OEW | ✅ 已验证一致 | **PASS** |
| G5 俯仰力矩/配平残差 | ⚠️ `static_stability.coefficients.M` 存在但**非零**；升降舵导数 `CM_delta_e` 可用 | **可配平** |
| G5 升力/垂向力残差 | ✅ `residuals.force_x` / `force_z` 存在 | 可实现 |
| G5 逐发动机字段 | ✅ 已实现 | **PASS** |
| G5 CL/CLmax 失速裕度 | ✅ 已实现 | **PASS** |

## 1 G4 质量链：已验证一致

| 项 | 值 |
|---|---:|
| `mass_properties.operating_empty` | 41,413.0 kg |
| `mass_properties.payload` | 17,000.0 kg |
| `mass_properties.fuel` | 15,000.0 kg |
| `mass_properties.takeoff` | 73,413.0 kg |
| 第一段起始质量（求解器实际值） | **73,413.000 kg** |
| OEW + payload + fuel | 73,413.000 kg |
| **一致** | **True** |

**结论**：FLOPS 翼重驱动的 OEW 已正确进入 Mission 初始质量。

## 2 G4 CG 迁移：首轮结论错误，字段实为 `global_center_of_gravity`

**本节结论已于 2026-12-13 复核推翻，详见 `reports/R2_fix_decisions.md`。**

首轮探针用错字段名。实际字段名是 `global_center_of_gravity`。

### 2.0 原报告内容（保留记录）

实测 7 段全部失败：

```
climb_1     CG FAIL 'Conditions' object has no attribute 'center_of_gravity'
climb_2     CG FAIL 'Conditions' object has no attribute 'center_of_gravity'
...（7 段全部）
```

`conditions.weights.vehicle` 下只有 `mass` 与 `mass_rate`，
**没有 `center_of_gravity` 与 `moments_of_inertia`**。

车辆级 `mass_properties.center_of_gravity = [[21, 0, 0]]` 是静态输入值，
不随燃油消耗更新。

**影响**：Issue #23 §5 要求「将油箱容积、最大燃油质量、燃油消耗/重心变化、翼型厚度和几何变化绑定到同一构型 fingerprint」
与 §4「更新 OEW、ZFW、起飞质量、CG、质量惯量、配平」中的 CG 与质量惯量部分，
**在当前 RCAIDE 1.5.0 下无法实现**。

可选替代方案（需 Lead 决策）：

| 方案 | 做法 | 代价 |
|---|---|---|
| A 自行追踪 | 用油箱 CG（`wing_tank` 已算出初始 CG）与逐点剩余燃油质量做加权插值 | 需自己实现 CG 合成，RCAIDE 不消费该值 |
| B 限制声明 | 明确标注「CG 约束未纳入评价」，G4 降级为 PARTIAL | 合规但功能缺失 |

**本轮不擅自选择。** 按 Issue #23 §5「若容量不足，按不可行处理，不可静默增加容量」，
这里应如实登记 BLOCKED。

## 3 G5 俯仰力矩：可配平（导数可用）

**本节结论已于 2026-12-13 复核修正，详见 `reports/R2_fix_decisions.md`。**

升降舵导数 `CM_delta_e`（−2.33 ~ −2.91）可用，配平偏角 +2.78 ~ +3.66 deg，在合理范围内。
但配平阻力导数 `Cdrag_delta_e` 可疑（配平阻力占总阻力 27%–71%），需先验证。

### 3.0 原报告内容（保留记录）

### 3.1 实测值

| 段 | Cm 范围 | wind moment_y 范围 (N·m) |
|---|---|---|
| climb_1 | +0.10168 .. +0.12350 | +4.134e+05 .. +6.766e+05 |
| climb_2 | +0.10146 .. +0.14893 | +4.126e+05 .. +8.091e+05 |
| climb_3 | +0.14890 .. +0.18537 | +8.089e+05 .. +1.039e+06 |
| cruise | +0.18527 .. +0.18636 | +1.039e+06 .. +1.045e+06 |
| descent_1 | +0.16048 .. +0.18633 | +9.660e+05 .. +1.045e+06 |
| descent_2 | +0.15111 .. +0.16048 | +9.660e+05 .. +1.024e+06 |
| descent_3 | +0.14024 .. +0.15110 | +8.930e+05 .. +1.024e+06 |

**配平状态下 Cm 应接近 0。实测 Cm ≈ +0.10 ~ +0.19，俯仰力矩 1.0e6 N·m 量级，飞机未配平。**

### 3.2 根因

`g2_evaluator.py:mk_seg()` 的求解设置：

```python
sg.flight_dynamics.force_x = True
sg.flight_dynamics.force_z = True
sg.assigned_control_variables.pitch_angle.active = True
sg.assigned_control_variables.throttle.active = True
```

**只求解 x/z 方向力平衡，俯仰角由 `force_z` 平衡唯一确定，力矩平衡方程未进入求解。**

这是 RCAIDE 空中段的固有设计（`Residuals` 只有 `force_x` / `force_z`，无 `moment_y`）：

```
climb_1     residual keys = ['tag', 'network', 'force_x', 'force_z']
（7 段全部相同）
```

### 3.3 影响

Issue #23 §6.2 要求「增加真实 CL/CLmax 失速裕度、升力/垂向力残差、**纵向俯仰力矩/配平残差**」。

**当前实现无法满足配平残差要求**，且这不是「未检查」而是「确实不平衡」：

| 段 | Cm 最小值 | 配平判据 | 结论 |
|---|---:|---|---|
| climb_1 | +0.10168 | \|Cm\| < 0.01 | FAIL |
| cruise | +0.18527 | \|Cm\| < 0.01 | FAIL |
| descent_3 | +0.14024 | \|Cm\| < 0.01 | FAIL |

全部 7 段均超出常规配平容差 1~2 个数量级。

### 3.4 可选方案（需 Lead 决策）

| 方案 | 做法 | 代价 |
|---|---|---|
| A 启用稳定性分析 | 配置 `analyses.stability`（当前为 `None`）并求解力矩平衡 | 需重写 segment 求解设置，可能改变收敛性；每点成本上升 |
| B 限制声明 | 明确标注「力矩配平未求解，评价器仅保证力平衡」，G5 降级为 PARTIAL | 合规但物理链不完整 |
| C 尾部配平修正 | 按 Cm 反算所需平尾配平力，计入 trim drag | 需额外标定 |

**本轮不擅自选择。** 启用稳定性分析属于 Issue #23 §1.2「冻结完整任务契约」的范畴。

## 4 G5 力残差：字段可用

`state.residuals` 键为 `['tag', 'network', 'force_x', 'force_z']`。

**注意**：这四个键中 `tag` 与 `network` 是字符串，`force_x` / `force_z` 才是数值数组。
当前 `_fieldprobe` 的批量遍历因字符串报错，但逐字段读取可行。

**结论**：升力/垂向力残差检查可实现（`force_x` / `force_z` 已有），
但**力矩残差不存在**，印证 §3.2。

## 5 门禁状态更新（已复核修正）

| Gate | 原状态 | 更新后 | 原因 |
|---|---|---|---|
| G4 燃油/CG | PARTIAL | **可修复** | CG 字段存在；需决策质量口径（见 R2 §1.5）|
| G5 Mission | PARTIAL | **可配平** | 升降舵导数可用；配平阻力导数待验证；下降段未修 |

## 6 未做

| 项 | 状态 |
|---|---|
| CG 迁移实现 | **BLOCKED**，等 Lead 决策方案 A/B |
| 力矩平衡求解 | **BLOCKED**，等 Lead 决策方案 A/B/C |
| idle 模型标定 | 未做 |
| 下降段重定义 | 未做，见 `reports/G5_descent_diagnosis.md` |