# Issue #23 最终验收回执（A-GO 申请）

**状态：G0/G1/G3/G6/G8 PASS；G2/G4/G5 BLOCKED；G7 待复核。**

分支 `research/fsaf-aircraft-geometry-metaopt` ｜ HEAD `c9a48d099641` ｜ 基点 `72ae7f46b7ac`（#22 A2 提交）

---

## 1 分支 HEAD 与代码 diff

| 项 | 值 |
|---|---|
| HEAD SHA | `c9a48d099641`（本轮补充见后续提交）|
| 相对 #22 A2 的 diff | 新增 52 个文件（脚本 17、报告 15、结果 12、图 8），修改 2 个 |
| 评价器版本 | `g2.0.0`（`scripts/g2_evaluator.py`）|
| 环境 | Python 3.11.15 / RCAIDE-LEADS 1.5.0 / trimesh 5.2.2 / scipy / shapely / matplotlib |

运行命令见 §7。

## 2 修复前后问题对照表

完整表格见 `reports/fix_comparison.md`（逐项引用代码路径与行号）。

## 3 冻结的基准飞机几何与翼型指纹

| 项 | 值 |
|---|---:|
| S_ref | 127.5620 m² |
| AR | 9.2336 |
| b | 34.320 m |
| MAC | 4.4875 m |
| taper | 0.100773 |
| S_wetted | 261.449 m² |
| LE 后掠（有效）| 32.2099° |
| t/c 面积加权 | 0.139587 |

翼型 SHA256（冻结）：

| 段 | SHA256 | 真实 t/c |
|---|---|---:|
| root | `66ab59db49d0c709b580e003a0888fa1fb148065d542e2fcfe3b62927bc00d3c` | 0.15374232 |
| yehudi | `6e635ae65e399706c02484b70d7ba85e476a6f0b1eb5376fac53ecca293c31b3` | 0.12572811 |
| section_2 | `284f0dd787182596d45dfe1d2707d48688f5b9fe5d871dc66f4be34028431ba1` | 0.10028694 |
| tip | `68fde1c9a9b7d3f4b78e0a9edb29060dd8bdca9627071d47ca68c9115c1c3a09` | 0.10800627 |

## 4 D01/D02/F01 巡航距离与七段结果

| 任务 | cruise_range_km | cruise_mach | 巡航段实飞 | 误差 | 总空中航程 | 目标 kg | 可行 |
|---|---:|---:|---:|---:|---:|---:|---|
| D01 | 500.0 | 0.765 | 500.0000 | −9.7e-13 | 971.5491 | 3651.682 | YES |
| D02 | 950.0 | 0.795 | 950.0000 | −1.8e-12 | 1425.0130 | 4966.937 | YES |
| F01 | 700.0 | 0.785 | 700.0000 | −1.1e-12 | 1173.8584 | 4235.789 | YES |

## 5 物理校核数据

### 5.1 结构重量（G3）

| 项 | 值 |
|---|---:|
| W_wing(x0) | 4,115.59 kg（FLOPS Simple）|
| ΔW(x0) | +0.00 kg（基准校准）|
| OEW(x0) | 41,413.0 kg |
| Mission 起始质量 | 73,413.000 kg（= OEW+payload+fuel，已验证一致）|

响应：x5=35.5 m ⇒ ΔW=+139.49 kg；x13 k=0.90 ⇒ ΔW=+140.71 kg。
Sobol 128 点范围：W_wing 3,665.5–4,580.0 kg，OEW 40,962.9–41,877.4 kg。

### 5.2 燃油容积（G4）

| 项 | 值 |
|---|---:|
| x0 净容积 | 25.3199 m³ |
| x0 max_fuel | 18,321.5 kg |
| x0 装载裕度 | +3,321.5 kg |
| Sobol 范围 | 12,927.1–24,391.9 kg |
| 冻结参数 | 弦向 [0.10,0.75]、展向 root→section_2、重力效率 0.90、网格缩放 0.85、密度 804 kg/m³ |

**Sobol 中 8 次 `FUEL_CAPACITY_INSUFFICIENT`**：薄翼构型压缩容积，15,000 kg 无法装载。

### 5.3 气动有效域与网格敏感性（G2）

压缩性阻力（Shevell/AA241），x0 构型，CL=0.52：

| Mach | Mcc | M/Mcc | CDc |
|---:|---:|---:|---:|
| 0.740 | 0.7351 | 1.007 | 12.69 cts |
| 0.770 | 0.7351 | 1.048 | 22.71 cts |
| 0.800 | 0.7351 | 1.088 | 39.75 cts |

