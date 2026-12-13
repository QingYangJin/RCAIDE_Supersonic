# A0 源码审计报告：RCAIDE 可用物理模型盘点（Issue #23 · G2/G3/G4/G5 前置）

> 全部数字由 `_audit23*.py` / `_camfix.py` 探针从 RCAIDE-LEADS 1.5.0 实机采集，未手工转录。

## 0 核心结论

**Issue #23 的 P0 修复全部有现成模型可用，不需要自建经验公式。** 原 g1 评价器的问题不是"RCAIDE 没有模型"，而是"没用上"。

| Gate | 需要的模型 | RCAIDE 是否提供 | 原 g1 状态 |
|---|---|---|---|
| G2 跨声速阻力 | Shevell/AA241 压缩性关联 | ✅ `compressibility_drag.py`，已在 VLM 阻力链中 | 已接入但未审计、未验证 |
| G3 结构重量 | FLOPS 机翼重量 | ✅ `compute_wing_weight.py`（Simple/Complex） | **完全未用**，OEW 硬编码 |
| G4 翼内容积 | Integral_Tank 翼内油箱 | ✅ `compute_wing_integral_tank_volume` + trimesh | **未用**，`Fuel_Tank` 净容积恒 0 |
| G5 失速裕度 | CLmax 估计 | ✅ `compute_max_lift_coeff.py` | **未用**，只用 TAS≥100 代理 |
| G5 逐发动机 | propulsors 字典逐台取 | ✅ `conditions.energy.propulsors` | 用了双发**平均**，掩盖单发超限 |

## 1 G2 气动：跨声速压缩性阻力已存在且可用

### 1.1 调用路径（已核实）

`Framework/Analyses/Aerodynamics/Vortex_Lattice_Method.py:142`
```
compute.drag.compressibility = Common.Drag.compressibility_drag
```
`total_drag.py:99-100` 把它计入总阻力：
```
drag.total = trim_factor * (parasite + induced + compressibility + miscellaneous
                            + cooling + trim + form + increment)
```

### 1.2 模型形式（`compressibility_drag.py:262-275`）

$$M_{cc}\cos\Lambda = 0.9223 - 1.1539\frac{t/c}{\cos\Lambda} - 0.3045\frac{C_L}{\cos^2\Lambda} + 0.3329\left(\frac{t/c}{\cos\Lambda}\right)^2 + 0.4673\frac{t/c}{\cos\Lambda}\frac{C_L}{\cos^2\Lambda} + 0.0875\left(\frac{C_L}{\cos^2\Lambda}\right)^2$$

$$\Delta C_{D,comp} = 0.0019\left(\frac{M}{M_{cc}}\right)^{14.641}\cos^3\Lambda$$

其中 $\Lambda$ 为**前缘后掠**，$t/c$ 为面积加权厚度比。来源：Stanford AA241 + Shevell (1989)。

### 1.3 x0 构型下的实际数值（LE 后掠 32.2099°，t/c 面积加权 0.139625）

| M | CL=0.45 | CL=0.52 | CL=0.60 |
|---:|---:|---:|---:|
| 0.700 | 4.39 cts | 5.63 cts | 7.15 cts |
| 0.740 | 9.90 cts | 12.69 cts | 16.14 cts |
| 0.765 | 16.10 cts | 20.65 cts | 26.25 cts |
| 0.785 | 23.50 cts | 30.13 cts | 38.30 cts |
| 0.800 | 31.00 cts | 39.75 cts | 50.54 cts |
| 0.820 | 44.50 cts | 57.06 cts | 72.55 cts |

（cts = 阻力计数 = $C_D \times 10^4$；临界 Mach $M_{cc}$ = 0.7476 / 0.7351 / 0.7231 对应 CL 0.45/0.52/0.60）

**结论：M 0.74→0.80 区间压缩性阻力从 10 cts 升到 31 cts（CL=0.45），占总阻力显著比例。任务矩阵的 Mach 域落在模型有效范围内，跨声速效应已被解析计入。**

