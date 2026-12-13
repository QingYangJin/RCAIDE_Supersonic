# Issue #23 交付索引：14D 机翼优化评价器基础修复与 A-GO 验收

分支 `research/fsaf-aircraft-geometry-metaopt` ｜ 基点 `72ae7f46b7ac`（#22 A2 提交）｜ 更新 2026-12-13

## 状态

**A-GO 尚未签署。** G0/G1/G3/G4/G5/G6 已有修复与证据；G2/G7 部分完成；G8 待 Sobol 后实测。

## 目录

| 目录 | 内容 |
|---|---|
| `scripts/` | 评价器、探针、批次脚本、单元测试 |
| `reports/` | 审计报告、修复对照表、诊断验证报告 |
| `results/` | 机读结果 JSON、账本、缓存、预算矩阵 |
| `environment/` | 资源与环境清单 |

## 核心文件

| 文件 | 说明 |
|---|---|
| `scripts/g2_evaluator.py` | **修复后评价器**（model_version = g2.0.0）|
| `scripts/wing_tank.py` | 真实翼内可用容积（规避 RCAIDE MultiPolygon 缺陷）|
| `scripts/test_g2_unit.py` | 单元测试，29/29 PASS |
| `scripts/a2v2_batch.py` | A2/G7 诊断批次 |
| `scripts/a2v2_report.py` | 诊断报告生成 |
| `scripts/g7_sobol.py` | Sobol 联合采样 |
| `scripts/g8_concurrency.py` | 资源实测 |
| `reports/A0_source_audit.md` | RCAIDE 可用物理模型盘点 |
| `reports/fix_comparison.md` | 修复前后问题对照表（含代码行号）|
| `reports/A2v2_perturbation.md` | A2/G7 诊断验证报告 |
| `results/a2v2_perturbation.json` | 45 点原始数据 |
| `results/budget_matrix.md` | 修复后分阶段预算矩阵 |

## 三条最重要的结论

1. **Issue #23 的 P0 修复全部有现成 RCAIDE 模型可用**，不需要自建经验公式：
   跨声速压缩性阻力（Shevell/AA241）、FLOPS 机翼重量、Integral_Tank 翼内容积、CLmax 失速估计均已存在。
   原 g1 评价器的问题不是「RCAIDE 没有模型」，而是「没用上」。

2. **吞吐翻倍：32.33 → 66.48 点/小时**。原因不是优化，是任务语义修正——
   巡航段 distance 直接给定后，内部 Mission 调用从 2 次降到 1 次。
   P2 全量估算从 35.6 天降到 17.3 天，**但仍不可行**。

3. **下降段缺陷在边界仍会触发**：corner_span_hi（展长取上界 36 m）判不可行
   （`THROTTLE_NEG(-0.0014)`、`NEGATIVE_THRUST(-155.00)`）。
   下降段速度规则与几何解耦的问题**未修**。

## 与 #22 旧结果的关系

| 项 | #22（g1 评价器）| #23（g2 评价器）|
|---|---|---|
| 任务语义 | `range_km` = 总空中航程，循环配平 | `cruise_range_km` 显式，巡航段直接给定 |
| 基准几何 | S=127.5620, AR=9.2336 | 同（未变）|
| 翼型厚度 | y 全体缩放（污染弯度 10%）| 保弯度缩放（k=1.0 逐点还原）|
| OEW | 固定 41,413 kg | FLOPS 翼重驱动 ΔW_wing(x) |
| max_fuel | 外部固定 20,897 kg | 真实翼内容积 25.32 m³ → 18,321 kg |
| 失速判据 | TAS ≥ 100 m/s | CLmax/CL ≥ 1.30 |
| 缺失字段 | 填零继续 | 显式 `FAIL_*` |
| x0@D01 目标 | 2319.667 kg（总航程 500 km）| **3651.682 kg（巡航 500 km）** |

**注意**：两个数字不可直接比较。#22 的 D01 是「总空中航程 500 km」，
#23 的 D01 是「巡航段 500 km」，总空中航程 971.55 km。
#22 的 A2 31 点按 Issue #23 §1.1 只保留为 legacy 总航程诊断数据，不计入正式门禁。

## 契约变更（需 Lead 确认）

**x13/x14 从「绝对 t/c」改为「厚度缩放系数」**：基准 1.00 = 原始翼型文件，范围 0.85–1.20。

理由：实测翼型真实 t/c 为 root 0.15374 / yehudi 0.12573 / section_2 0.10029 / tip 0.10801，
其中 root 与 yehudi 落在 #22 A0 声明范围 [0.09, 0.13] **之外**，原定义物理上无法实现。
Issue #23 §2.3 要求「k=1.0 必须还原原始翼型文件几何」，故按该要求重定义。

## 未修复（明确登记）

| 项 | 影响 |
|---|---|
| 下降段速度规则与几何解耦 | 边界构型仍可能判不可行 |
| 发动机/挂架位置不随机翼变化 | 展长/弦长改变时挂架间隙未校核 |
| VLM 代理在 M 0.65–0.85 无训练内点 | 任务 Mach 0.74–0.80 落在插值区间，需网格敏感性验证 |
| 配平力矩残差未检查 | 只检查 force_x/force_z 收敛 |
| CG 随燃油消耗迁移未追踪 | 只记录油箱初始 CG |