# RCAIDE 737-800 全任务剖面核查 — B2 逐段物理与求解器核查报告

- 报告编号：RCAIDE-737-H2 / B2
- 日期：2026-12-05
- 关联：GitHub Issue #20（ISSUE20-H2 评论 7433329147）、B0 报告（两版脚本/环境/结果对照）、B1 报告（质量账）
- 核查对象
  - 仓库版（repo）：D:/RCAIDE/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py @ ec65e5a9a723bc52df8075a395fcaf9e0fd0fc2b，环境 D:/Anaconda/envs/RCAIDE（RCAIDE 1.5.0，Python 3.11.17）
  - 官方版（official）：官网 notebook 代码重组成脚 D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py（sha256 8a0f9db8…bc26），环境 env_off（rcaide-leads 1.5.0 wheel，Python 3.11.15）
- 结论速览：**两版都"求解器报成功"，但都不是物理验收通过**。官方版更隐蔽：11/11 段收敛标志全 True、残差达机器精度，却同样给出 Landing 段 3108.66 s / 241.71 km / 2681.4 kg 的病态解；根因是「负法向力 + 反推从未启用 + 15 个自由速度未知量」。

---

## 1 求解器状态：converged=True 不等于物理合理

### 1.1 逐段收敛标志与残差（official）

脚本 b2_solver_state.py 从 official_results.pkl / official_results_run2.pkl 提取（两份结果逐位一致）。

| 段 | converged | max abs res_force_x (N) | thrust_x 范围 (N) |
|---|---|---|---|
| Takeoff | True | 9.962e-08 | 171 350 – 267 057 |
| climb_1 | True | 2.535e-09 | 84 447 – 112 729 |
| climb_2 | True | 1.320e-08 | 63 663 – 68 925 |
| climb_3 | True | 3.227e-09 | 49 822 – 52 039 |
| cruise | True | 7.546e-08 | 37 894 – 41 108 |
| descent_1 | True | 3.181e-08 | 22 493 – 24 764 |
| descent_2 | True | 4.465e-09 | 18 607 – 20 106 |
| descent_3 | True | 3.215e-08 | 16 554 – 17 746 |
| descent_4 | True | 9.862e-09 | 14 466 – 15 437 |
| descent_5 | True | 6.932e-07 | 102 407 – 127 671 |
| **Landing** | **True** | **1.705e-08** | **48 666 – 80 117（全程正推力）** |

Takeoff 与 Landing 的 res_final_velocity_error 均为 0.0。

### 1.2 判读

- 11 段全部满足「写进方程的所有残差」到 1e-7 量级，因此求解器没有任何理由报不收敛。
- 但**写进方程的约束本身不完备**：没有任何方程禁止法向力为负、禁止速度非单调、禁止地面段时长被自由放大。这正是 B2 的核心论证——"官网图示天然通过物理验收"不成立。
- 与 repo 版对照：repo 版 11 段里 Landing 一项**报**不收敛（`Segment did not converge…The iteration is not making good progress, as measured by the improvement from the last five Jacobian evaluations.`，日志 out/baseline_stdout2.log），但两者 Landing 的病态程度同量级（repo dt=806.07 s / 48.50 km / 795.6 kg vs offi dt=3108.66 s / 241.71 km / 2681.4 kg）。**报不收敛与不报，不改变病态事实，只改变可见性。**
- RCAIDE 源码 Library/Mission/Common/Segments.py 的 `sequential_segments(mission)` 只把进度条变红作为提示，**不中断、不改判定**；因此"跑完 11/11 段"不能当验收依据。

> 注：本版 RCAIDE 的 solver 对象没有 iterations / n_iter / residuals 可读属性，故报告只记录收敛标志与从 conditions 复算的残差，不编造迭代次数。

---

## 2 段连续性核查（两版对照）

脚本 b2_continuity.py → b2_continuity.json。

### 2.1 Mach 与标准大气一致性

用 ISA 由 altitude 算声速 a，比较记录 mach 与 tas/a：

| 版本 | 段数 | max mach_isa_maxerr |
|---|---|---|
| repo | 11 | 2.217e-04（Climb_to_Cruise_4 / cruise） |
| official | 11 | 2.057e-04（cruise） |

⇒ **Mach 定义就是 TAS/ISA 声速，无 Mach 单位错误，也没有把 CAS 当 TAS 记录。**

### 2.2 段间缝合