### 1.4 需注意的模型边界

| 项 | 值 | 含义 |
|---|---|---|
| 亚声速→跨声速混合区间 | `subsonic.begin_transonic_rise_mach_number = 0.70`，`end = 0.95` | 0.70–0.95 用三次样条混合 |
| 超声速阻力上升区间 | 0.95–1.15 | 本研究不涉及 |
| VLM 代理训练 Mach 网格 | `[0.1, 0.3, 0.5, 0.65, 0.85, 0.9, 1.3, 1.5, 2.0, 2.5, 3.5]` | **0.65 与 0.85 之间无内点** |
| 代理混合区间 | `subsonic_smoothing = [0.85, 0.95]` | 0.85 以上开始混合 |

**风险**：M 0.74–0.80 的升阻力来自 VLM 代理在 0.65/0.85 两点间的插值，升力线斜率与诱导阻力在该区间无实测校核点。**必须在 G2 门禁中做网格敏感性验证**（Issue #23 §3 已要求）。

## 2 G3 结构重量：FLOPS 翼重可调用，缺一个字段

### 2.1 调用结果

`Library/Methods/Mass_Properties/Weight_Buildups/Conventional/Transport/FLOPS/compute_wing_weight.py`

| fidelity | W_wing(x0) |
|---|---:|
| Simple | **4115.23 kg** |
| Complex | 5724.18 kg |

### 2.2 唯一障碍：`wing.flap_ratio` 缺失

```
AttributeError: 'Main_Wing' object has no attribute 'flap_ratio'
  compute_wing_weight.py:251  SFLAP = wing.flap_ratio * SX
```

**处置**：由 `control_surfaces.flap.area / wing.areas.reference` 补齐。实测 x0：flap.area = 20.6974 m²，S_ref = 127.5620 m² ⇒ **flap_ratio = 0.16225**。

### 2.3 翼重对几何的响应（Simple，x0 基准 4115.23 kg）

| 扰动 | W_wing (kg) | Δ (kg) | Δ% |
|---|---:|---:|---:|
| span ×1.05 | 4318.68 | +203.45 | +4.944% |
| span ×0.95 | 3915.92 | −199.31 | −4.843% |
| sweep ×1.05 | 4134.57 | +19.33 | +0.470% |
| sweep ×0.95 | 4097.99 | −17.25 | −0.419% |

**结论：FLOPS 翼重对展长、后掠有物理合理的单调响应，可直接用作 $\Delta W_{wing}(x)$。** 无需自建经验多项式（Issue #23 §4 明令禁止）。

### 2.4 校准方式

```
OEW(x) = 41413 + [W_wing(x) − W_wing(x0)]
```
基准点 $x_0$ 的翼重由同一分析链重算，保证 $\Delta W(x_0) \equiv 0$。**每次评价需额外构建一次 x0 环境算基准翼重**，已计入新评价器成本。

## 3 G4 燃油：Integral_Tank 可算真实翼内容积

### 3.1 现状缺陷确认

原 `Fuel_Tank`（非整体油箱）全部尺寸为 0 ⇒ `volume_properties = {'net_volume': -8e-09, 'gross_volume': 0.0}`。**容积链完全断裂。**

### 3.2 Integral_Tank 实测（x0）

配置：`segments_bounding_tank = ['root','section_2']`，弦向 `[0.15, 0.65]`（前/后梁之间），`scale_factor=0.85`。

| 项 | 值 |
|---|---:|
| gross_volume | 20.0873 m³ |
| net_volume | 20.0873 m³ |
| 包络尺寸 L×W×H | 16.525 × 9.503 × 2.020 m |
| 燃油 CG | (5.5666, 0.0000, 0.3609) m |
| 密度 | 804.0 kg/m³ |
| **可用燃油（净容积×密度）** | **16,150.2 kg** |
| 乘重力效率 0.90 | **14,535.2 kg** |

