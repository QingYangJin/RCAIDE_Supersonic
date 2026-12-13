# Issue #23 修复方案确认与新增诊断（Lead 指示第 2/3 项）

> 由 `_cg2.py` / `_cg3.py` / `_cg4.py` / `_trim.py` / `_trimcalc.py` 实测，未手工转录。

## 0 结论摘要

| 指示 | 我的原结论 | 复核结果 |
|---|---|---|
| 2. 重新检查 CG | 「字段不存在，BLOCKED」 | **错误。字段存在，名为 `global_center_of_gravity`；打开开关并让 FLOPS 填充组件质量后可用** |
| 3. 平尾配平 | 「需启用 stability 或平尾配平修正」 | **升降舵导数已可用**，配平偏角 +2.78~+3.66°，量级合理；但**配平阻力导数可疑**（见 §3.3）|

---

## 1 CG：我的原结论是错的

### 1.1 字段名错误

首轮探针用 `conditions.weights.vehicle.center_of_gravity`，实际字段名是：

```python
conditions.weights.vehicle.global_center_of_gravity   # shape (N, 3)
conditions.weights.components.global_center_of_gravity[tag]
conditions.weights.components.mass[tag]
conditions.weights.components.symmetry_flag[tag]
```

来源：`RCAIDE/Library/Methods/Mass_Properties/Center_of_Gravity/update_center_of_gravity.py:86-91`

```python
CG   = conditions.weights.components.global_center_of_gravity[item]
Mass_tot += conditions.weights.components.mass[item]
Mom_tot  += CG*sym * mass
state.conditions.weights.vehicle.global_center_of_gravity = Mom_tot / Mass_tot
```

### 1.2 开关

由 `weights.settings.run_center_of_gravity_analysis` 控制，**默认 False**。

### 1.3 打开开关后仍为 nan 的真正根因

**不是 CG 功能缺失，是组件质量全为 0。**

| 组件 | 质量（`run_weights_analysis=False`）| 质量（`=True`）|
|---|---:|---:|
| main_wing | 0.00 | 4,717.22 kg |
| horizontal_stabilizer | 0.00 | 988.39 kg |
| vertical_stabilizer | 0.00 | 517.40 kg |
| fuselage | 0.00 | 7,304.87 kg |
| main_gear | 0.00 | 2,576.57 kg |
| nose_gear | 0.00 | 322.36 kg |
| fuel_tank_fuel | 15,000.00 | 15,000.00 |
| **组件合计** | 15,000.00 | **16,426.79 kg** |

`update_center_of_gravity` 按质量加权求和。全部结构组件质量为 0 时，
只有燃油一项有质量，理论上 CG 应等于油箱 CG；但实测为 nan：

```
cabin  mass=0.00  CG=[[nan, 0, nan]]
```

**cabin 的 CG 是 nan**，0 质量 × nan = nan，污染整车求和。

### 1.4 修复路径（已验证可行）

打开 `run_weights_analysis=True` 让 FLOPS 填充组件质量后，CG 链路正常：

| 段 | 质量 kg | CG 起 → 止 (x) | Δx | Iyy |
|---|---|---|---:|---:|
| climb_1 | 73,413.0 → 72,857.9 | 15.1300 → 15.1453 | +0.01531 | 3.7159e6 |
| climb_2 | 72,857.9 → 71,815.2 | 15.1453 → 15.1749 | +0.02961 | 3.7153e6 |
| climb_3 | 71,815.2 → 71,321.7 | 15.1749 → 15.1894 | +0.01441 | 3.7140e6 |
| cruise | 71,321.7 → 69,871.4 | 15.1894 → 15.2333 | +0.04395 | 3.7134e6 |
| descent_1 | 69,871.4 → 69,842.5 | 15.2333 → 15.2342 | +0.00090 | 3.7113e6 |
| descent_2 | 69,842.5 → 69,820.3 | 15.2342 → 15.2349 | +0.00069 | 3.7113e6 |
| descent_3 | 69,820.3 → 69,761.3 | 15.2349 → 15.2367 | +0.00184 | 3.7112e6 |

**CG 全程前移 +0.1067 m**（燃油消耗使重心前移），转动惯量同步下降。物理合理。

### 1.5 副作用：FLOPS OEW 与外部指定 OEW 不一致

| 项 | 值 |
|---|---:|
| 外部指定 OEW（#21 契约）| 41,413.00 kg |
| FLOPS 组件合计 | 16,426.79 kg |
| FLOPS `weight_breakdown.empty.total` | 37,785.15 kg |
| 差 | −24,986.21 kg（组件）/ −3,627.85 kg（breakdown）|

组件合计 16,426.79 kg 与 breakdown 37,785.15 kg 也不一致，
说明 FLOPS 把部分质量记在 breakdown 但未分配到组件。