两版全部 10 个相邻段对：**dt_gap=0、d_mass=0、d_rng=0**，严格连续（后段初值 = 前段末状态）。质量链与航程链无跳变。

### 2.3 速度/高度阶跃（配置使然，非单位错误）

| 版本 | 段对 | d_alt (m) | d_tas (m/s) |
|---|---|---|---|
| repo | Takeoff_Climb → Inital_Climb | −10.668 | **+12.861** |
| repo | Climb_to_Cruise_1 → Climb_to_Cruise_4 | 0 | **+77.167** |
| repo | cruise → descent_1 | 0 | **−51.444** |
| repo | descent_1 → approach | 0 | **−77.167** |
| repo | approach → final_approach | 0 | −25.722 |
| official | climb_1 → climb_2 | 0 | **+65.000** |
| official | climb_2 → climb_3 | 0 | **+36.000** |
| official | climb_3 → cruise | **+168** | +4.412 |
| official | cruise → descent_1 | **−168** | −10.412 |
| official | descent_1→2 / 2→3 / 3→4 / 4→5 | 0 | −25 / −25 / −20 / −5 |

- 成因：两版任务都是**每段各自给定 air_speed / distance / 高度变化率**，段与段之间不施加"速度必须连续"的动力学约束；段类只保证初值取上一段末值，不保证本段第一个配点等于该初值。
- 判读：这是任务定义方式的结果，**不是 bug**，但报告必须如实标出——读者若按"航迹连续"理解这些曲线会误判。
- 特别是 repo 的 `level_off_touchdown → Landing` 记录 d_tas=+5.144（77.17 → 82.31）。经复核这是**记录字段口径**问题：Landing 的 `freestream.velocity` 首点严格等于上一段末速度模长 145.0（official 版实测），而 `unknowns.ground_velocity` 首点只有 64.82。**`freestream.velocity`（配置/气动用）与 `state.unknowns.ground_velocity`（求解量）必须分开表述**，上一轮的"接地速度阶跃"判断在 official 版不成立。

### 2.4 段内 TAS 单调性

- 除 Landing 外，各段 TAS 恒定（定速段）或线性（变速段），无非单调。
- **Landing 两版均有 9–12 处非单调**（详见第 3 节）。

---

## 3 Landing 段病态：定因

### 3.1 现象（两版）

| 指标 | repo | official |
|---|---|---|
| 段时长 dt (s) | 806.07 | 3108.66 |
| 段距离 (km) | 48.50 | 241.71 |
| 段耗油 (kg) | 795.6 | 2681.4 |
| 入口速度 (m/s) | 82.311 | 145.000 |
| 出口速度 (m/s) | 5.118 | 5.144 |
| 速度变号/反向次数 | 12 | 12（base 档实测） |
| 理论减速时间（μ=0.4，纯摩擦） | 20.98 s | 16.52 s |
| 实际/理论 | **38×** | **188×** |
| 理论滑跑距离 | 863.6 m | 535.6 m |

### 3.2 逐点证据（official，单段隔离复现，见 3.4）

- 内部 16 个配点的 vx：`[145.0, 64.82, 84.25, 76.98, 80.64, 78.19, 79.51, 78.25, 78.76, 78.09, 78.10, 78.03, 77.24, 79.06, 63.61, 5.14]` —— 在 78–84 m/s 之间反复震荡。
- 时间轴 dt 序列：`[33.97, 100.41, 162.47, 217.43, 262.88, 296.85, 317.84, 324.94, 317.84, …, 33.97]`，**完全对称**，只由 control_points（Chebyshev 型配点）的分布决定，与速度无关。`elapsed_time` 是**一个标量未知量**，整体缩放时间轴，初值 30 s 被放大到 3108.66 s（104×）。
- `res_final_velocity_error = 0.0`，末速约束被满足；`res_force_x` 除首点外全 0。⇒ **求解器给的是一个"所有方程都满足"的合法解**。

### 3.3 根因一：法向力 N 无下界，轮摩擦变成向前牵引力

源码 Library/Mission/Common/Update/ground_forces.py：

```python
W = conditions.frames.inertial.gravity_force_vector[:, 2, None]      # 正值 ≈ m·g
L = orientation_product(T_wind2inertial, wind_force_vector)[:, 2, None]
N = -(W + L)                                                          # ← 没有任何 max(N, 0) 钳位
Ff = N * friction_coeff
ground_force_vector[:, 2] = N
ground_force_vector[:, 0] = Ff
```