**问题**：14,535 kg < 任务初始燃油 15,000 kg ⇒ 当前参数不可行。需调整弦向范围。

### 3.3 弦向范围对容积的影响

| 弦向范围 | net (m³) | 燃油 (kg) | 15,000 kg 可装载 |
|---|---:|---:|---|
| [0.15, 0.65] | 20.0873 | 16,150.2 | ✅ |
| [0.10, 0.70] | 23.6345 | 19,002.1 | ✅ |
| [0.10, 0.75] | 25.1274 | 20,202.4 | ✅ |
| [0.08, 0.72] | 25.3822 | 20,407.3 | ✅ |

**建议冻结 `[0.10, 0.75]`（后梁 75% 弦）**：容积 25.13 m³ ⇒ 20,202 kg，乘重力效率 0.90 后 **18,182 kg**，满足 15,000 kg 装载且留有余量。官方 737-800 `max_fuel=20,897 kg` 与此量级一致。

### 3.4 容积对几何的响应

| 扰动 | net (m³) | 燃油 (kg) |
|---|---:|---:|
| baseline | 20.0873 | 16,150.2 |
| span ×1.05 | 21.0917 | 16,957.7 |
| span ×0.95 | 19.0829 | 15,342.7 |
| root_chord ×1.05 | 22.1463 | 17,805.6 |
| root_chord ×0.95 | 18.1288 | 14,575.5 |
| sweep ×1.10 | 20.0873 | 16,150.2 |
| sweep ×0.90 | 20.0873 | 16,150.2 |

**注意**：后掠改变不改变容积（容积只取决于弦长分布与展长）。厚度影响因 trimesh 网格问题（`MultiPolygon` 错误）在本轮未测出，需在 G4 门禁中单独修复验证。

## 4 G5 失速裕度：CLmax 可算

`compute_max_lift_coeff(state, settings, geometry)`

x0 干净构型、巡航条件（V=232.8 m/s, ρ=0.3485 kg/m³, ν=1.42e-5 Pa·s）：

**CLmax = 1.6894**

模型：翼型 t/c 三次多项式 + Re 修正 + 后掠/梢比多项式（`compute_max_lift_coeff.py:80-91`）+ 襟翼/缝翼增量。

⇒ 可用 `CL / CLmax ≥ 1/1.30` 替代原 `TAS ≥ 100 m/s` 代理判据。

## 5 G1 翼型：保弯度缩放已验证

### 5.1 原始文件（冻结指纹）

| 段 | 文件 | SHA256 | 真实 t/c | 弯度 max |
|---|---|---|---:|---:|
| root | transonic_wing_root_section_airfoil.txt | `66ab59db49d0…c00d3c` | 0.15374232 | 0.01914509 |
| yehudi | transonic_wing_inboard_section_airfoil.txt | `6e635ae65e39…31b3` | 0.12572811 | 0.01548216 |
| section_2 | transonic_wing_outboard_section_airfoil.txt | `284f0dd78718…ba1` | 0.10028694 | 0.01450232 |
| tip | transonic_wing_tip_section_airfoil.txt | `68fde1c9a9b7…a09` | 0.10800627 | 0.01576490 |

### 5.2 保弯度缩放正确性

方法：从原始 Lednicer 文件分离中弧线 $y_c = (y_u+y_l)/2$ 与厚度 $t = y_u - y_l$，缩放 $y_u' = y_c + k\,t/2$，$y_l' = y_c - k\,t/2$，x 坐标不动。

| 检验 | 结果 |
|---|---|
| k=1.0 往返 t/c | **差 0.00e+00**（逐点一致） |
| k=1.0 往返弯度 | **差 0.00e+00** |
| k=0.80–1.20 的 t/c 线性度 | 差 ≤ 6.25e-05（相对 5e-4） |
| 弯度变化 | ≤ 2.44e-05（root/yehudi 因原始站位不对齐，section_2/tip 为 1e-7 量级） |
| 最大厚度位置 x | **完全不变**（差 0.00e+00） |