**模型边界**：VLM 代理训练 Mach 网格 `[0.1,0.3,0.5,0.65,0.85,0.9,...]`，
0.65 与 0.85 之间无内点。任务 Mach 0.74–0.80 落在插值区间。

**网格敏感性实测（x0 @ D01）**：

| 算例 | 目标 kg | Δ% | 可行 | 墙钟 s |
|---|---:|---:|---|---:|
| vlm_20x10 | — | −2.3526% | **NO** | 72 |
| **vlm_30x15（基准）** | **3651.682** | **0.0000%** | **YES** | 250 |
| vlm_40x20 | 3705.471 | +1.4730% | YES | 666 |
| vlm_50x25 | 3743.895 | +2.5252% | YES | 1350 |
| npt_16 | 3651.682 | +0.0000% | YES | 252 |
| npt_24 | 3651.834 | +0.0042% | YES | 258 |
| npt_32 | 3653.273 | +0.0436% | YES | 262 |

**涡格密度未收敛**（相邻档差 1.02%–2.35%，单调上升无收敛趋势）。
每段控制点数已收敛（16→32 仅 +0.0436%）。

### 5.4 配平/失速/下降段（G5）

| 项 | 状态 |
|---|---|
| 失速裕度 | x0_D01 最差 2.2126（climb_2），判据 ≥1.30 → **PASS** |
| 力残差 | `force_x` / `force_z` 可用 |
| **力矩配平** | **BLOCKED**：Cm ≈ +0.10~+0.19（应近 0），力矩平衡未进求解 |
| **下降段** | **未修**：4 次 `THROTTLE_NEG` + `NEGATIVE_THRUST` |

## 6 14D 扰动与联合 DOE

| 项 | 点数 | 文件 |
|---|---:|---|
| A2 扰动矩阵 | 45 | `results/a2v2_perturbation.json`、`reports/A2v2_perturbation.md` |
| 逐级门禁 | 14 变量 | `results/g7_subspace_gates.json`、`reports/G7_subspace_gates.md` |
| Sobol DOE | 128 | `results/g7_sobol.json`、`reports/G7_sobol.md` |
| 网格敏感性 | 7 算例 | `results/g2_grid_sensitivity.json`、`reports/G2_grid_sensitivity.md` |
| 资源实测 | 32 点 | `results/g8_concurrency.json` |
| 可行域图 | 4 组 | `figures/G7_sobol_{objective,14d,feasible_region,chain}.{png,pdf}` |

### 6.1 Sobol 可行率

| 任务 | 点数 | 可行 | 可行率 | H5 判据（≥20%）|
|---|---:|---:|---:|---|
| D01 | 64 | 58 | 90.6% | OK |
| D02 | 64 | 57 | 89.1% | OK |
| **合计** | 128 | 115 | **89.8%** | OK |

### 6.2 失败原因分布

| 失败码 | 次数 | 占失败点 |
|---|---:|---:|
| FUEL_CAPACITY_INSUFFICIENT | 8 | 61.5% |
| THROTTLE_NEG | 4 | 30.8% |
| NEGATIVE_THRUST | 4 | 30.8% |
| FUEL_NOT_MONOTONE | 3 | 23.1% |
| THROTTLE_OVER | 3 | 23.1% |

### 6.3 可行域边界

不可行点相对可行点的均值偏移（占变量范围比例）：

| 变量 | 偏移 | 解读 |
|---|---:|---|
| x13 inboard_tc_scale | **−22.6%** | 薄翼 → 容积不足 |
| x8 kink_eta | −23.0% | KINK 靠内 |
| x1 root_chord | −18.0% | 根弦偏小 |
| x6 inboard_sweep | −15.5% | 后掠偏小 |
| x2 kink_chord | −14.1% | KINK 弦偏小 |
| x9 kink_twist | −12.6% | 扭转偏负 |

**薄翼与小弦长是主要不可行来源**（压缩油箱容积），与下降段越界叠加。

### 6.4 逐级门禁

| 子空间 | 维度 | 全部 PASS | 弱敏感变量 | 结论 |
|---|---:|---:|---|---|
| G8 | 8 | 8/8 | x4, x7 | **PASS** |
| G10 | 10 | 10/10 | x4, x7 | **PASS** |
| G12 | 12 | 12/12 | x4, x7, x11, x12 | **PASS** |
| G14 | 14 | 14/14 | x4, x7, x11, x12, x14 | **PASS** |