Landing 逐点实测（N = ground_z，单位 N；W ≈ 672 381 → 646 086 N）：

```
N  = [1453603, -270991, 11956, -101244, -43093, -78918, -56094, -72700, -62152,
      -69822, -67051, -65915, -76118, -46849, -260310, -643624]
N/W= [  2.162,  -0.403, 0.018,  -0.151, -0.065, -0.119, -0.085, -0.110, -0.094,
       -0.107, -0.103, -0.101,  -0.117, -0.072, -0.403, -0.996]
```

**16 个点里 14 个 N < 0** ⇒ Ff = 0.4·N < 0，摩擦从阻力变成**向前的牵引力**（最大 −108 kN）。

同时发动机推力全程为正：

```
thrust_x = [48666, 61978, 58131, 59517, 58811, 59283, 59028, 59270, 59171,
            59302, 59299, 59313, 59467, 59113, 62233, 80117] N
```

反算气动阻力 x 分量 = total_Fx − (thrust + ground) ≈ 32 kN。

⇒ **78 m/s 平台不是随机震荡，而是一个稳定平衡点：推力 59 kN ≈ 气动阻力 32 kN + 负摩擦 27 kN。** 速度自然停在这里不下降。

机理链：气动模型在 145 m/s 配置速度 + flap 30°/slat 25° + 近零俯仰下给出巨大下向 z 力（L = −W − N，平均约 −0.6 MN）→ N = −(W+L) 变负 → 摩擦反号成牵引 → 15 个自由速度未知量 + 仅首末两个约束使其"合法" → elapsed_time 自由放大到 3108 s。

### 3.4 根因二：reverse_thrust 构型从未真正启用

- 官方脚本 :739-745 的 `config.tag = 'reverse_thrust'` 只设置 flap 30°、slat 25°、主/前起落架放下。
- 实测 7 个 config（base / cruise / takeoff / cutback / landing / short_field_takeoff / reverse_thrust）的 `config.networks.fuel.reverse_thrust` **全部 = False**；`vehicle.networks.fuel.reverse_thrust` 也 = False。
- 反推机制在 Framework/Networks/Network.py:304：`if reverse_thrust == True: total_thrust *= -1`；默认 Network.__defaults__ 里 `reverse_thrust = False`。
- repo 版同样：grep `reverse_thrust = True` 命中 0。
- ⇒ **"Landing 用反推构型"只体现在襟翼/起落架上，发动机全程正推力 48–80 kN 向前。** 这是确凿的配置缺陷（不是模型缺陷）。

### 3.5 根因三：Landing 的未知量自由度远大于物理约束

源码 Library/Mission/Common/Unpack_Unknowns/ground.py：

```python
ground_velocity = segment.state.unknowns.ground_velocity   # 15 个自由值
time = segment.state.unknowns.elapsed_time                  # 1 个自由标量
t_final = t_initial + time
times = t_nondim * (t_final - t_initial) + t_initial
conditions.frames.inertial.velocity_vector[1:, 0] = ground_velocity
conditions.frames.inertial.velocity_vector[0, 0] = v0      # 只有首点固定
```

约束只有：首点 v0（固定）+ 末点 final_velocity_error（1 个方程）+ 每个配点的 force_x 残差（各点各自成立）。**中间 14 个速度点彼此独立、无单调性、无物理边界。**

Landing 段 unknowns = `['elapsed_time', 'ground_velocity', 'tag']`，residuals = `['final_velocity_error', 'force_x', 'network', 'tag']`——实测印证。

### 3.6 与 Takeoff 的对照（排除"Ground 段类固有缺陷"）

同为 Ground 段、同一套 unknowns/residuals 框架：

| | Takeoff | Landing |
|---|---|---|
| dt (s) | 56.27 | 3108.66 |
| 速度轨迹 | 5.144 → 125.0 单调 | 145 → 5.144，78–84 平台 |
| 变号次数 | 0 | 12 |
| ground_force_x | 平滑 −30 925 → +13 309 N | 正负乱跳（+581 441 → −257 450 N） |
| friction | 0.04 | 0.4 |

⇒ **同一求解框架在 Takeoff 上给出物理合理结果** ⇒ Landing 病态是 Landing 特定条件触发（高 μ + 大下向气动力 + 反推未启用），不是 Ground 段类本身不可用。

