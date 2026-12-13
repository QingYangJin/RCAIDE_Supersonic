# Issue #23 最终验收回执（A-GO 申请）

> **状态：草稿，待 G7 Sobol 与 G8 资源实测完成后填入。**

分支 `research/fsaf-aircraft-geometry-metaopt` ｜ 基点 `72ae7f46b7ac`（#22 A2 提交）

## 1 分支 HEAD 与代码 diff

| 项 | 值 |
|---|---|
| HEAD SHA | `b1df77d8ee08`（待更新）|
| 相对 #22 A2 的 diff | 新增 23 个文件，修改 2 个（README.md、results/budget_matrix.md）|
| 运行命令 | 见 §7 |
| 环境版本 | Python 3.11.15 / RCAIDE-LEADS 1.5.0 / numpy / scipy / trimesh 5.2.2 / shapely / matplotlib |

## 2 修复前后问题对照表

见 `reports/fix_comparison.md`（逐项引用代码路径与行号）。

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

翼型 SHA256：

| 段 | SHA256 | 真实 t/c |
|---|---|---:|
| root | `66ab59db49d0c709b580e003a0888fa1fb148065d542e2fcfe3b62927bc00d3c` | 0.15374232 |
| yehudi | `6e635ae65e399706c02484b70d7ba85e476a6f0b1eb5376fac53ecca293c31b3` | 0.12572811 |
| section_2 | `284f0dd787182596d45dfe1d2707d48688f5b9fe5d871dc66f4be34028431ba1` | 0.10028694 |
| tip | `68fde1c9a9b7d3f4b78e0a9edb29060dd8bdca9627071d47ca68c9115c1c3a09` | 0.10800627 |

## 4 D01/D02/F01 巡航距离与七段结果

| 任务 | cruise_range_km | cruise_mach | 巡航段实飞 | 总空中航程 | 目标 kg | 可行 |
|---|---:|---:|---:|---:|---:|---|
| D01 | 500.0 | 0.765 | 500.0000 | 971.5491 | 3651.682 | YES |
| D02 | 950.0 | 0.795 | 950.0000 | 1425.0130 | 4966.937 | YES |
| F01 | 700.0 | 0.785 | 700.0000 | 1173.8584 | 4235.789 | YES |

## 5 物理校核数据

### 5.1 结构重量（G3）

| 任务 | W_wing kg | ΔW kg | OEW kg |
|---|---:|---:|---:|
| D01 | 4115.59 | +0.00 | 41413.0 |

响应：x5=35.5 m ⇒ ΔW=+139.49 kg；x13 k=0.90 ⇒ ΔW=+140.71 kg。

### 5.2 燃油容积（G4）

| 项 | 值 |
|---|---:|
| 净容积 | 25.3199 m³ |
| max_fuel | 18,321.5 kg |
| 装载裕度 | +3,321.5 kg |
| 冻结参数 | 弦向 [0.10,0.75]、展向 root→section_2、重力效率 0.90、网格缩放 0.85 |

### 5.3 气动有效域（G2）

压缩性阻力（Shevell/AA241），CL=0.52：

| Mach | Mcc | M/Mcc | CDc |
|---:|---:|---:|---:|
| 0.740 | 0.7351 | 1.007 | 12.69 cts |
| 0.770 | 0.7351 | 1.048 | 22.71 cts |
| 0.800 | 0.7351 | 1.088 | 39.75 cts |

**模型边界**：VLM 代理训练 Mach 网格 `[0.1,0.3,0.5,0.65,0.85,0.9,...]`，0.65 与 0.85 之间无内点。

### 5.4 配平/失速/下降段（G5）

| 项 | 状态 |
|---|---|
| 失速裕度 | x0_D01 最差 2.2126（climb_2），判据 ≥1.30 |
| 力残差 | `force_x` / `force_z` 可用 |
| **力矩配平** | **BLOCKED**：Cm ≈ +0.10~+0.19（应近 0）|
| **下降段** | **未修**：corner_span_hi 触发负推力 |

## 6 14D 扰动与联合 DOE

| 项 | 文件 |
|---|---|
| A2 扰动矩阵（45 点）| `results/a2v2_perturbation.json`、`reports/A2v2_perturbation.md` |
| 逐级门禁 | `results/g7_subspace_gates.json`、`reports/G7_subspace_gates.md` |
| Sobol DOE（128 点）| `results/g7_sobol.json`、`reports/G7_sobol.md`（待生成）|
| 可行域图 | `figures/G7_sobol_*.png/pdf`（待生成）|

## 7 新评价器完整代码

| 文件 | 说明 |
|---|---|
| `scripts/g2_evaluator.py` | 修复后评价器（model_version = g2.0.0）|
| `scripts/wing_tank.py` | 真实翼内容积 |
| `scripts/test_g2_unit.py` | 单元测试，29/29 PASS |
| `scripts/g1_bindings_v2.py` | 几何生效通道探针 |
| `scripts/a2v2_batch.py` / `a2v2_report.py` | 诊断批次与报告 |
| `scripts/g7_sobol.py` / `g7_sobol_report.py` / `g7_sobol_figs.py` | Sobol DOE |
| `scripts/g7_subspace_gates.py` | 逐级门禁 |
| `scripts/g8_concurrency.py` | 资源实测 |
| `scripts/g2_grid_sensitivity.py` / `_grid_probe.py` | 网格敏感性 |

运行命令：

```bash
PY=D:/RCAIDE/research/boeing737_official/env_off/Scripts/python.exe
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONIOENCODING=utf-8

# 单元测试
$PY scripts/test_g2_unit.py

# 单点评价
$PY scripts/g2_evaluator.py --task D01

# 诊断批次（45 点，8 并发）
$PY scripts/a2v2_batch.py

# Sobol DOE（128 点）
$PY scripts/g7_sobol.py --n 64 --tasks D01,D02 --workers 8

# 逐级门禁
$PY scripts/g7_subspace_gates.py

# 资源实测
$PY scripts/g8_concurrency.py --levels 1,2,4,8 --n 8

# 网格敏感性
$PY scripts/g2_grid_sensitivity.py
```

## 8 逐项 G0–G8 判定

| Gate | 判定 | 依据 |
|---|---|---|
| G0 任务契约 | **PASS** | 巡航误差 1e-12 km；legacy 字段拒绝；D01/D02/F01 已回归 |
| G1 几何 | **PASS** | k=1.0 逐点还原；14/14 生效通道 > 0；严格输入校验 |
| G2 气动 | **待定** | 压缩性阻力已审计；网格敏感性待跑 |
| G3 结构/质量 | **PASS** | FLOPS ΔW_wing 进入 Mission 质量（已验证 73,413.000 kg 一致）|
| G4 燃油/CG | **BLOCKED** | max_fuel 链 PASS；CG 迁移字段不存在 |
| G5 Mission | **BLOCKED** | 力矩未配平（Cm≈0.10-0.19）；下降段未修 |
| G6 数值/账本 | **PASS** | 单元测试 29/29；缓存键含模型版本与翼型指纹 |
| G7 DOE | **待定** | 逐级门禁全 PASS；Sobol 待完成 |
| G8 资源 | **待定** | 8 并发 66.48 点/h；1/2/4 并发待实测 |

**A-GO 结论：不予签署。** G4/G5 为 BLOCKED，需 Lead 决策方案；G2/G7/G8 待补完。