# G0/G0b：G14 几何变量绑定与生效链（Issue #22 · A0 门禁）

> 全部数字由 `scripts/g0_bindings.py` / `scripts/g0b_bindings.py` 从真实 RCAIDE 1.5.0 几何预处理链自动采集，未经手工转录。

## 0 结论

1. **源码声明的参考面积基准不成立**：`b=34.32`、`S=124.862`、`AR=10.18` 三者互不自洽（`b²/S = 9.4333`）。走 `geometry_preprocess_routine → wing_planform` 重算，真实值为 **S=127.5620 m²、AR=9.2336**。
2. **14 个变量中 12 个在原写法下直接生效，x13/x14 是哑变量**。经本工作修复（缩放翼型文件）后 **14/14 全部生效**。
3. **结构自重与容量链未打通**：`Fuel_Tank.volume_properties.net_volume = -8e-9 m³`，即当前构型没有任何翼内可用容积。`max_fuel` 仍是外部指定的 20,897 kg，不是几何算出来的。

## 1 参考构型 x0 的真实派生量

| 量 | 源码声明 | 几何链实算 | 差 |
|---|---:|---:|---:|
| S_ref (m²) | 124.862 | **127.5620** | +2.162% |
| AR | 10.1800 | **9.2336** | −9.29% |
| b_projected (m) | 34.320 | 34.3200 | 0 |
| b_total (m, 含上反斜长) | — | 34.4379 | — |
| c_root (m) | 7.760 | 7.7600 | 0 |
| c_tip (m) | 0.782 | 0.7820 | 0 |
| MAC (m) | 4.235 | **4.4875** | +5.96% |
| MGC (m) | — | 3.7168 | — |
| taper | 0.1000 | 0.100773 | — |
| S_wetted (m²) | 225.08 | **261.4517** | +16.1% |
| S_front (m²) | — | 16.7342 | — |
| sweep_qc_eff (deg) | 25.0 | **27.8481** | — |
| sweep_le_eff (deg) | — | 32.2099 | — |
| t/c 面积加权 | 0.1000 | **0.13963**（原始翼型） | +39.6% |
| AC (x, y, z) | — | (5.2205, 0, 0.4084) | — |
| LEMAC (m) | — | 16.9451 | — |
| max_fuel volume (m³) | — | **−8e-9** | 无 |

**自洽性检查**：几何链后 `b²/S = 9.233649`，与 `AR = 9.233649` 完全一致 → 说明几何链内部自洽，**不自洽的是源码里手写的声明值**。

## 2 段级生效字段（x0，原始翼型）

| 段 | η (%span) | root_chord% | twist (°) | dihedral (°) | sweep_qc (°) | sweep_le (°) | 翼型真实 t/c |
|---|---:|---:|---:|---:|---:|---:|---:|
| Root | 0.000 | 1.00000 | +4.0000 | +2.5000 | 28.2250 | 35.4213 | 0.153742 |
| Yehudi | 0.324 | 0.50000 | +0.04719 | +5.5000 | 25.0000 | 27.2868 | 0.125728 |
| Section_2 | 0.963 | 0.22000 | +0.00258 | +5.5000 | 56.7500 | 62.1110 | 0.100287 |
| Tip | 1.000 | 0.10077 | 0.00000 | 0.0000 | 56.7500 | 0.0000 | 0.108006 |

注意 `Section_2.sweep_qc = 56.75°` 被写进了 Tip 段（`wing_planform` 对最后一段强制继承前一段后掠），实际 Tip 的 LE 后掠被置 0。

## 3 逐变量生效通道（±10% 范围宽度扰动）

判据：对每个变量做 `base±Δ` 两次独立重跑，统计翼级 16 个派生量 + 段级 9 个字段中相对变化 > 1e-7 的通道数。