### 3.7 排除数值假象

- `np.gradient(vx, t)` 在 Chebyshev 非均匀网格上给出 dt·v 与 ax 的最大相对差 1.83（其他段 < 0.005）——这是**差分格式问题**，不能当求解器不自洽的证据。
- 改用 RCAIDE 自带谱微分矩阵 `seg.state.numerics.time.differentiate`（Library/Mission/Common/Acceleration/acceleration.py：`acc = np.dot(D, v)`）复核：**11 段全部 max_abs_err = 0.000e+00、max_rel_err = 0.000e+00**（b2_Dcheck.json）⇒ 记录的 ax 就是 D@v，逐点精确自洽。**报告不得用 np.gradient 的差当作缺陷证据。**

---

## 4 Landing 修复对照实验（单段隔离）

### 4.1 实验设计

脚本 b2_landing_fix3.py。build 官方 mission 后**只保留 Landing 段**，关闭全部 Weights 覆盖（overwrite_operating_empty_weight / update_fuel_mass / update_max_fuel_mass / run_weights_analysis / print_weight_analysis_report 全 False），手动设 `mp.operating_empty = m_prev − 1000`、`fuel = 1000`、`payload = 0`、`takeoff = m_prev`（m_prev = descent_5 末质量 68 563.779 kg），使质量扰动被隔离。

四档：
- **base**：原样
- **fix_rev**：`land.analyses.vehicle.networks.fuel.reverse_thrust = True`
- **fix_nclamp**：monkeypatch `land.process.iterate.conditions.forces_ground`，复刻 ground_forces 但 `N = np.maximum(N, 0)`（实测 clamp 命中 194 次，HITS 计数验证补丁确被调用）

### 4.2 结果

| 档位 | wall (s) | dt (s) | fuel (kg) | N<0 点数 | 变号 | 是否报不收敛 |
|---|---|---|---|---|---|---|
| base | 174.6 | 3108.66 | 2681.4 | 14 | 12 | 否 |
| fix_rev | 176.9 | 1960.40 (−36.9%) | 1707.4 (−36.3%) | 2 | 12 | 否 |
| fix_nclamp | 233.0 | 1374.86 (−55.8%) | 1183.3 (−55.9%) | **0** | 9 | **是** |

逐档速度序列：
- base：`[145.0, 64.82, 84.25, 76.98, 80.64, 78.19, 79.51, 78.25, 78.76, 78.09, 78.10, 78.03, 77.24, 79.06, 63.61, 5.14]`
- fix_rev：`[145.0, 86.61, 102.64, 96.27, 99.56, 97.48, 98.69, 97.73, 98.17, 97.79, 97.70, 97.99, 96.87, 99.42, 76.44, 5.14]`（平台从 78 抬到 ~98 m/s，方向仍病态）
- fix_nclamp：`[145.0, 60.08, 97.39, 63.22, 82.72, 64.30, 83.74, 68.35, 70.63, 63.93, 60.56, 30.13, 12.53, 3.51, −4.85, 4.83]`（N 已非负，但出现**负速度 −4.85 m/s**，且触发不收敛）

### 4.3 判读

1. 原样 base 的病态是**多重缺陷叠加**：单点修复均不足以恢复物理合理。
2. 反推修复（fix_rev）：把平台从 78 m/s 抬到 98 m/s、把 N<0 点数从 14 降到 2，说明「正推力 + 负摩擦」的对消关系被打破了一部分，但方向仍错（应为单调减速）。
3. 法向力钳位（fix_nclamp）：N 全部非负、时长/耗油各降 56%，是三者中最有效的一项；但速度轨迹仍非单调、出现负速度，且求解器报不收敛。⇒ **补齐 N≥0 是必要条件，不是充分条件。**
4. 根本症结在 3.5 的未知量自由度：只要 14 个内部速度点仍是彼此独立的自由未知量，任何物理修补都能被解"绕开"。
5. **建议的修复方向（供下一阶段，不在本轮验收范围）**：把 ground_velocity 从自由未知量改为由单调插值/单参数减速律生成（自由度 1 而非 15），并对 N 加非负钳位、真正启用 reverse_thrust、对 elapsed_time 给物理上界（如 `[10, 60]` s）。

---

## 5 其它逐段核查

### 5.1 高度–航程–质量–油耗剖面

