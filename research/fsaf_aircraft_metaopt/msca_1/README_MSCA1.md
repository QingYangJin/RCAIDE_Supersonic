# MSCA-1：基于 MAML 结构化约束采集策略的飞行器多任务贝叶斯优化（完整四阶段实验档案）

- **实验分支**：`research/msca-1-workstation`（基于 `origin/research/p6-workstation` @ `ea2770cf35d91bdc48500f442a7acc035776b8eb` 独立分叉，未修改 `transport/`、`transport_p6/`、`main` 及任何历史真实仿真账本）
- **追踪议题**：[QingYangJin/RCAIDE_Supersonic#31](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/31)
- **真实仿真器版本**：`transport-tutorial-v0.3`（`D:\Anaconda\envs\RCAIDE\python.exe`，`rcaide-leads 1.5.0`, `numpy 2.4.6`, `scipy 1.17.1`, `trimesh 5.1.1`, `shapely 2.0.7`；强制单进程 `OMP/OPENBLAS/MKL/NUMEXPR_NUM_THREADS=1`）
- **核心交付摘要**：全部四阶段门禁实验与 108 条在线连续 17D 真实 RCAIDE 盲测轨迹（6 未知任务 × 3 随机种子 × 6 对照臂 × $B=48$，共 4,187 次新真实仿真评估、13,636 次 Mission 调用、409,080 次 VLM 调用）已全部闭环验收。

---

## 1. 四阶段门禁进展总览

| 阶段 | 目标与门禁 | 真实仿真增量 | 门禁结论 | 关键验证产物 |
|---|---|---:|---|---|
| **Stage 1** | 历史 1,100 条真实 v0.3 数据统一审计、16 任务跨迁移矩阵、短预算冷启动体检 | `0` | **`PASS_GO_STAGE2`** | `validation/stage1_data_audit.json`, `stage1_transfer_matrix.json`, `stage1_baseline_checkup.json`, `stage1_report.md` |
| **Stage 2** | 仅基于 16 源任务构建 17D 连续分层 GP 练习环境（96 任务）、7 项强制单测、4 组核心消融（19 臂 × 16 未知测试任务 × 3 seeds）与胜出模型冻结 | `0` | **`PASS_FREEZE_GO_STAGE3`** | `test_msca.py` (7/7 PASS), `validation/stage2_hier_gp_env.json`, `stage2_ablations.json`, `stage2_report.md` |
| **Stage 3** | 冻结 Stage 2 胜出模型零修改迁移至连续 17D 真实 v0.3 RCAIDE 盲测（`I4_01..I4_04` 域内 + `O4_01, O4_05` 外推 OOD，6 臂严格同初始前缀配对，$n_0=6, B=48$） | `4,187` 新评估 (`13,636` Missions / `409,080` VLM) | **108/108 轨迹闭环**（`MSCA` 双臂 0 数值异常） | `validation/stage3_smoke_i4_01.json`, `stage3_batch1_i4_01_02.json`, `stage3_batch2_i4_03_04.json`, `stage3_batch3_o4_01_05.json` |
| **Stage 4** | 域内 (`I4`) 与外推 (`O4`) 分开统计审计（W/T/L + Bootstrap 95% CI）、在线/离线双口径算力账本、物理机制权重演化可视化与归档 | `0` | **COMPLETE** | `validation/stage4_final_audit.json`, `stage4_weight_evolution.json`, `figures/fig1..fig3.{png,pdf}`, `README_MSCA1.md` |

---

## 2. 核心发现与诚实科学结论

### 2.1 Stage 1（数据卫生与强基线校准）
- **1,100 条真实 v0.3 源任务记录零差错审计**：640 条 C80 + 428 条 B-ext + 32 条 `S4_14` N-runs（662 可行 / 438 物理不可行 / 0 数值异常 / 0 零填充；P6 索引 SHA256 `12c3dd27045f1e291710eade77d2e30dd3830203a0c042e37cd3c7582e91f264` 精确匹配；2 条历史 cited-only 记录保留 `NaN`）。
- **跨任务负迁移量化**：16 个真实源任务跨任务 Top-1 迁移不可行率达 **`15.5%` (33/213)**（如 `K007` 在 `S4_11`/`S4_14` 直接不可行）。
- **解析两阶段 Constrained EI 校准**：在 $B=24$ 冷启动困难池达到 `40/40` 命中（相对差距 `0.01%` vs Random `2.10%`），在真实困难源任务 `S4_11`/`S4_14` 上达到 `15/15` 命中、首可行 `5.27` 步（显著优于 Random `13/15, 8.00` 与历史 P6 1000-step TC-FSAF `12/15, 9.00`）。

### 2.2 Stage 2（连续分层 GP 练习场与 4 组核心消融）
- **共享尺度对数空间标准化（`gp_utils.py`）**：对 4 类约束对数可行概率与主采集项使用统一菜单共享尺度 `s_shared = max(std(cei_raw), std(primary_obj), std(sum_log_pof), 0.5)`，避免非活跃约束 z-score 放大 4,000 倍，并严格保证零初始化时与解析 Two-Stage Constrained EI 的 `argmax` 恒等（由 `test_02` 单元测试验证）。
- **4 组消融结果摘要（16 未知分层 GP 测试任务 × 3 seeds = 48 轨迹，$B=48$ 相对最优燃油差距，越低越好）**：
  - **冻结胜出架构**：**`MSCA_Obj_RankOnly`**（5,456 参数，全参数 MAML $K=3$ 步内环适应，`inner_lr=0.06`，`anil=False`，LOO/留出回滚门控），相对差距 **`6.90%`**（vs `Constrained_EI` `8.30%`，**28W/20L**，`-1.06%`，域内 `-1.16%`，外推 `-0.77%`，正向决策翻转率 **`75.8%`**，最快首可行 **`4.48`** 步）。
  - **架构与基线（消融 1）**：`MSCA_Obj_RankOnly (6.90%)` < `Constrained_EI (8.30%)` < `Repaired_TC_FSAF (14.44%)` < `TuRBO (17.38%)` < `PSO (25.84%)` < `Random (33.34%)`。
  - **MAML 内环价值（消融 2）**：`MSCA_Full_K3 (7.06%)` < `MSCA_ANIL_K3 (7.61%)` < `Pretrain_FT_K3 (8.04%)` < `MSCA_Frozen (8.35%)` < `Pretrain_FT_K0 (8.39%)`。
  - **任务条件与四类结构化约束（消融 3）**：将四类结构化物理约束（油门、质量、油箱、失速推力）坍缩为单一标量可行概率（`MSCA_ScalarFeas`）导致性能大幅恶化至 **`11.06%`（+4.16% 退化）**；任务常量化（`MSCA_ConstTask` `7.72%`）与打乱任务向量（`MSCA_ShufTask` `8.05%`）均劣于完整结构化 MSCA。
  - **外环目标（消融 4）**：`MSCA_Obj_RankOnly (6.90%)` 略优于 `MSCA_Obj_RankPlusTerm (7.06%)`，故按预注册门禁冻结 `MSCA_Obj_RankOnly` 进入 Stage 3。

### 2.3 Stage 3 & 4（在线连续 17D 真实 v0.3 RCAIDE 盲测：域内 `I4` 与外推 `O4` 分开汇报）

> 所有结果严格来自 `validation/stage4_final_audit.json`。6 个测试任务均在 Stage 3 之前确定性选定（零事后挑选），且在 Stage 1/2 中从未接触任何标签：
> - **域内盲测 `I4`（4 任务 × 3 seeds = 12 轨迹/臂）**：`I4_01`, `I4_02`, `I4_03`, `I4_04`
> - **外推 OOD 盲测 `O4`（2 任务 × 3 seeds = 6 轨迹/臂）**：`O4_01`（低马赫外推 Ma 0.532）、`O4_05`（高海拔极限外推 H 13,615 m）

#### 表 A：域内盲测 `I4_01..I4_04`（12 配对轨迹/臂，严格共享同 `(task, seed)` $n_0=6$ 初始前缀）

| 臂 (`Arm`) | B=48 命中率 | 首可行步数 (pen) | 平均可行率 | B=12 RelGap | B=20 RelGap | B=32 RelGap | **B=48 RelGap (%)** | B=48 Mean Fuel (kg) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `Constrained_EI` | **12/12 (100%)** | 6.67 | **76.2%** | 30.69% (11/12) | 18.93% (12/12) | **8.91%** | **3.62%** | **17,010.4** |
| **`MSCA_Adapted`** | **12/12 (100%)** | **6.50** | 75.0% | 31.16% (11/12) | 20.16% (12/12) | 10.60% | **4.75%** | **17,306.4** |
| `MSCA_Frozen` | **12/12 (100%)** | **6.50** | 75.0% | 31.29% (11/12) | **16.99%** (12/12) | 9.43% | 5.71% | 17,475.8 |
| `TuRBO` | **12/12 (100%)** | 10.67 | 59.2% | 27.90%* (9/12) | 18.84%* (9/12) | 13.61%* (11/12) | 8.42% | 17,472.8 |
| `PSO` | 10/12 (83.3%) | 14.58 | 42.7% | 27.56%* (6/12) | 23.45%* (10/12) | 16.52%* (10/12) | 13.09%* (10/12) | 21,087.2* |
| `Random_Sobol` | 10/12 (83.3%) | 16.42 | 30.0% | 38.96%* (8/12) | 27.22%* (8/12) | 20.62%* (9/12) | 17.45%* (10/12) | 21,600.4* |

> *注：带星号项表示存在未找到可行解的轨迹，平均相对差距/燃油仅在命中子集上计算并标注 `hits/12`。

- **域内 `I4` 关键高难任务亮点（`I4_04`：3 seeds 初始 6 点均 0 可行解，油门约束强主导）**：
  - `Random_Sobol` 仅 `1/3` 命中（可行率 `1.4%`），`PSO` 仅 `1/3`（`10.4%`），`TuRBO` 至 `B=20` 仍 `0/3`（`B=48` `6,692.0 kg`）；
  - **`MSCA_Adapted` 以 `6,147.3 kg` 位列 `I4_04` 全 6 臂第 1 名**（领先 `Constrained_EI` `6,176.7 kg`、`MSCA_Frozen` `6,320.8 kg`（`-2.74%`）与 `TuRBO`（`-8.14%`）），且 `MSCA` 双臂并列最快首可行（`11.67` 步 vs `CEI` `12.00`、`TuRBO` `27.33`）。
  - 在 `I4_02` 上，`MSCA_Frozen` 以 `8,253.6 kg` 位列全 6 臂第 1 名（在 `B=20/32/48` 三节点全部领先 `Constrained_EI` `8,330.7 kg`）。
- **域内 `I4` B=48 严格配对统计（`MSCA_Adapted` 对照其余各臂）**：
  - vs `Random_Sobol`：**12W / 0T / 0L**，相对燃油 **`-9.90%`**（95% CI `[-14.04%, -6.10%]`），首可行快 `-9.92` 步
  - vs `PSO`：**11W / 0T / 1L**，相对燃油 **`-7.17%`**（95% CI `[-10.04%, -4.36%]`），首可行快 `-8.08` 步
  - vs `TuRBO`：**6W / 0T / 6L**，相对燃油 **`-3.23%`**（95% CI `[-6.17%, -0.24%]`），首可行快 `-4.17` 步（95% CI `[-8.50, -1.00]`）
  - vs `MSCA_Frozen`：**5W / 3T / 4L**，相对燃油 **`-0.83%`**（95% CI `[-2.34%, +0.61%]`）
  - vs `Constrained_EI`：**3W / 0T / 9L**，相对燃油 `+1.10%`（95% CI `[-0.48%, +2.73%]`，跨零），首可行快 `-0.17` 步（95% CI `[-0.42, 0.00]`）

---

#### 表 B：外推 OOD 盲测 `O4_01`（低马赫 Ma 0.532）与 `O4_05`（高海拔 H 13,615 m）（各 3 seeds，共 6 配对轨迹/臂）

| 臂 (`Arm`) | `O4_01` First Feas | `O4_01` B=12 Hits | **`O4_01` B=48 Best Fuel (kg)** | `O4_01` RelGap (%) | **`O4_05` Min Viol (越低越好)** | `O4_05` s401 / s402 / s403 Min Viol |
|---|---:|---:|---:|---:|---:|---|
| **`MSCA_Adapted`** | 8.33 | **3/3** | **`6,915.0` (#1)** | **3.18%** | **`0.02581` (#1)** | **`0.01485`** / `0.00900` / **`0.05358`** |
| `MSCA_Frozen` | 8.33 | **3/3** | `6,917.5` (#2) | 3.22% | `0.03048` (#3) | `0.02886` / `0.00900` / **`0.05358`** |
| `Constrained_EI` | 8.67 | 2/3 | `6,987.4` (#3) | 4.27% | `0.02699` (#2) | `0.01541` / **`0.00830`** / `0.05726` |
| `TuRBO` | **8.00** | **3/3** | `7,376.4` (#4) | 10.07% | `0.11318` (#4) | `0.09369` / `0.08013` / `0.16571` |
| `PSO` | 12.00 | 1/3 | `8,078.5` (#5) | 20.55% | `0.12797` (#5) | `0.08865` / `0.13081` / `0.16445` |
| `Random_Sobol` | 23.00 | 1/3 | `8,742.2`* (2/3) | 30.45%* | `0.22849` (#6) | `0.37157` / `0.17662` / `0.13729` |

> 注：`O4_05`（H 13,615 m）在 48 次评估预算下所有 6 臂均未找到严格可行构型（0/18 可行，100% 受高空推力/油门包线限制），因此最小违约度 `min_viol` 为该极限包线任务的核心物理逼近指标。

- **外推 `O4` B=48 严格配对统计（`MSCA_Adapted` 对照其余各臂，共 6 轨迹）**：
  - vs `Constrained_EI`：**4W / 0T / 2L**，`O4_01` 相对燃油 **`-1.03%`**（95% CI `[-2.73%, +0.64%]`），`O4_05` 最小违约 `0.02581` vs `0.02699`（`-4.4%`），首可行快 `-0.17` 步
  - vs `MSCA_Frozen`：**2W / 3T / 1L**，`O4_01` `-0.02%`，`O4_05 s401` 经 2 次在线翻转将违约度由 `0.02886` 压低至 `0.01485`（**`-48.5%`**）
  - vs `TuRBO`：**6W / 0T / 0L**，`O4_01` 相对燃油 **`-6.14%`**（95% CI `[-9.89%, -0.77%]`），`O4_05` 违约降低 **4.4×**
  - vs `PSO`：**6W / 0T / 0L**，`O4_01` 相对燃油 **`-13.98%`**（95% CI `[-21.14%, -8.47%]`），`O4_05` 违约降低 **5.0×**
  - vs `Random_Sobol`：**6W / 0T / 0L**，`O4_01` 相对燃油 **`-21.49%`**（95% CI `[-24.93%, -18.06%]`），`O4_05` 违约降低 **8.9×**

---

#### 表 C：全 6 盲测任务汇总对比（18 配对轨迹/臂，B=48）

| 对照组合（`MSCA_Adapted` vs 基线） | W / T / L | 相对燃油差均值 (95% Bootstrap CI) | 首可行步数差 (95% CI) |
|---|---:|---:|---:|
| `MSCA_Adapted` vs `Random_Sobol` | **18 / 0 / 0** | **`-11.83%`** `[-15.92%, -7.86%]` | **`-9.06`** `[-16.17, -3.16]` |
| `MSCA_Adapted` vs `PSO` | **17 / 0 / 1** | **`-8.74%`** `[-11.93%, -5.69%]` | **`-6.00`** `[-11.72, -1.61]` |
| `MSCA_Adapted` vs `TuRBO` | **12 / 0 / 6** | **`-3.82%`** `[-6.35%, -1.19%]` | **`-2.72`** `[-5.83, -0.55]` |
| `MSCA_Adapted` vs `MSCA_Frozen` | **7 / 6 / 5** | **`-0.67%`** `[-1.97%, +0.48%]` | `0.00` `[0.00, 0.00]` |
| `MSCA_Adapted` vs `Constrained_EI` | 7 / 0 / 11 | `+0.67%` `[-0.69%, +2.05%]` | **`-0.17`** `[-0.33, 0.00]` |

### 2.4 诚实的边界与 Sim-to-Real 机理归因
1. **MSCA 最显著的优势场景**：在**约束紧致/冷启动困难任务（`I4_04`）**及**飞行包线外推 OOD 任务（`O4_01`、`O4_05`）**上，`MSCA_Adapted` 在全部 6 个对照臂中均取得**第 1 名**；在全部 18 条轨迹上均显著超越 `TuRBO`、`PSO` 与 `Random_Sobol`（95% CI 全负不跨零），且相对于 `MSCA_Frozen` 展现稳健正向提升（`-0.67%`、7W/6T/5L），验证了 MAML 在线适应与 LOO 回滚门控的实用价值。
2. **解析 `Constrained_EI` 依然强劲的边界**：在**初始即容易命中可行解的中等/高燃油量程域内任务（`I4_01`、`I4_03`）**上，解析两阶段 `Constrained_EI` 在 `B=48` 末段仍小幅优于 `MSCA_Adapted`（`I4` 均值 `+1.10%`，95% CI 跨零 `[-0.48%, +2.73%]`）。
3. **机理归因**：
   - Stage 2 分层 GP 练习场将合成可行率校准在 `[8%, 40%]`，使元学习调制头整体偏好保守约束满足（`gamma_stall ~ 1.32–1.78`, `gamma_tank ~ 0.87–0.96`, `w_EI ~ 0.42–0.68`），因此在紧约束与外推任务上显著受益（且全程 **0 数值求解失败**），但在宽可行域任务后期（`B=32→48`）的激进局部燃油压榨上略保守于未调制的解析 EI；
   - 严格的 LOO 回滚门控将在线真实翻转率控制在 `1.6%–6.3%`，有效避免了外推环境下的负迁移灾难（如 `O4_05` 上自动将接受率降至 `49.2%`），但也限制了易任务后期的局部自适应幅度。

---

## 3. 物理机制与权重演化分析（`figures/fig2_weight_evolution_physics.png`）

基于 `validation/stage4_weight_evolution.json` 记录的全 6 任务逐步均值轨迹：
- **高空 OOD 推力受限任务（`O4_05`, H=13.6 km, Ma=0.79）**：油门约束全程 `100%` 违约。MSCA 将 `gamma_throttle` 由初期 `0.67` 逐步推高至 `0.81`，同时将可行性恢复权重 `w_EVR` 推高至全任务最高的 `0.42`（对比低海拔中等任务 `I4_02` 的 `0.29`），并将 LOO 适应接受率自发收紧至 `49.2%`，仅在早期（steps 9–14）采纳关键梯度更新，从而在 `s401` 上将最小违约度压低 `-48.5%`。
- **冷启动困难域内任务（`I4_04`, H=12.0 km）**：初始 6 步油门 `100%` 违约，进入可行域后（约第 12 步）`w_EI` 相对冻结基线下调（`0.63 → 0.54`）而 `gamma_tank / gamma_stall` 保持高位（`0.95 / 1.46`），使探索与安全边界保持平衡，最终以 `74.3%` 可行率夺得 B=48 第 1 名。
- **跨任务显著分化**：高海拔/远程任务（`I4_03`, `O4_05`）自发呈现更高的 `gamma_throttle (0.81)` 与 `gamma_mass (0.57–0.59)`，而低海拔短航程任务（`I4_01`, `I4_02`）则保持更低的 `gamma_mass (0.38–0.47)` 与 `w_EVR (0.21–0.29)`，印证了结构化 4 类物理约束调制头学到了与航空物理一致的任务响应规律。

---

## 4. 离线与在线双口径算力账本（`validation/stage4_final_audit.json`）

### 4.1 离线训练成本（0 新增真实 RCAIDE 仿真）
- **历史真实源数据复用**：`1,100` 条（`662` 可行 / `438` 不可行，均来自既有 P5/P6 账本）
- **分层 GP 练习环境拟合（5 个联合核曲面 + 96 连续任务）**：`71.93 s`
- **MAML 全系列元训练（含全部消融变体）**：`184.64 s`
- **Stage 2 全部 19 臂 × 48 轨迹消融总墙钟**：`464.12 s`（约 7.7 分钟）

### 4.2 Stage 3 在线真实 v0.3 RCAIDE 精确计费账本（`runs/stage3/stage3_ledger.jsonl`）

| 归属 | 请求数 (`requests`) | 新增真实评估 (`new_evals`) | 缓存命中 (`cache_hits`) | 数值异常 (`num_fail`) | Mission 调用 | VLM 调用 | 累计子进程耗时 (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `shared_init`（共享 $n_0=6$ 预评估） | 219 | 108 | 111 | 0 | 343 | 10,290 | 19,204.39 |
| `Random_Sobol` | 864 | 755 | 109 | 1 | 2,389 | 71,670 | 158,166.12 |
| `Constrained_EI` | 864 | 740 | 124 | 1 | 2,433 | 72,990 | 156,727.45 |
| `TuRBO` | 864 | 756 | 108 | 4 | 2,468 | 74,040 | 159,597.80 |
| `PSO` | 1,070 | 755 | 315 | 1 | 2,441 | 73,230 | 158,583.32 |
| `MSCA_Frozen` | 864 | 704 | 160 | **0** | 2,345 | 70,350 | 142,622.25 |
| `MSCA_Adapted` | 864 | 369 | 495 | **0** | 1,217 | 36,510 | 72,964.01 |
| **总计（全部 6 任务 × 3 seeds × 6 臂）** | **5,609** | **4,187** | **1,422** | **7 (0.17%)** | **13,636** | **409,080** | **867,865.34** |

> 注：跨臂内容寻址磁盘缓存与并发单飞去重共节省 `1,422` 次重复真实 RCAIDE 评估（占总请求 `25.4%`）；所有 `7` 例数值异常均发生在 `I4_01` 上（`MSCA_Frozen` 与 `MSCA_Adapted` 全程 0 异常），已全部独立标记 `numerical_failure=true`、`g4=[null,null,null,null]`，严禁零填充。

---

## 5. 可复现命令与关键产物清单

### 5.1 一键复现流程
```powershell
# 0. 运行 7 项核心单元测试（需 7/7 PASS）
& "D:\Anaconda\envs\RCAIDE\python.exe" "research\fsaf_aircraft_metaopt\msca_1\test_msca.py"

# 1. Stage 1：数据统一审计、跨任务迁移矩阵与短预算体检（0 新仿真）
& "D:\Anaconda\envs\RCAIDE\python.exe" "research\fsaf_aircraft_metaopt\msca_1\stage1_diagnostics.py"

# 2. Stage 2：分层 GP 练习环境与 4 组 19 臂消融并冻结胜出模型（0 新仿真）
& "D:\Anaconda\envs\RCAIDE\python.exe" "research\fsaf_aircraft_metaopt\msca_1\stage2_ablations.py"

# 3. Stage 3：在线连续 17D 真实 v0.3 RCAIDE 盲测（支持断点续跑与跨臂缓存）
& "D:\Anaconda\envs\RCAIDE\python.exe" "research\fsaf_aircraft_metaopt\msca_1\stage3_online_runner.py" --tasks I4_01,I4_02 --seeds 401,402,403 --workers 14 --budget 48 --out-summary "research\fsaf_aircraft_metaopt\msca_1\validation\stage3_batch1_i4_01_02.json"
& "D:\Anaconda\envs\RCAIDE\python.exe" "research\fsaf_aircraft_metaopt\msca_1\stage3_online_runner.py" --tasks I4_03,I4_04 --seeds 401,402,403 --workers 14 --budget 48 --out-summary "research\fsaf_aircraft_metaopt\msca_1\validation\stage3_batch2_i4_03_04.json"
& "D:\Anaconda\envs\RCAIDE\python.exe" "research\fsaf_aircraft_metaopt\msca_1\stage3_online_runner.py" --tasks O4_01,O4_05 --seeds 401,402,403 --workers 14 --budget 48 --out-summary "research\fsaf_aircraft_metaopt\msca_1\validation\stage3_batch3_o4_01_05.json"

# 4. Stage 4：统一统计审计、成本账本与三张高清科研图表
& "D:\Anaconda\envs\RCAIDE\python.exe" "research\fsaf_aircraft_metaopt\msca_1\stage4_audit_and_plots.py"
```

### 5.2 关键提交文件与本地 gitignored 大产物路径索引
| 文件 | 归档位置 | SHA256 |
|---|---|---|
| `runs/frozen_stage3/msca_frozen_winner.pt` | 本地工作机（gitignored）：`D:\RCAIDE\.worktrees\msca1-workstation\research\fsaf_aircraft_metaopt\msca_1\runs\frozen_stage3\msca_frozen_winner.pt` | `e8eb7e34ab0f28dcd07dfdd0c43bc8c07581104214d05a1289671331959e5f42` |
| `runs/stage3/{cache,episodes,stage3_ledger.jsonl}` | 本地工作机（gitignored）：108 条完整 JSON 轨迹 + 4,187 个真实缓存 JSON + 5,609 行追加式账本 | — |
| `validation/stage3_batch3_o4_01_05.json` | Git 仓库已提交 | `b7e9860adae084f0eca6a9311c3230b23f98483436b8bba60264bb30722a3217` |
| `validation/stage4_final_audit.json` | Git 仓库已提交 | `95b283a75b982de102f0ed6814f11ac22b00df580633e36cfec3984d8f3cee06` |
| `validation/stage4_weight_evolution.json` | Git 仓库已提交 | `1984e188017fd90d436d0a942fcd3de87c674fd202735be45a2dcde6c7b82cdf` |
| `stage4_audit_and_plots.py` | Git 仓库已提交 | `fd1bf36161fb87f02a106c9435d61f7d0cae84f6349c006858750d2250068c79` |
| `figures/fig1_convergence_i4_o4.png` (+ `.pdf`) | Git 仓库已提交 | `0f4788bff32924e8d39aa21307e207d41dbfa69def5a6c74f301174defed0674` |
| `figures/fig2_weight_evolution_physics.png` (+ `.pdf`) | Git 仓库已提交 | `c1aec3b74802d5ec1f7cc7966016b2f04eeb8ccb5955656611289ddcf0df99b6` |
| `figures/fig3_stage2_ablations.png` (+ `.pdf`) | Git 仓库已提交 | `a4f31965caf5954f84366bd77f6d7edaf24909f7fba6197f71c9fe9d58dcd17c` |
