# G7 逐级门禁：G8 -> G10 -> G12 -> G14（Issue #23 第 8 节）

> 数据：`results/g1_bindings_v2.json`（几何生效通道）+ `results/a2v2_perturbation.json`（A2 批次 45 点）
> 四项判据：字段生效 / 几何重建 / 物理链 / 失败诊断

## 1 逐变量四项检查

| 变量 | 名称 | 生效通道（翼/段）| 主要通道 | 物理链 | 失败诊断 | 任务 d% | 结论 |
|---|---|---:|---|---|---|---:|---|
| x1 | root_chord_m | 18（12/6）| wing.S_ref,wing.AR,wing.MAC... | W_wing,max_fuel,stall_margin | OK | -0.5520% | **PASS** |
| x2 | kink_chord_m | 17（10/7）| wing.S_ref,wing.AR,wing.MAC... | W_wing,max_fuel,stall_margin | OK | -0.6101% | **PASS** |
| x3 | section2_chord_m | 17（10/7）| wing.S_ref,wing.AR,wing.MAC... | W_wing,max_fuel,stall_margin | OK | -0.2075% | **PASS** |
| x4 | tip_chord_m | 17（13/4）| wing.S_ref,wing.AR,wing.MAC... | W_wing,stall_margin | OK | +0.0430% | **PASS** |
| x5 | span_m | 18（9/9）| wing.S_ref,wing.AR,wing.S_wetted... | W_wing,max_fuel,stall_margin | OK | -1.9082% | **PASS** |
| x6 | inboard_sweep_deg | 6（4/2）| wing.ac_x,wing.LEMAC,wing.sweep_qc_eff_deg... | W_wing,stall_margin | OK | +0.1853% | **PASS** |
| x7 | outboard_sweep_deg | 5（3/2）| wing.ac_x,wing.sweep_qc_eff_deg,wing.sweep_le_eff_deg... | W_wing,stall_margin | OK | -0.0740% | **PASS** |
| x8 | kink_eta | 20（13/7）| wing.S_ref,wing.AR,wing.MAC... | W_wing,max_fuel,stall_margin | OK | -0.4492% | **PASS** |
| x9 | kink_twist_deg | 1（0/1）| yehudi.twist_deg | stall_margin | OK | -2.3008% | **PASS** |
| x10 | outboard_twist_delta_deg | 2（0/2）| section_2.twist_deg,tip.twist_deg | stall_margin | OK | -1.2717% | **PASS** |
| x11 | inboard_dihedral_deg | 3（2/1）| wing.b_total,wing.ac_z,root.dihedral_deg | stall_margin | OK | -0.0225% | **PASS** |
| x12 | outboard_dihedral_deg | 4（2/2）| wing.b_total,wing.ac_z,yehudi.dihedral_deg... | stall_margin | OK | -0.0377% | **PASS** |
| x13 | inboard_tc_scale | 7（3/4）| wing.S_wetted,wing.S_front,wing.t_c_w... | W_wing,max_fuel,stall_margin | OK | +0.6520% | **PASS** |
| x14 | outboard_tc_scale | 6（3/3）| wing.S_wetted,wing.S_front,wing.t_c_w... | W_wing,max_fuel,stall_margin | OK | +0.0688% | **PASS** |

**通道说明**：扭转（x9/x10）与上反（x11/x12）是 VLM 气动变量，作用在段级 `twist_deg` / `dihedral_deg` 字段，不改变翼级面积/展弦比，因此翼级通道数为 0 或很少。这是变量性质，不是失效。

## 2 逐级子空间门禁

| 子空间 | 维度 | 开放变量 | 全部 PASS | 弱敏感（abs d% < 0.1%）| 门禁结论 |
|---|---:|---|---:|---|---|
| G8 | 8 | x1,x2,x3,x4,x5,x6,x7,x8 | 8 / 8 | x4,x7 | **PASS** |
| G10 | 10 | x1,x2,x3,x4,x5,x6,x7,x8,x9,x10 | 10 / 10 | x4,x7 | **PASS** |
| G12 | 12 | x1,x2,x3,x4,x5,x6,x7,x8,x9,x10,x11,x12 | 12 / 12 | x4,x7,x11,x12 | **PASS** |
| G14 | 14 | x1,x2,x3,x4,x5,x6,x7,x8,x9,x10,x11,x12,x13,x14 | 14 / 14 | x4,x7,x11,x12,x14 | **PASS** |

**弱敏感变量**（x4 梢弦、x7 外翼后掠、x11 内翼上反、x12 外翼上反、x14 外翼厚度）按 Issue #23 第 2.2 节可保留。
本表已区分「几何自由度有效」（生效通道列）与「任务目标敏感」（任务 d% 列）：
弱敏感变量的生效通道数均 > 0，任务响应非零，只是幅度小。

## 3 物理链响应明细

| 变量 | dW_wing (kg) | dmax_fuel (kg) | 物理链通道 |
|---|---:|---:|---|
| x1 | -2.96 | +379.1 | W_wing,max_fuel,stall_margin |
| x2 | +5.47 | +463.1 | W_wing,max_fuel,stall_margin |
| x3 | +2.40 | +83.7 | W_wing,max_fuel,stall_margin |
| x4 | +8.46 | +0.0 | W_wing,stall_margin |
| x5 | +47.07 | +213.5 | W_wing,max_fuel,stall_margin |
| x6 | +5.50 | +0.0 | W_wing,stall_margin |
| x7 | +11.34 | +0.0 | W_wing,stall_margin |
| x8 | +0.10 | +491.9 | W_wing,max_fuel,stall_margin |
| x9 | +0.00 | +0.0 | stall_margin |
| x10 | +0.00 | +0.0 | stall_margin |
| x11 | +0.00 | +0.0 | stall_margin |
| x12 | +0.00 | +0.0 | stall_margin |
| x13 | -43.00 | +633.3 | W_wing,max_fuel,stall_margin |
| x14 | -0.40 | +33.6 | W_wing,max_fuel,stall_margin |

**注**：x6/x7（后掠）与 x4（梢弦）不改变油箱容积（容积取决于弦长分布与展长，后掠不改变展向积分）。x9-x12（扭转/上反）不改变结构重量与容积，只影响失速裕度。

## 4 未覆盖项

| 项 | 状态 |
|---|---|
| D02 任务下的全变量扰动 | 仅 4 个强敏感变量（x5/x9/x10/x13）已复核 |
| 子空间内联合采样（Sobol）| 运行中，见 `results/g7_sobol.json` |
| 跨任务敏感度排序一致性 | 仅强敏感变量已验证方向一致 |
