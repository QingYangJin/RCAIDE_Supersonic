# RCAIDE 波音 737-800 全任务剖面：B0–B3 汇总裁决报告

- Issue：GitHub Issue #20 / **ISSUE20-H2**（B 工作包：RCAIDE 官方教程核查 B0、质量账 B1、逐段物理 B2、口径与扰动 B3）
- 日期：2026-12-05
- 执行：lead（单机，Windows 10.0.26300 / 32 逻辑核 / 31.1 GB RAM）
- 分报告：`report_h2_B0.md`（17 339 B）/ `report_h2_B1.md`（14 161 B）/ `report_h2_B2.md`（18 468 B）/ `report_h2_B3.md`（13 157 B）
- 本报告只做三件事：**串起四份分报告的因果链**、给**本轮验收裁决**、给**下一轮可用性判定与修复清单**。

---

## 0 裁决（本轮必须回答的那一句）

> **737 全任务评价：暂不可用。**

三条独立理由（任一条都足以构成「暂不可用」）：

1. **Landing 段不通过物理核查**，且两版都存在、官方版更隐蔽（无收敛警告却给出 188× 理论时长的滑跑）。B2 已定因到源码级（负法向力 + 反推未启用 + 15 个自由速度未知量）。
2. **质量输入链不自洽**：OEW/燃油被 Weights 预处理覆盖、油箱体积恒为 0、MTOW 与 cargo 是死参数。B1 已给出 5 组开关矩阵与源码行号。
3. **即使修好 Landing，以 MTOW/载荷为变量的灵敏度分析仍不可信**（B3 的两条死参数证据），而这正是「单目标油耗优化评价器」最常见的用法。

**因此本轮不开展航空优化（符合 ISSUE20-H2 的约束），也不为通过验收而缩短任务或换机型。**

---

## 1 四份分报告的分工与核心结论

| 报告 | 回答什么 | 核心结论（一句话） |
|---|---|---|
| **B0** | 官方教程与仓库教程是不是同一个算例？官方环境能不能跑出「通过」的结果？ | **是两份实质不同的算例**（质量输入、任务剖面、构型集合、油箱建模全不同），且**官方版自己也没通过物理验收**：其自带输出 Fuel −0.00、Payload 超限警告；Landing 3108.66 s / 241.71 km。官网 notebook 的 `11/11 segs [00:04]` **不可复现**（本机 evaluate 238.59 s / 678.96 s）。 |
| **B1** | kg/lb 换算对不对？质量账缺口从哪来？储备怎么算？ | **换算没错，错在被覆盖**。`overwrite_operating_empty_weight=True` + `update_fuel_mass=True` 是默认值，加上官方脚本用 1.5.0 不认的 `fuel_tank.internal_volume`（`net_volume` 恒 0）⇒ 燃油清零后回填。`takeoff` 非 None 时永不重算。**发现 5 组开关矩阵 + 两条合法路径的区分**。 |
| **B2** | 逐段物理与求解器状态是否合理？Landing 为什么病态？ | **converged=True ≠ 物理合理**。官方版 11 段残差达 1e-7、Landing `final_velocity_error=0`，但 Landing 仍是 188× 理论时长。三重根因：① `ground_forces.py` 法向力无下界（14/16 点 N<0 ⇒ 摩擦变牵引）；② `reverse_thrust` 在 7 个 config 中**全为 False**（从未启用）；③ Landing 的 15 个内部速度点是自由未知量、仅首末两约束。三档单点修复均不足以恢复物理合理。 |
| **B3** | 后处理口径可信吗？结果可复现吗？输入扰动真进求解吗？ | **上一轮「燃油账差 −13 647.81 kg」是口径错误，作废**（`fuel_consumption` 是累积量，必须用 `mass_rate` 积分）；修正后两版燃油账自洽（1e-4 量级）。两次独立整跑**逐位一致**（无随机性）。距离扰动有效、**cargo 与 MTOW 是死参数**。 |

---

## 2 证据链：从现象到源码（四条）

### 2.1 「官网示例通过验收」不成立