**这需要决策**：

| 方案 | 做法 | 代价 |
|---|---|---|
| A 缩放 FLOPS 组件质量 | 按 41,413/16,426.79 = 2.521 缩放全部组件质量，保持 CG 位置 | CG 位置失真（缩放不改变位置，只改质量分布比例 → 实际不改变 CG）|
| B 只补 CG 不改 OEW | 用 FLOPS 组件质量算 CG，但 OEW 仍用 41,413 kg | CG 对应的质量分布与实际 OEW 不自洽 |
| C 接受 FLOPS OEW | 用 37,785.15 kg 作为 OEW | 与 #21 契约冲突，需重新校准全部基准 |

**本轮不擅自选择。** 缩放方案 A 需验证：按比例缩放不改变 CG 位置，但会改变转动惯量。

---

## 2 平尾配平：导数已可用

### 2.1 升降舵对象

| 项 | 值 |
|---|---|
| 平尾 tag | `horizontal_stabilizer` |
| 平尾 S_ref | 41.0207 m² |
| 平尾展长 | 14.4000 m |
| 平尾 origin | (33.02, 0, 1.466) |
| 升降舵 span | 0.09 – 0.92（面积 10.163 m²）|
| 升降舵 chord_fraction | 0.3 |
| 升降舵 deflection | 0.0（当前未配平）|

### 2.2 VLM 状态

| 项 | 值 |
|---|---|
| `aerodynamics.elevator_flag` | **False** |
| `training.elevator_deflection` | [10.0, 5.0] deg |
| `stability_derivatives.CM_delta_e` | None（配置层）|
| 求解后 `conditions.static_stability.derivatives.CM_delta_e` | **可用**（−2.33 ~ −2.91）|

**注意**：`elevator_flag=False` 但导数仍可用，说明 surrogate 训练时已包含升降舵
（`train_VLM_surrogates.py:90-94` 会遍历 control_surfaces 并置 flag），
求解后 `evaluate_VLM.py:203-222` 的分支未进入，但导数已写入 conditions。

**这意味着当前 Cm 中不含升降舵贡献**（`elevator.deflection=0`），所以 Cm ≈ +0.10~+0.19。

### 2.3 配平偏角核算

$\delta_e = -C_{m,0} / C_{m_{\delta_e}}$

| 段 | Cm | CM_delta_e | δ_e (rad) | δ_e (deg) |
|---|---:|---:|---:|---:|
| climb_1 | +0.11303 | −2.331807 | +0.04847 | **+2.777** |
| climb_2 | +0.12627 | −2.434941 | +0.05186 | **+2.971** |
| climb_3 | +0.16613 | −2.718852 | +0.06110 | **+3.501** |
| cruise | +0.18582 | −2.907348 | +0.06391 | **+3.662** |
| descent_1 | +0.17343 | −2.751668 | +0.06303 | **+3.611** |
| descent_2 | +0.15602 | −2.521665 | +0.06187 | **+3.545** |
| descent_3 | +0.14554 | −2.404702 | +0.06052 | **+3.468** |

**偏角范围 +2.78 ~ +3.66°，在 737 平尾配平偏角合理范围（±5°）内。**

### 2.4 配平升力影响

| 段 | Clift_delta_e | δ_e (rad) | ΔCL | CL_total | 相对变化 |
|---|---:|---:|---:|---:|---:|
| cruise | +1.064905 | +0.06391 | +0.068063 | 0.551195 | +12.3% |

配平偏角使升力系数增加 12.3%。这会改变配平状态（需重新求解 α），
**不能简单叠加**——配平后需重新求解迎角与推力。

### 2.5 配平阻力：导数可疑（重要）

$\Delta C_D = C_{D_{\delta_e}} \times \delta_e$

| 段 | Cdrag_delta_e | δ_e (rad) | ΔCD_trim | CD_total | 占比 |
|---|---:|---:|---:|---:|---:|
| climb_1 | +0.231917 | +0.04847 | +0.011242 | 0.041379 | 27.2% |
| cruise | +0.330209 | +0.06391 | +0.021105 | 0.029913 | **70.6%** |
| descent_3 | +0.243508 | +0.06052 | +0.014738 | 0.025193 | 58.5% |

**配平阻力占总阻力 27%–71%，物理上不合理。** 真实配平阻力通常占总阻力 2%–5%。

**量纲已核实**：`train_VLM_surrogates.py:422`

```python
training.dCdrag_ddelta_e = ((Cdrag_d_e[0,:] - Cdrag_d_e[1,:]) / (delta_e[0] - delta_e[1]))
```

`delta_e` 训练值是 `[10, 5] deg`（弧度制存储），差分得到每弧度导数，量纲正确。

**所以问题在数值不在量纲**：VLM 对 5°–10° 大偏角下的阻力增量预测不可信。

