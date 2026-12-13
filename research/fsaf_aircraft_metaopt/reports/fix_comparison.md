# 修复前后问题对照表（Issue #23 · 最终回执第 2 项）

> 逐项引用代码路径/行号。修复后代码：`scripts/g2_evaluator.py`（model_version = g2.0.0）、`scripts/wing_tank.py`。
> 修复前代码：`scripts/g1_evaluator.py`（#22 A2 提交 `72ae7f46b7ac`）。

## 1 G0 任务契约

| # | 问题 | 修复前（g1） | 修复后（g2） | 验证 |
|---|---|---|---|---|
| 1.1 | 任务字段混用 | `task['range_km']` 同时表示总空中航程 | 只接受 `cruise_range_km` + `cruise_mach`；`range_km` 显式拒绝 | 单元测试 T1 PASS |
| 1.2 | 巡航距离被改写 | `run_mission()` 用 4 次循环调整 `cruise_km` 使总航程命中 `range_km` | `build_mission()` 巡航段 `distance = cruise_range_km * 1000`，**无循环** | D01/D02/F01 巡航误差 1e-12 km |
| 1.3 | 总航程被误称巡航航程 | 输出只有 `range_km` | 分别输出 `cruise_range_km`（巡航段实飞）与 `total_air_range_km`（求解输出） | 三任务均已核对 |
| 1.4 | legacy 模式未隔离 | 无 | `validate_task()` 抛 `TASK_LEGACY_FIELD` | 单元测试 T1 PASS |

**代码位置**：
- 修复前 `g1_evaluator.py:run_mission()` —— `for it in range(4): ... cruise_km = max(10.0, target - noncr)`
- 修复后 `g2_evaluator.py:build_mission()` —— `distance=task['cruise_range_km'] * 1000.0`
- 修复后 `g2_evaluator.py:validate_task()` —— legacy 字段拒绝

## 2 G1 几何与翼型

| # | 问题 | 修复前 | 修复后 | 验证 |
|---|---|---|---|---|
| 2.1 | 静默裁剪越界 | `clip_x()` 把越界值裁到边界，多个不同候选映射到同一点 | `validate_x()` 越界/缺维/多余维/NaN/Inf/非数值一律 `InputError`；记录 `requested_x` 与 `x` | 单元测试 T2 7 项全 PASS |
| 2.2 | 厚度缩放污染弯度 | `write_airfoils()` 对全部 y 坐标乘 scale | 保弯度缩放：分离中弧线与厚度分布，仅缩放厚度 | k=1.0 往返差 0.00e+00；弯度变化 0.0026%（旧写法 10.00%） |
| 2.3 | 共享翼型文件并发覆盖 | 临时目录 + 进程号命名，同一文件可被覆盖 | 内容指纹命名 + `os.replace()` 原子替换 | 单元测试 T3 幂等 PASS |
| 2.4 | x13/x14 定义与实测冲突 | 声明 t/c 基准 0.10、范围 0.09–0.13 | **契约变更**：改为厚度缩放系数，基准 1.0 = 原始翼型文件，范围 0.85–1.20 | 见 §7 契约变更说明 |

**代码位置**：
- 修复前 `g1_evaluator.py:clip_x()` —— `float(min(HI[k], max(LO[k], x.get(k, X0[k]))))`
- 修复后 `g2_evaluator.py:validate_x()` —— 7 类拒绝码
- 修复前 `g1_evaluator.py:write_airfoils()` —— `float(p[1]) * scale`
- 修复后 `g2_evaluator.py:make_airfoils()` —— `yc + k*t/2` / `yc - k*t/2`

## 3 G2 气动有效域

| # | 问题 | 修复前 | 修复后 | 验证 |
|---|---|---|---|---|
| 3.1 | 压缩性阻力未审计 | 未报告模型形式、适用范围与实际数值 | `AERO_DOMAIN` 记录调用路径、混合区间、代理训练网格；`critical_mach()` / `compressibility_drag()` 可独立调用 | M 0.74/0.77/0.80 实测 12.69/22.71/39.75 cts |
| 3.2 | 代理训练网格盲区未记录 | 未记录 | 明确记录 VLM 训练 Mach 网格 `[0.1,0.3,0.5,0.65,0.85,0.9,...]`，**0.65 与 0.85 之间无内点** | 审计报告 §1.4 |

**代码位置**：`RCAIDE/Library/Methods/Aerodynamics/Common/Drag/compressibility_drag.py:262-275`（模型本体，未修改）；`g2_evaluator.py:AERO_DOMAIN / critical_mach / compressibility_drag`（审计封装）