- 官方 notebook BLOCK 20 自带输出就打印 `Warning: Computed payload weight is greater than maximum payload weight`，且 Weights 结果为 **Fuel −0.00**（燃油被清零）、Payload 17 349.91 kg 超过 `max_payload`（默认 0）。
- 官方版独立整跑（`_run_official.log`）逐字复现该输出（OEW 37 838.04 / Payload 17 349.91 / Fuel −0.00 / Takeoff 79 015.80 / ZFW 55 187.95 / MTOW 79 015.80）。
- 官方版 Landing：dt **3 108.66 s**、距离 **241.71 km**、耗油 2 681.4 kg，速度 145→5.14 m/s 中途在 78–84 m/s 反复震荡；理论（μ=0.4）16.5 s / 536 m ⇒ **188× 时间、450× 距离**。且**无任何不收敛警告**。
- 官方 notebook 称 `11/11 segs [00:04]`，本机两次独立整跑 evaluate 分别为 **238.59 s** 与 **678.96 s**（分段计时：vehicle_setup 0.009 / configs_setup 0.167 / analyses_setup 0.002 / mission_setup 0.009 / missions_setup 0.0 / evaluate 238.59 s）⇒ **4 s 是缓存输出，不能作为性能基准，也不能据此推断模型轻量**。

### 2.2 质量账缺口不是物理结论

源码机制（`RCAIDE/Library/Mission/Common/Pre_Process/mass_properties.py`）：

```python
# :134-135
compute_fuel_mass(analyses.vehicle, update_fuel_mass, update_max_fuel_mass)
# :179-180
if weights_analysis.settings.overwrite_operating_empty_weight:
    analyses.vehicle.mass_properties.operating_empty = ...weight_breakdown.empty.total
# :186-188  (fuel 为 0 时回填)
analyses.vehicle.mass_properties.fuel = max_takeoff - (operating_empty + payload)
# :191-192  (只有 takeoff is None 才重算)
if takeoff is None: takeoff = operating_empty + payload + fuel
```

默认值（`Framework/Analyses/Weights/Weights.py:81-90`）：`overwrite_operating_empty_weight=True`、`update_fuel_mass=True`、`update_max_fuel_mass=False`、`run_weights_analysis=True`。

**开关 2×2 矩阵实测（official，先 geometry 后 mass_properties）**：

| 组合 | OEW (kg) | payload | fuel | MZFW | 闭合误差 (OEW+payload+fuel−takeoff) |
|---|---|---|---|---|---|
| default (True/True) | 37 838.041 | 17 349.908 | −6.4e−06 | 37 838.041 | **−23 827.851** |
| ow=False | 62 746.400 | 17 349.908 | −6.4e−06 | 62 746.400 | **+1 080.508** |
| uf=False | 37 838.041 | 17 349.908 | −6.4e−06 | 37 838.041 | −23 827.851 |
| ow=F, uf=F | 62 746.400 | 17 349.908 | **−1 080.508**（负油） | 62 746.400 | 0.0 |
| run_weights=False | 62 746.400 | 0.0 | −6.4e−06 | 62 732.000 | −16 269.400 |

**repo 版质量链**：vehicle_setup 后 OEW 18 784.167 / fuel 15 875.733（lb 换算无误）→ 预处理后 OEW **36 385.547**（+17 601.38）、fuel **17 646.080**（+1 770.35）→ 36 385.547 + 10 500 + 17 646.080 = 64 531.627 kg vs takeoff 79 000 ⇒ **缺口 14 468.373 kg**（上一轮数值可复现）。

**输入侧自洽性硬伤（official）**：OEW 62 746.4 + max_fuel 20 897.0 = **83 643.4 kg > MTOW 79 015.8 kg**，满油即超重——输入本身不可能同时满足。

### 2.3 Landing 病态可以单段隔离复现，且不是「Ground 段类固有缺陷」

**同框架对照**：Takeoff（同为 Ground 段、同一套 unknowns）给出物理合理解——dt 56.27 s、vx 单调 5.144→125.0 m/s、0 次变号、ground_force_x 平滑 −30 925→13 309 N、friction 0.04。⇒ Landing 病态是 Landing 特定条件触发，不是 Ground 求解框架缺陷。

**三重根因（B2 定因）**：