### 5.3 旧写法（y 全体乘 k）的弯度污染

| 段 | k=0.90 旧写法弯度 | 原弯度 | **污染** |
|---|---:|---:|---:|
| root | 0.017231 | 0.019145 | **10.00%** |
| yehudi | 0.013934 | 0.015482 | **10.00%** |
| section_2 | 0.013052 | 0.014502 | **10.00%** |
| tip | 0.014188 | 0.015765 | **10.00%** |

⇒ Issue #23 §2.3 指出的缺陷属实：**旧写法把厚度变量变成了"厚度+弯度"复合变量**。新写法已修正。

## 6 G5 附件位置核查

| 项 | 值 |
|---|---|
| 发动机 starboard origin | (13.72, 4.86, −1.10) m，wing_mounted=True |
| 发动机 port origin | (13.72, −4.38, −1.10) m，wing_mounted=True |
| 机翼 origin | (13.61, 0, −0.50) m |
| 有效 1/4 弦后掠 | 27.8481° |
| 有效前缘后掠 | 32.2099° |

段原点（几何链后）：

| 段 | origin (x, y, z) | LE 后掠 |
|---|---|---:|
| root | (0, 0, 0) | 35.4213° |
| yehudi | (3.9543, 5.5598, 0.2427) | 27.2868° |
| section_2 | (9.6107, 16.5251, 1.2986) | 62.1112° |
| tip | (10.8104, 17.1600, 1.3597) | 0.0000° |

**风险**：发动机 y=4.86 m 落在 root–yehudi 段内（半翼展 17.16 m，yehudi 在 5.56 m）。展长/弦长改变时发动机相对位置不变，可能导致挂架间隙不合理。**Issue #23 §2.1 要求的"翼展、弦长和后掠改变后不能默认附件位置仍然合理"需在 G1 门禁中加检查。**

## 7 本审计确认的修复清单

| # | 问题 | 修复方式 | 状态 |
|---|---|---|---|
| 1 | `range_km` 混用总航程/巡航航程 | 改 `cruise_range_km` + `cruise_mach`，禁 legacy | 新评价器已实现 |
| 2 | 巡航距离循环配平 | 巡航段 distance 直接给定 | 新评价器已实现 |
| 3 | `clip_x` 静默裁剪 | `validate_x` 严格报错 + 记录原始请求 | 新评价器已实现 |
| 4 | 翼型 y 全体缩放污染弯度 10% | 保弯度缩放，k=1.0 逐点还原 | 已验证 |
| 5 | 共享翼型文件并发覆盖 | 内容指纹命名 + `os.replace` 原子写 | 新评价器已实现 |
| 6 | OEW 硬编码 | FLOPS 翼重 $\Delta W_{wing}(x)$ | 已验证可调用 |
| 7 | `wing.flap_ratio` 缺失 | 由 flap.area/S_ref 补齐 | 已验证 |
| 8 | 油箱净容积恒 0 | Integral_Tank 真实容积 | 已验证 |
| 9 | 油箱弦向参数需调整 | 建议 [0.10, 0.75] | 待冻结 |
| 10 | 双发油门取平均 | 逐发动机提取 + spread 检查 | 新评价器已实现 |
| 11 | `extract()` 零填充 | `FieldError` 显式失败 | 新评价器已实现 |
| 12 | TAS≥100 代替失速 | CL/CLmax ≥ 1/1.30 | 已验证 CLmax=1.6894 |
| 13 | objective/diagnostic 未分离 | 不可行时 objective=None | 新评价器已实现 |
| 14 | 下降段 TAS 硬编码 | 需重定义下降规则 | **未完成**，G5 门禁项 |
| 15 | 压缩性阻力未验证 | 已在链中，M 0.74–0.80 数值已测 | 需做网格敏感性 |
| 16 | 翼内容积厚度响应 | trimesh MultiPolygon 报错 | **待修** |