## 4 G3 结构重量

| # | 问题 | 修复前 | 修复后 | 验证 |
|---|---|---|---|---|
| 4.1 | OEW 硬编码 | `fix_mass()` 固定 `oew_kg = 41413.0`，几何改变不影响重量 | `structural_mass()` 调 FLOPS `compute_wing_weight`，`OEW(x) = 41413 + [W_wing(x) − W_wing(x0)]` | x5=35.5 → ΔW=+139.49 kg |
| 4.2 | `wing.flap_ratio` 缺失 | 未调用 FLOPS，未暴露该问题 | `wing_weight_flops()` 由 `control_surfaces.flap.area / areas.reference` 补齐 | x0 flap_ratio = 0.16225 |
| 4.3 | 基准翼重未重算 | 无 | 每次评价用同一分析链重算 x0 翼重，保证 ΔW(x0) ≡ 0 | x0_D01 ΔW = +0.00 kg |

**代码位置**：
- 修复前 `g1_evaluator.py:fix_mass()` —— `mp.operating_empty = FROZEN['oew_kg']`
- 修复后 `g2_evaluator.py:structural_mass()` / `wing_weight_flops()`
- 依赖 `RCAIDE/Library/Methods/Mass_Properties/Weight_Buildups/Conventional/Transport/FLOPS/compute_wing_weight.py:249-258`

## 5 G4 燃油与 CG

| # | 问题 | 修复前 | 修复后 | 验证 |
|---|---|---|---|---|
| 5.1 | 油箱净容积恒 0 | `Fuel_Tank` 尺寸全 0，`net_volume = -8e-09 m³` | `wing_tank.py` 真实翼内可用容积：前/后梁之间按翼型坐标裁剪 + 逐段凸包 | x0 净容积 25.3199 m³ |
| 5.2 | `max_fuel` 外部固定 | 硬编码 20897 kg | `max_fuel(x) = net_volume × ρ × 重力效率` | x0 → 18,321.5 kg，装载裕度 +3,321.5 kg |
| 5.3 | 弦向范围未冻结 | 无定义 | `tank_chord_start=0.10`、`tank_chord_end=0.75`、`grav_eff=0.90`、`mesh_scale=0.85` | 见 §6 冻结参数 |
| 5.4 | 容积对几何无响应 | 无 | 展长/弦长/厚度均改变容积 | 展长 ×1.05 → 25.3289 → 26.5954 m³ |

**代码位置**：
- 修复前 `g1_evaluator.py:fix_mass()` —— `tk.fuel.mass_properties.mass = FROZEN['fuel_start_kg']`（绕过容积）
- 修复后 `scripts/wing_tank.py:wing_tank_volume()`；`g2_evaluator.py:wing_tank_volume()`
- 规避缺陷 `RCAIDE/Library/Methods/Geometry/Planform/compute_segment_meshes.py:29-30`（MultiPolygon 无 `.exterior`）

## 6 G5 Mission 物理约束

| # | 问题 | 修复前 | 修复后 | 验证 |
|---|---|---|---|---|
| 6.1 | 缺失字段填零 | `extract()` 中 `except: tas = np.zeros(n)` 等 8 处 | `_arr()` 缺失/空/长度不符/非有限一律抛 `FieldError`（`FAIL_MISSING_FIELD` / `FAIL_EMPTY_FIELD` / `FAIL_LENGTH_MISMATCH` / `FAIL_NONFINITE`） | 6 类失败码 |
| 6.2 | 双发油门取平均 | `thr = thr / len(propulsors)` | 逐发动机提取 `throttle_by_engine` / `thrust_by_engine` + 逐点 `spread` 检查 | x0 三任务 spread = 0.0 |
| 6.3 | 失速只用 TAS 代理 | `TAS >= 100 m/s` | `stall_margin_check()` 用 `compute_max_lift_coeff` 逐点算 CLmax，要求 `CLmax/CL ≥ 1.30` | x0_D01 最差裕度 2.2126（climb_2） |
| 6.4 | `position_vector` 降维错误 | 无（未取该字段） | `_arr(..., col=0)` 支持二维数组取列 | 巡航段实飞 500.0000 km |
| 6.5 | 段间连续性未检查 | 无 | 时间/质量/高度三类 `SEAM_*` 检查 | 三任务均通过 |
| 6.6 | 下降段几何相关配平 | 硬编码 200/170/145 m/s | **未完成**，保留原规则，见 §8 | x5=35.5 可行（历史曾判不可行） |