1. **法向力无下界**：`ground_forces.py` 里 `N = -(W + L)`、`Ff = N * friction_coeff`，**没有任何 max(0, ·) 钳位**。Landing 逐点 N 实测：`[1453603, −270991, 11956, −101244, −43093, −78918, −56094, −72700, −62152, −69822, −67051, −65915, −76118, −46849, −260310, −643624] N` ⇒ **16 点里 14 点 N<0**，摩擦变成向前的「牵引力」（`ground_x` 同序：581 441 / −108 396 / 4 783 / … / −257 449 N）。78 m/s 平台的平衡是「推力 59 kN ≈ 气动阻力 32 kN + 负摩擦 27 kN」。
2. **反推从未启用**：`reverse_thrust` 是 **Network 级**属性（`Network.py:78` 默认 False；`:304` `if reverse_thrust == True: total_thrust *= -1`）。实测 7 个 config 与 `vehicle.networks.fuel.reverse_thrust` **全部 False**；`Turbofan` 组件本身没有该属性。⇒ Landing 全程发动机正推力（实测 48.7–80.1 kN 向前）。
3. **未知量自由度远大于物理约束**：`Unpack_Unknowns/ground.py` 把 15 个内部点速度全部作为自由未知量（`conditions.frames.inertial.velocity_vector[1:,0] = ground_velocity`），只有首点固定 v0、末点由 `final_velocity_error` 约束；`elapsed_time` 也是自由未知量（初值 30 s，实测解出 3 108.66 s）。时间步长只由 Chebyshev 型 `control_points` 决定，与速度无关 ⇒ 求解器可以「合法地」给出震荡解。

**修复对照（单段隔离，关闭全部 weights 覆盖 + 手动 mp）**：

| 档位 | dt (s) | fuel (kg) | n_reversals | N<0 点数 | 备注 |
|---|---|---|---|---|---|
| base（原样） | 3 108.66 | 2 681.4 | 12 | 14 | 不收敛不报 |
| fix_rev（`fuel.reverse_thrust=True`） | 1 960.40（−36.9%） | 1 707.4（−36.3%） | 12 | **2** | 平台从 78 抬到 98 m/s，方向仍病态 |
| fix_nclamp（`N=max(N,0)`，命中 194 次） | 1 374.86（−55.8%） | 1 183.3（−55.9%） | 9 | **0** | **触发不收敛**，且出现负速度 −4.85 m/s |

⇒ **单点修复不足以恢复物理合理**，必须同时改未知量参数化。

### 2.4 上一轮的「燃油账不平」作废

`fuel_consumption` 与 `cumulative_fuel_consumption` 逐点完全相等（两版 11 段 `fc_equals_cum` 全 True）。源码：`thrust.py` 的 `conditions.energy.fuel_consumption = np.dot(I, mass_rate)`，`I` 是积分矩阵 ⇒ 写入的是累积量。上一轮用 `np.trapezoid(fuel_consumption, t)` 二次积分，才得到「−43.61%」的假缺口。

改用 `mass_rate` 独立积分：repo 总账 Δmass 31 293.894 kg vs ∫ 31 316.578 kg，相对误差 **7.25e−04**；official 13 133.398 vs 13 135.293，**1.44e−04**。⇒ **两版燃油账自洽**。

---

## 3 两版对照速查（供后续引用）

| 项 | repo 版 | official 版 |
|---|---|---|
| 脚本 | `tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py`（1 211 行，git blob `04f0bb88…`） | `research/boeing737_official/Boeing_737_800_official.py`（1 138 行，sha256 `8a0f9db8…`） |
| 来源 | 仓库 @ ec65e5a9（= upstream 5d80bd50 逐字节一致） | 官网教程页 notebook 代码块原样重组 |
| 环境 | `D:/Anaconda/envs/RCAIDE`（89 dists，Python 3.11.17） | `research/boeing737_official/env_off`（62 dists，Python 3.11.15，最小 wheel 环境） |
| MTOW / OEW / max_fuel | 79 000 / 41 412 lbs(=18 784.17) / 70 000 lbs(=31 751.47) | 79 015.8 / 62 746.4 / 20 897.0 |
| 任务段 | 11 段，cruise 7 370 km @36 000 ft 450 kt | 11 段，cruise 1 000 nmi(1 852 km) @10.5 km 230.41 m/s |
| 构型数 | 9 | 7 |
| 油箱 | 3 个 Integral_Tank + 前后货舱 | 1 个 Fuel_Tank（体积 0）+ `cargo=10 000 kg` |
| 总耗油 | 31 293.894 kg | 13 133.398 kg |
| 航程 | 9 088.351 km | 2 931.488 km |
| 总时长 | 40 752.657 s | 15 791.589 s |
| 落地质量 | 47 706.106 kg | 65 882.402 kg |
| Landing dt | 806.07 s / 48.50 km | 3 108.66 s / 241.71 km |
| Weights 报告 OEW | 36 385.55 | 37 838.04 |
| 不收敛警告 | **有**（Landing） | **无** |
| 两次整跑 | mass_end 差全 0.0 | 11×9 字段 max=0.0 |