## 7 新评价器完整代码

| 文件 | 说明 |
|---|---|
| `scripts/g2_evaluator.py` | 修复后评价器（44,071 B）|
| `scripts/wing_tank.py` | 真实翼内容积 |
| `scripts/test_g2_unit.py` | 单元测试 **29/29 PASS** |
| `scripts/g1_bindings_v2.py` | 几何生效通道探针 |
| `scripts/a2v2_batch.py` / `a2v2_report.py` | 诊断批次与报告 |
| `scripts/g7_sobol.py` / `g7_sobol_report.py` / `g7_sobol_figs.py` | Sobol DOE |
| `scripts/g7_subspace_gates.py` | 逐级门禁 |
| `scripts/g8_concurrency.py` | 资源实测 |
| `scripts/g2_grid_sensitivity.py` / `_grid_probe.py` | 网格敏感性（已跑，判定未收敛）|

```bash
PY=D:/RCAIDE/research/boeing737_official/env_off/Scripts/python.exe
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONIOENCODING=utf-8

$PY scripts/test_g2_unit.py                    # 单元测试
$PY scripts/g2_evaluator.py --task D01         # 单点评价
$PY scripts/a2v2_batch.py                      # 45 点诊断批次
$PY scripts/g7_sobol.py --n 64 --tasks D01,D02 --workers 8
$PY scripts/g7_sobol_report.py && $PY scripts/g7_sobol_figs.py
$PY scripts/g7_subspace_gates.py               # 逐级门禁
$PY scripts/g8_concurrency.py --levels 1,2,4,8 --n 8
$PY scripts/g2_grid_sensitivity.py             # 网格敏感性
```

## 8 逐项 G0–G8 判定

| Gate | 判定 | 依据 |
|---|---|---|
| G0 任务契约 | **PASS** | 巡航误差 1e-12 km；legacy 字段拒绝；D01/D02/F01 已回归 |
| G1 几何 | **PASS** | k=1.0 逐点还原；14/14 生效通道 > 0；严格输入校验 |
| G2 气动 | **BLOCKED** | 涡格密度未收敛（−2.35%~+2.53%）；**噪声 > 12/14 变量信号** |
| G3 结构/质量 | **PASS** | FLOPS ΔW_wing 进入 Mission 质量（73,413.000 kg 一致）|
| G4 燃油/CG | **BLOCKED** | max_fuel 链 PASS（8 次容量不足如实登记）；**CG 迁移字段不存在** |
| G5 Mission | **BLOCKED** | 逐发动机/失速/连续性 PASS；**力矩未配平 + 下降段未修** |
| G6 数值/账本 | **PASS** | 单元测试 29/29；缓存键含模型版本与翼型指纹 |
| G7 DOE | **待复核** | 逐级门禁全 PASS、Sobol 89.8% 可行；但**敏感度结论建立在未收敛网格上** |
| G8 资源 | **PASS** | 四档并发实测：单点 151.5 s，8 并发 63.70 点/h；加速比 2.68×；无停机触发 |

**A-GO 结论：不予签署。**

阻塞项：
1. **G4 CG 迁移** —— `conditions.weights.vehicle` 无 `center_of_gravity` 字段，需选方案 A（自行实现 CG 合成）或 B（标注未纳入）。
2. **G5 力矩配平** —— Cm ≈ +0.10~+0.19，力矩平衡未进求解，需选方案 A（启用 stability）/ B（标注仅力平衡）/ C（平尾配平修正）。
3. **G5 下降段** —— 下降段速度规则与几何解耦，需选方案 A（保留不可行）/ B（油门下限 + 下降率放开）/ C（下降率按几何统一调整）。

4. **G2 网格未收敛** —— 需选方案 A（加密网格，吞吐降至 23.9 点/h）/ B（Richardson 外推）/ C（缩小 Mach 域）/ D（换气动模型）。
5. **G7 结论待复核** —— 敏感度排序在网格收敛后需重新确认。

---

## 9 契约变更（需确认）

**x13/x14 从「绝对 t/c」改为「厚度缩放系数」**：基准 1.00 = 原始翼型文件，范围 0.85–1.20。

理由：实测翼型真实 t/c 为 root 0.15374 / yehudi 0.12573 / section_2 0.10029 / tip 0.10801，
其中 root 与 yehudi 落在 #22 A0 声明范围 [0.09, 0.13] **之外**，原定义物理上无法实现。
Issue #23 §2.3 要求「k=1.0 必须还原原始翼型文件几何」，故按该要求重定义。