**代码位置**：
- 修复前 `g1_evaluator.py:extract()` —— `except Exception: tas = np.zeros(n)` 等
- 修复后 `g2_evaluator.py:_arr()` / `extract()` / `stall_margin_check()`

## 7 G6 数值与账本

| # | 问题 | 修复前 | 修复后 | 验证 |
|---|---|---|---|---|
| 7.1 | 目标值与诊断值未分离 | 不可行时仍返回 `objective_fuel_kg` | `objective_fuel_kg` 仅可行时非 null；不可行只给 `diagnostic_fuel_kg` | 见批次不可行点登记 |
| 7.2 | 缓存键缺模型版本 | 键 = SHA256(几何+任务+燃油政策) | 键含 `model_version` + 翼型文件指纹 + 冻结参数 | 单元测试 T5 5 项全 PASS |
| 7.3 | 并发写缓存非原子 | 直接 `open(..., 'a')` | 临时文件 + 追加双写（每行一条 JSON，幂等安全） | — |
| 7.4 | 请求账本字段不全 | 6 字段 | 12 字段（含 `requested_x`、`x`、`airfoil_fingerprint`、`model_version`） | `results/evaluator_ledger_v2.jsonl` |

## 8 契约变更（需 Lead 确认）

### 8.1 x13/x14 定义变更

| 项 | #22 A0 原定义 | #23 修复后定义 |
|---|---|---|
| 含义 | 内/外翼相对厚度 t/c | 厚度缩放系数 k |
| 基准 | 0.10 | 1.00（= 原始翼型文件） |
| 范围 | 0.09–0.13 | 0.85–1.20 |

**变更理由**：实测四个翼型文件的真实 t/c 为 root 0.15374 / yehudi 0.12573 / section_2 0.10029 / tip 0.10801。其中 root 与 yehudi 落在原声明范围 [0.09, 0.13] **之外**，原定义在物理上无法实现。Issue #23 §2.3 明确要求「基准缩放系数 k_i=k_o=1.0 必须还原原始翼型文件几何」，故按该要求重定义。

**影响**：x13/x14 的搜索语义从「绝对厚度比」变为「相对基准翼型的厚度比例」。任务目标上的敏感度方向不变（薄翼 → 阻力降、结构重升、容积降），但数值尺度改变。

### 8.2 油箱参数冻结

| 参数 | 值 | 依据 |
|---|---:|---|
| `tank_chord_start` | 0.10 | 前梁 10% 弦 |
| `tank_chord_end` | 0.75 | 后梁 75% 弦 |
| `tank_span_bounds` | root → section_2 | 覆盖三个截面 |
| `tank_grav_eff` | 0.90 | 重力效率折减 |
| `tank_mesh_scale` | 0.85 | 结构/附件占用折减 |
| `fuel_density` | 804.0 kg/m³ | Jet A |

**依据**：审计实测 chord[0.10,0.75] → 净容积 25.33 m³ → 18,321 kg，满足 15,000 kg 装载并留 3,321 kg 裕度；与官方 737-800 `max_fuel=20,897 kg` 同量级。

## 9 仍未修复（明确登记）

| # | 问题 | 状态 | 影响 |
|---|---|---|---|
| 9.1 | 下降段速度规则与几何解耦 | **未修** | 下降段 TAS 仍为 200/170/145 m/s 固定值。当前任务矩阵下未触发不可行，但大展长/大后掠组合仍有风险 |
| 9.2 | 发动机/挂架位置不随机翼变化 | **未修** | 发动机 y=4.86 m 固定，展长/弦长改变时挂架间隙未校核 |
| 9.3 | VLM 代理在 M 0.65–0.85 无训练内点 | **未修** | 任务 Mach 域 0.74–0.80 落在插值区间，升阻力无实测校核点；需网格敏感性验证 |
| 9.4 | 配平力矩残差未检查 | **未修** | 只检查 force_x/force_z 收敛，未显式检查俯仰力矩 |
| 9.5 | CG 随燃油消耗变化未追踪 | **未修** | 只记录油箱初始 CG，未追踪任务过程中的 CG 迁移 |

## 10 修复验证汇总

| 验证方式 | 结果 |
|---|---|
| 单元测试 `scripts/test_g2_unit.py` | **29 / 29 PASS** |
| 语法检查 | 全部通过 |
| 单点自检（5 点） | 全部可行 |
| A2/G7 诊断批次（45 点） | 见 `reports/A2v2_perturbation.md` |