repo 版（out/fig_profile_vs_range.png / fig_segment_fuel.png，上一轮报告 5.4 节）与 official 版（b0 报告第 4 节逐段表）均已产出。两版形态一致：爬升集中在前段、巡航段耗油率恒定、Landing 段耗油占比异常（repo 795.6/31 293.9 = 2.5%；official 2681.4/13 133.4 = 20.4%）。

### 5.2 推力/油门

- official 版 Landing 段 throttle 字段不可读（None），但 thrust_x 全程正（48.7–80.1 kN）。
- 其余 10 段 thrust_x 随高度/速度单调下降（Takeoff 171–267 kN → descent_4 14.5–15.4 kN），符合涡扇随高空推力衰减的物理趋势；descent_5 反升到 102–128 kN（该段为下降末段低速大推力，属配置的 145 m/s/3 m/s 下降率所致）。

### 5.3 气动代理

- 两版都用 `Aerodynamics.Vortex_Lattice_Method()`；实测 `conditions.aerodynamics.oswald_efficiency` 全 0（shape 16×1）——**该字段未被填充，报告不能引用它做气动效率结论**。
- 官方版 base_analysis 比 repo 多两行 `geometry.settings.overwrite_reference = True`、`geometry.settings.update_wing_properties = True`，这是两版几何预处理唯一代码级差异（B0 报告已列）。

---

## 6 结论（B2 三条硬结论）

1. **"跑完 11/11 段"不能作为物理验收依据。** 官方版全部段 converged=True、残差达 1e-7，Landing 仍是 188× 理论时长、241.7 km 滑跑的病态解。
2. **Landing 病态可单段隔离复现**，根因三重叠加：① ground_forces.py 的法向力无下界 → 负摩擦变向前牵引（14/16 点 N<0）；② reverse_thrust 从未置 True（7 个 config 全 False）→ 全程正推力；③ 15 个内部速度点为自由未知量、仅首末两约束 → 求解器可容纳非物理解。
3. **单点修复不足以恢复物理合理**（fix_rev −36.9% 时长、fix_nclamp −55.8% 时长且 N 全非负，但速度仍非单调、出现负速度、触发不收敛）。修复需同时改未知量参数化。

### 任务验收口径（B2 部分）
- 737 全任务评价：**暂不可用**（Landing 段未通过物理核查；且 B1 已证质量账输入/预处理不自洽）。
- 依据：本节 1/3/6 与 B1 报告第 3/4 节。

---

## 附录 A 产物清单

| 文件 | 说明 |
|---|---|
| b2_continuity.py / b2_continuity.json | 段连续性 + Mach/ISA 一致性（两版） |
| b2_extract_diag.py / b2_allseg_diag.json | 从 official_results.pkl 提取 11 段全字段 |
| b2_solver_state.py / b2_solver_state_official.json / b2_solver_state_official_run2.json | 逐段收敛标志、残差、推力范围、unknowns/residuals 键 |
| b2_accel_check.py / b2_accel_check.json | np.gradient 与谱微分对照（排除数值假象） |
| b2_Dcheck.py / b2_Dcheck.json | 谱微分矩阵 D@v 自洽性（11 段全 0 误差） |
| b2_landing_only.py | 单段隔离复现（首次成功） |
| b2_landing_fix3.py / b2_landing_fix.json / b2_landing_fix_rows.jsonl | 三档修复对照 |
| b2_probe_mission.py | mission 结构探测（段容器操作方式） |
| b2_fix_probe.py / b2_fix_probe2.py | 反推构型与 config 网络属性实测 |
| b2_reverse_check.py / b2_force_balance.py | 反推/力平衡分析 |

## 附录 B 复跑命令

```bash
# 单段隔离 + 三档修复（必须 cwd=run/VnV/Vehicles）
cd /d/RCAIDE/research/boeing737_official/run/VnV/Vehicles && \
MPLBACKEND=Agg MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" \
PYTHONIOENCODING=utf-8 ../../../env_off/Scripts/python.exe ../../../b2_landing_fix3.py

# 段连续性（纯分析，不跑求解器）
cd /d/RCAIDE/research/boeing737_official && \
MPLBACKEND=Agg MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" \
env_off/Scripts/python.exe b2_continuity.py

# 逐段求解器状态
cd /d/RCAIDE/research/boeing737_official && \
MPLBACKEND=Agg MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" \
env_off/Scripts/python.exe b2_solver_state.py
```