### 2.6 配平实现建议（需决策）

| 方案 | 做法 | 风险 |
|---|---|---|
| A 完整配平 | 逐点解 δ_e 使 Cm=0，计入 ΔCL 与 ΔCD，重解 α/推力 | 配平阻力占比 70% 会大幅改变目标值；需先验证 VLM 阻力导数 |
| B 只配平力矩 | 解 δ_e 使 Cm=0，ΔCD 用经验值（如 0.0002/deg）替代 VLM 导数 | 混合来源，需说明 |
| C 限制声明 | 标注「力矩未配平」，只保证力平衡 | 功能缺失但透明 |

**方案 A 的前置条件是先验证 VLM 配平阻力导数**，否则会引入比不配平更大的误差。

---

## 3 下降段问题详细说明

完整分析见 `reports/G5_descent_diagnosis.md`，此处汇总。

### 3.1 现象

| 构型 | AR | CD(descent_2) | descent_2 最小推力 | 油门下限 | 判定 |
|---|---:|---:|---:|---:|---|
| corner_twist_lo | 9.2336 | 0.03055 | +5,949 N | 0.0523 | 可行 |
| corner_span_lo | 8.6095 | 0.03084 | +2,499 N | 0.0220 | 可行 |
| x0（基准）| 9.2336 | 0.02700 | **+430 N** | 0.0038 | 可行（临界）|
| corner_thin | 9.2336 | 0.02684 | **+77 N** | 0.0007 | 可行（距零点 0.2%）|
| corner_span_hi | 9.6856 | 0.02488 | **−155 N** | −0.0014 | **不可行** |

### 3.2 机制

**单调关系**：CD 越低 → 所需推力越小 → 越过零点。

**descent_2 最易越界**：降 4,000 m（三段最大）+ 减速 30 m/s（动能也释放），
而下降率与 descent_1 相同（8 m/s）。

能量收支核算（x0）：

| 项 | 值 |
|---|---:|
| 重力势能释放 | 2.739e+09 J |
| 动能释放 | 3.876e+08 J |
| **可用于克服阻力** | **3.127e+09 J** |

三个构型（x0 / span_hi / span_lo）可用能量差异 < 1.1%，
但推力需求相差 2,654 N —— **差异完全来自阻力**（CD 从 0.03084 降到 0.02488，−19.3%）。

### 3.3 根因

RCAIDE 下降段把 `descent_rate` 与 `air_speed_start/end` 全部作为**固定输入**
（`Framework/Mission/Segments/Descent/Linear_Speed_Constant_Rate.py:50-55`），
求解未知量只有油门与俯仰角。

**油门作为自由未知量，没有下限约束。** 平衡方程要求的推力为负时，求解器如实给出负油门。

对比：`Library/Mission/Common/Update/aerodynamics.py:52-53` 对 CL 有上限裁剪
（`CL[CL>CLmax] = CLmax`），但推力/油门无对应下限。

### 3.4 发生频率

| 批次 | 点数 | 下降段越界 | 比例 |
|---|---:|---:|---:|
| A2/G7 诊断批次 | 45 | 1 | 2.2% |
| Sobol DOE | 128 | 4 | 3.1% |

### 3.5 与 G2 网格的耦合

VLM 涡格密度 20×10 时 x0 也触发下降段越界（`THROTTLE_NEG(-0.0027)`）。
**粗网格 CD 偏低 → 推力需求趋零 → 越界。**

这说明下降段越界对气动误差敏感，网格未收敛会放大该问题。

### 3.6 三个修复选项

| 选项 | 做法 | 影响 |
|---|---|---|
| A 保留不可行 | 维持现行规则，越界构型判 infeasible | 合规，但排除展长上界附近构型（约 3% 样本）|
| B 油门下限 + 下降率放开 | 油门固定在 idle 下限，下降率改为求解输出 | 物理最合理，但下降时长随几何变化，需重冻任务契约 |
| C 下降率按几何统一调整 | 预冻结规则：下降率 = f(构型阻力) | 规则复杂化，需验证 |

**三者都需 Lead 决策。** 选项 B/C 会改变七段任务定义。

---

## 4 待决策汇总

| # | 项 | 方案 |
|---|---|---|
| 1 | CG 质量口径 | A 缩放 FLOPS 组件质量 / B 只补 CG 不改 OEW / C 接受 FLOPS OEW |
| 2 | 配平实现 | A 完整配平（需先验证 VLM 阻力导数）/ B 只配平力矩 + 经验 ΔCD / C 限制声明 |
| 3 | 下降段 | A 保留不可行 / B 油门下限 + 下降率放开 / C 下降率按几何统一调整 |

**本轮不擅自实施。** 三项都会改变评价器定义或任务契约。