| 变量 | 名称 | 生效通道数 | 主要通道 |
|---|---|---:|---|
| x1 | root_chord_m | 18 | S, AR, MAC, MGC, taper, wetted, front, ac_x |
| x2 | kink_chord_m | 17 | S, AR, MAC, MGC, wetted, front, ac_x, ac_z |
| x3 | section2_chord_m | 17 | S, AR, MAC, MGC, wetted, front, ac_x, ac_z |
| x4 | tip_chord_m | 17 | S, AR, MAC, MGC, c_tip, taper, wetted |
| x5 | span_m | 18 | S, AR, wetted, front, b_total, ac_x, ac_z, LEMAC |
| x6 | inboard_sweep_deg | 6 | ac_x, LEMAC, sweep_qc_eff, sweep_le_eff, root.sweep |
| x7 | outboard_sweep_deg | 5 | ac_x, sweep_qc_eff, sweep_le_eff, yehudi.sweep |
| x8 | kink_eta | 20 | S, AR, MAC, MGC, wetted, front, b_total, ac_x |
| x9 | kink_twist_deg | **1** | 仅 yehudi.twist_deg |
| x10 | outboard_twist_delta_deg | **2** | 仅 section_2.twist_deg, tip.twist_deg |
| x11 | inboard_dihedral_deg | 3 | b_total, ac_z, root.dihedral |
| x12 | outboard_dihedral_deg | 4 | b_total, ac_z, yehudi.dihedral, section_2.dihedral |
| x13 | inboard_tc | **0（哑）** | — |
| x14 | outboard_tc | **0（哑）** | — |

### 3.1 为什么 x13/x14 是哑变量

`RCAIDE/Library/Methods/Geometry/Planform/wing_planform.py:99-109`：

```python
if seg.airfoil != None:
    seg.airfoil.geometry = import_airfoil_geometry(seg.airfoil.coordinate_file)
    seg.thickness_to_chord = seg.airfoil.geometry.thickness_to_chord   # ← 直接覆盖
```

写入 `segment.thickness_to_chord = 0.13` 后，几何链把它改回翼型文件里的真实值。实测：写 0.13 → 链后仍是 0.153742。

### 3.2 修复路径（已验证）

对翼型坐标文件的 y 分量做线性缩放再重新导入：

| y_scale | 导入后 t_c | 与目标比 |
|---:|---:|---:|
| 0.85 | 0.130681 | 0.8500 |
| 0.90 | 0.138368 | 0.9000 |
| 1.00 | 0.153742 | 1.0000 |
| 1.10 | 0.169117 | 1.1000 |
| 1.15 | 0.176804 | 1.1500 |

**线性关系精确成立**（ratio 与 y_scale 完全一致）。G1 评价器已采用此路径，实测：

```
x13 = 0.090 → 段 t/c = {root: 0.0899998, yehudi: 0.0900003, section_2: 0.1000000, tip: 0.1000000}
```

⇒ **G14 从 12/14 恢复为 14/14 全有效**。

## 4 子空间有效性（修复后）

| 子空间 | 维度 | 有效变量 | 哑变量 |
|---|---:|---:|---|
| G8 | 8 | 8 | — |
| G10 | 10 | 10 | — |
| G12 | 12 | 12 | — |
| G14 | 14 | **14** | — |

（修复前 G14 只有 12 个有效，见 §3 表。）

## 5 未打通的部分（必须在后续报告里如实标注）

| 项 | 现状 | 后果 |
|---|---|---|
| 翼内油箱容积 | `net_volume = -8e-9 m³` | 无法由几何算容量；`max_fuel` 仍为外部指定 20,897 kg |
| 结构重量 | 未接 FLOPS；`run_weights_analysis=False` | OEW 固定 41,413 kg，几何改变不改变重量 |
| 配平/CG | 未随几何重算 | AC 变化只影响气动，不进质量链 |
| 翼身/发动机连接 | 未随几何重算 | 发动机位置固定 |

⇒ **当前只能称「受限初步设计」，不得称完成真实几何总体设计**（Issue #22 A1 明文要求）。