**两版不能互相验证**：巡航距离差 3.98×、高度单位 ft vs m、速度 kt vs m/s、质量输入体系不同、油箱机制不同。任何「两版数字不一致」都不构成 bug 证据，只能各自做内部一致性校核。

---

## 4 本轮验收（B0–B3）

| 工作包 | 验收 | 依据 |
|---|---|---|
| B0 官方基准复跑与版本差异矩阵 | **通过** | 两套环境建成并记录实际 import 路径/版本/SHA；两版脚本差异表（函数行号、质量输入、任务剖面、构型、base_analysis）；官方版原样跑通并给出逐段结果；官网 4 s 不可复现已量化 |
| B1 质量账核查 | **通过** | kg/lb 换算核对、MTOW/OEW/载荷/燃油逐项、5 组开关矩阵、两条合法路径区分、4 条程序化断言、储备定义查明、上一轮错误口径更正 |
| B2 逐段物理与求解器核查 | **通过（核查完成）**，结论为「不通过物理验收」 | 逐段 converged/残差/推力、段连续性、Mach/ISA 一致性、Landing 三重根因、单段隔离复现、三档修复对照、与 Takeoff 对照、排除数值假象 |
| B3 口径勘误/复跑/扰动 | **部分通过** | 口径勘误与复现性通过；扰动可分辨（距离有效）；但 cargo/MTOW 死参数 ⇒ 「按输入做灵敏度」不可信；公开数据校核未做（无同工况数据） |
| **737 全任务评价** | **暂不可用** | 见第 0 节三条理由 |

---

## 5 下一轮最小修复清单（不在本轮实施）

按依赖顺序，前三项必须一起做才能重跑验收：

1. **切断 Weights 覆盖**（B1）：显式设 `weights.settings.overwrite_operating_empty_weight=False`、`update_fuel_mass=False`，并按真实构型给出 OEW / 燃油装载；或走「按构型重算」的合法路径并把结果写回配置，二选一并记录。
2. **修复油箱建模**（B1）：把 `fuel_tank.internal_volume` 改为设 `lengths/widths/heights.external`（`compute_prismatic_tank_volume` 会扣 2×wall_thickness 得 `net_volume`），或直接设 `volume_properties.net_volume`；修好后校验 `max_fuel` 与 `compute_fuel_mass` 一致。
3. **修 Landing**（B2）：① `ground_velocity` 改为单参数减速律（自由度 1，如 `v(t)=v0−a·t` 或分段常减速），不再把 15 个点当自由未知量；② `ground_forces` 加 `N = max(N, 0)`；③ 真启用 `networks.fuel.reverse_thrust=True`（并确认 Turbofan 推力符号路径）；④ 给 `elapsed_time` 物理上界 [10, 60] s 作为约束或先验。
4. **补齐中间下降段**（B0）：官方版有 5 个 descent 段，仓库版只有 1 个 + approach + final_approach + level_off_touchdown，横纵向约束不同；若要作为评价器，建议统一到一套剖面定义。
5. **重建质量/载荷灵敏度通路**（B3）：让 `cargo`/`payload`/`max_takeoff` 真正进入初值链，或在文档中明确「这些字段不是自由度」并改用真正参与求解的变量（如 cruise 距离、巡航高度/速度）。

---

## 6 附录：产物索引

| 类别 | 路径 |
|---|---|
| B0 差异与运行 | `research/boeing737_official/`：`Boeing_737_800_official.py`、`official_results.pkl`、`official_segments.json`、`b0_diff.py`、`b0_focus.py`、`b0_funcmap.json`、`b0_timing.json`、`_run_official.log`、`_docs/` |
| B1 质量账 | `b1_switch_matrix_faithful.py/.json`、`b1_weights_cfg.py`、`b1_fuel_probe.py`、`research/boeing737_check/out/b1_repo_mass_chain.json` |
| B2 物理 | `b2_solver_state.py/``.json`、`b2_extract_diag.py` / `b2_allseg_diag.json`、`b2_continuity.py/.json`、`b2_Dcheck.py/.json`、`b2_landing_only.py`、`b2_landing_fix3.py` / `b2_landing_fix_rows.jsonl` |
| B3 口径/复跑/扰动 | `b3_fuel_integral2.py/.json`、`b3_rerun_official.py` / `official_results_run2.pkl`、`b3_rerun_compare.py/.json`、`b3_perturb_official.py/.jsonl` |
| 环境快照 | `env_repo.json`（89 dists）、`env_official.json`（62 dists） |
| 报告 | `report_h2_B0.md` / `B1` / `B2` / `B3` / 本文件 `report_h2_B_summary.md` |
