# BroadSpeed-P2：宽速域 Ma 1.2–4.0 MSCA 2.0 离线元训练、7 臂 ID/OOD 对照与 5 组消融实验档案

- **追踪议题**：[QingYangJin/RCAIDE_Supersonic#33](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/33)
- **分支与隔离**：`research/broadspeed-p2`（基于 `origin/research/broadspeed-p1` @ `256381b1` 独立分叉，全部新增代码与结果位于 `supersonic_mdo_cfd/broad_speed_v52/msca_p2/`；Phase 1 `datasets/`、`evaluator/` 与历史分支完全只读未动）
- **新增 SU2 仿真核时**：**`0.0 core·h`**（100% 复用 Phase 1 实算 157 构型 × 12 工况 = 1,884 条严格收敛半模 SU2 数据 + Phase 1 精确物理模块 `l0_gate.py` 与 `mission_tlar.py`）
- **单元测试**：`test_msca_p2.py` **10/10 PASS**（0 硬编码路径，覆盖零未来泄漏、零初始化等价 cEI、$\lambda \to 0$ 精确退化 cEI、FOMAML/2nd-order MAML 梯度、LOO 回滚、18D 边界与 `sweep_out <= sweep_in - 4°` 合法性、48/12/6/4 缓冲隔离校验）
- **Phase 3 冻结检查点**：`runs/frozen_p3/msca_p2_frozen_winner.pt`（SHA-256: `677061d2803e915b0f797de57fbe0fad361b0f96b98a4fe1fbd40893e981724a`）

---

## 1. Task 2.1：连续 18D 物理-代理混合练习场与 5 折交叉验证审计

采用 **36 输出独立 ARD Matérn-5/2 高斯过程**（6 马赫 × 2 攻角 × `{CL, log(CD_pressure), CMy}`）连续预测气动极曲线，并通过只读调用 Phase 1 精确物理模块 `evaluator/l0_gate.py`（L0 几何连续性、货舱净空、油箱容积、重心包络）与 `evaluator/mission_tlar.py`（等动压求高、TBCC 油耗/推力、重量闭环、主动配平、平衡起飞场长及 4 类约束 $g_1\text{–}g_4 \le 0$）计算所有任务性能，绝不黑箱拟合 MTOW。

### 1.1 5 折交叉验证保真度（157 构型严格 OOF，`validation/p2_surrogate_cv_audit.json` & `fig12`）
- **气动系数 5 折平均 $R^2$**：$C_L = \mathbf{0.9751}$、$C_{D,p} = \mathbf{0.9399}$、$C_{My} = \mathbf{0.9681}$。
- **物理耦合后任务指标 5 折严格 OOF 审计**：

| 代表任务 | $M_{\rm cr}$ | MTOW $R^2$ | MTOW RMSE (t) | 全排序 $\rho$ | SM MAE (%MAC) | TOFL $R^2$ | 可行分类准确率 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `OOD_M125_ShortField` | 1.25 | 0.798 | 23.11 | 0.882 | 1.75% | 0.939 | 97.5% |
| `ID_M160_LongRange` | 1.60 | 0.882 | 22.03 | 0.933 | 1.16% | 0.952 | 97.5% |
| `ID_M200_Baseline` | 2.00 | 0.924 | 17.11 | 0.960 | 0.90% | 0.962 | 98.1% |
| `ID_M280_MidRange` | 2.80 | 0.947 | 12.59 | 0.977 | 0.62% | 0.966 | 93.6% |
| `OOD_M380_HeavyFast` | 3.80 | 0.959 | 14.86 | 0.979 | 0.33% | 0.970 | 93.6% |
| **5 任务均值** | — | **0.902** | **17.94** | **0.946** | **0.95%** | **0.958** | **96.0%** |

### 1.2 4D TLAR 严格隔离任务划分（`validation/p2_task_splits.json`）
- `train_48`（48 任务）与 `val_12`（12 任务）严格落于核心宽速域 $M_{\rm cr} \in [1.45, 3.45]$，与 `Test_ID` 全部 6 个测试任务的最小马赫隔离缓冲实测为 **`0.0837` / `0.0957`**（严格 $\ge 0.08$）；`train` 与 `val` 最小 4D 归一化距离 `0.1113`；4 个双端边界外推任务 `Test_OOD`（`Ma 1.25, 1.35, 3.80, 4.00`）完全处于训练区间之外。

---

## 2. Task 2.2 & Stage D：MSCA 2.0 升级实现与 `val_12` 无泄漏模型冻结

MSCA 2.0（`MSCAModuleV2`，共 **7,371** 参数，单步 CPU 推理仅 **13.2 ms**）在继承 `#31` 共享尺度对数标准化与 4 类约束独立调制基础上落地 3 项关键升级：
1. **10D 宽速域物理任务编码 $\phi_{\rm phys}(\tau)$**：融合 4D 归一化 TLAR、等动压巡航高度 $H_{\rm cr}$、普朗特-格劳厄特因子 $\beta = \sqrt{M^2-1}$、跨声速波阻指示项、近高超乘波/TPS 激活项、无量纲 Breguet 航程参数及商载-起降苛刻度。
2. **边界收敛保证的自适应预算退火门控 $\lambda_\theta(s, \rho_{\rm sat}, z_\tau) \in [0, 1]$**：冷启动（$s \le s_{\rm start}$）或可行解稀缺（$\rho_{\rm sat} < 1$）时保持强跨任务引导；可行域充分打开且 $s \to 1$ 时严格平滑收敛至 $\lambda_\theta \to 0$，精确退化为解析 Two-Stage Constrained EI（消除 `#31` 易任务后半程保守短板）。
3. **任务条件化 18D 几何先验头 $\Phi_\theta(u(x), z_\tau)$**：零初始化且受 $\lambda_\theta$ 联合门控，在冷启动 18D 单任务 GP 盲区直接注入跨马赫外形先验并在后期平滑退出。

### 2.1 `val_12` 预注册规则选优与冻结（12 验证任务 × 3 种子 × $B=40$，零测试集接触）

| 候选模型 | 综合得分 (越低越好) | `val_12` AUC (%) | `val_12` B=40 相对差距 (%) | `val_12` TTFF | L0 合法率 |
|---|---:|---:|---:|---:|---:|
| **`MSCA_v2_Anneal_K0` (冻结胜出)** | **4.701** | **10.05%** | **`-2.352%`** | **5.00** | **76.9%** |
| `MSCA_HybridSwitch_K3` | 4.793 | 9.99% | `-1.969%` | 4.94 | 69.5% |
| `MSCA_v2_Anneal_K1` | 4.849 | 10.00% | `-1.846%` | 4.97 | 73.5% |
| `MSCA_v2_Anneal_K3` | 5.134 | 10.14% | `-1.372%` | 5.25 | 74.5% |
| `MSCA_NoAnneal_K3` | 5.747 | 10.78% | `-0.265%` | 4.94 | 78.0% |
| `MSCA_v2_Anneal_K5` | 5.863 | 11.29% | `-0.930%` | 5.53 | 74.3% |
| `Standard_cEI`（单任务参考） | — | 12.95% | `-0.123%` | 6.06 | 66.8% |

> 注：负的 `B=40 RelGap` 表示 40 步优化解的 MTOW 优于 2,205 点全局 L0-Sobol 密集参考最优解。

---

## 3. Task 2.3：7 臂等预算（$B=40, n_0=6$）盲测对照（ID 与 OOD 严格分开汇报）

全部 10 个未见盲测任务（6 ID + 4 OOD）× 5 固定随机种子（`501–505`）= **50 条严格共享初始前缀配对轨迹 / 臂**（`validation/p2_benchmark_results.json`，`fig07` & `fig08`）：

### 3.1 域内盲测 `Test_ID`（6 任务 × 5 种子 = 30 轨迹/臂）

| 算法臂 | B=40 命中率 | 平均 TTFF | Anytime AUC (%) | B=40 相对差距均值 (中位数) | L0 合法率 |
|---|---:|---:|---:|---:|---:|
| **`MSCA_v2_Adapted`** | 29/30 (96.7%) | **11.80** | **12.09%** (#1) | **`-3.074%` (`-3.104%`)** (#1) | 66.7% |
| `TuRBO_Constrained` | 29/30 (96.7%) | 12.97 | 16.19% | `+2.614%` (`+4.636%`) | 63.2% |
| `Standard_cEI` | **30/30 (100%)** | 12.07 | 16.93% | `+3.667%` (`+4.727%`) | 58.8% |
| `Unconditioned_FSAF` | 29/30 (96.7%) | 10.87 | 17.95% | `+6.225%` (`+6.545%`) | 72.8% |
| `RGPE_Transfer_cEI` | 28/30 (93.3%) | 14.90 | 18.46% | `+3.365%` (`+0.307%`) | 38.4% |
| `DE_Constrained` | 24/30 (80.0%) | 16.23 | 19.95% | `+6.786%` (`+7.483%`) | 80.4% |
| `Random_Sobol` | 25/30 (83.3%) | 14.20 | 21.44% | `+12.370%` (`+9.057%`) | 54.6% |

### 3.2 域外双端外推盲测 `Test_OOD`（4 任务 × 5 种子 = 20 轨迹/臂）

| 算法臂 | B=40 命中率 | 平均 TTFF | Anytime AUC (%) | B=40 相对差距均值 (中位数) | L0 合法率 |
|---|---:|---:|---:|---:|---:|
| **`MSCA_v2_Adapted`** | **20/20 (100%)** | **7.65** (#1) | **9.90%** (#1) | **`-2.132%` (`-3.679%`)** (#1) | 73.8% |
| `Standard_cEI` | **20/20 (100%)** | 9.05 | 14.18% | `+0.558%` (`+0.899%`) | 67.5% |
| `RGPE_Transfer_cEI` | 19/20 (95.0%) | 9.45 | 15.66% | `+3.051%` (`+0.032%`) | 37.8% |
| `TuRBO_Constrained` | **20/20 (100%)** | 10.45 | 16.18% | `+4.443%` (`+3.384%`) | 70.3% |
| `Unconditioned_FSAF` | 19/20 (95.0%) | 9.45 | 17.36% | `+5.171%` (`+3.182%`) | 84.7% |
| `Random_Sobol` | 18/20 (90.0%) | 12.10 | 19.55% | `+11.354%` (`+10.111%`) | 57.8% |
| `DE_Constrained` | 17/20 (85.0%) | 14.10 | 21.96% | `+11.371%` (`+10.921%`) | 86.5% |

### 3.3 严格配对 Bootstrap 95% 置信区间（`MSCA_v2_Adapted` vs 全部 6 基线，全 50 轨迹）

| 对照基线 | W / T / L | $\Delta$MTOW (%) [95% CI] | $\Delta$AUC (%) [95% CI] | $\Delta$TTFF | 单任务省步 (加速比) |
|---|---:|---:|---:|---:|---:|
| vs `Random_Sobol` | **44 / 0 / 6** | **`-11.70%`** `[-15.02%, -8.07%]` | **`-9.47%`** `[-13.09%, -5.80%]` | `-3.22` | `+20.30` (**2.03×**) |
| vs `DE_Constrained` | **44 / 1 / 5** | **`-9.66%`** `[-12.05%, -7.19%]` | **`-9.54%`** `[-13.10%, -5.95%]` | `-5.24` | `+19.78` (**1.98×**) |
| vs `Unconditioned_FSAF` | **37 / 0 / 13** | **`-6.80%`** `[-9.58%, -4.18%]` | **`-6.50%`** `[-9.42%, -3.74%]` | `-0.16` | `+12.48` (**1.45×**) |
| vs `RGPE_Transfer_cEI` | **34 / 0 / 16** | **`-5.00%`** `[-8.31%, -1.80%]` | **`-6.13%`** `[-9.13%, -3.13%]` | `-2.58` | `+12.88` (**1.48×**) |
| vs `TuRBO_Constrained` | **36 / 0 / 14** | **`-4.58%`** `[-7.51%, -1.42%]` | **`-4.97%`** `[-7.53%, -2.25%]` | `-1.82` | `+12.62` (**1.46×**) |
| **vs `Standard_cEI`** | **29 / 1 / 20** | **`-4.02%`** `[-6.74%, -1.38%]` | **`-4.62%`** `[-7.08%, -2.25%]` | `-0.72` | **`+10.38` (1.35×)** |

> **全面突破 `#31` 瓶颈**：相对 `Standard_cEI`，`MSCA_v2_Adapted` 在全 50 轨迹上不仅冷启动显著更快（`B=10` 命中率 `68% vs 60%`，`ΔAUC = -4.62%` 95% CI 全负），终局 `B=40` MTOW 也实现 **`-4.02%`**（95% CI `[-6.74%, -1.38%]` 不跨零；ID 域内 **`-5.53%`** `[-8.80%, -2.43%]`）的统计显著超越。

### 3.4 跨速域正迁移有效半径与诚实 OOD 负迁移边界披露（`fig09a`）
- **正迁移覆盖 9 / 10 任务（$Ma\;1.25\text{–}3.80$，外推距离 $|\Delta M_{\rm cr}| \le 0.44$）**：
  - 低超外推端 `OOD_M125_ShortField`（$\Delta$AUC `-8.57%`、$\Delta$MTOW `-3.26%`）与 `OOD_M135_HeavyPay`（$\Delta$AUC `-8.77%`、$\Delta$MTOW `-8.40%`）均显著正迁移；
  - 核心宽速域 6 项 ID 任务（$Ma\;1.60\text{–}3.20$）全部正迁移（$\Delta$AUC `-1.99%` 至 `-8.83%`，$\Delta$MTOW `-2.33%` 至 `-10.29%`）；
  - 近高超外推端 `OOD_M380_HeavyFast`（$|\Delta M|=0.36$）继续保持显著正迁移（$\Delta$AUC `-5.68%`、$\Delta$MTOW `-4.83%`）。
- **明确暴露的极端 OOD 负迁移边界（`OOD_M400_Extreme`, $M=4.00, |\Delta M|=0.56, m_{\rm pay}=20\;\mathrm{t}$）**：
  - 在超出训练马赫上限 `0.56` 且商载超出训练下限（`20 t < 22 t`）、同时气动表在 `Ma 3.80` 处平台截断的极端边界点，`MSCA_v2_Adapted` 出现 **0W/0T/5L**（$\Delta$AUC `+5.90%`、$\Delta$MTOW `+9.16%`）的负迁移。
  - **工程启示**：离线元训练源任务池应覆盖至目标最高运行马赫附近，或在外推距离 $|\Delta M| > 0.45$ 时自动提高退火斜率 / 触发在线自适应保护。

---

## 4. 5 组控制变量消融核心结论（`validation/p2_ablations_results.json` & `fig09–fig11`）

1. **消融 1（MAML 净价值与内循环步数 $K$）**：
   - 无 MAML 外循环预训练微调的 `Pretrain_FT_K3` 退化至 `AUC = 12.38%, B40Gap = +0.038%`；所有 MAML 变体（`K=0/1/3/5`）均稳定实现 **`-2.63%` 至 `-3.41%`** 终局差距（超越 `Pretrain_FT_K3` 达 `2.67%–3.45%` MTOW），其中 `MSCA_v2_K5` 在盲测全 50 轨迹取得最低 `AUC = 11.05%`、`OOD_AUC = 9.81%` 与 `53.4%` 对 cEI 正向决策翻转率，`MSCA_v2_K3` 取得最高 `L0 = 73.9%`。
2. **消融 2（预算退火消除 `#31` 后期保守短板）**：
   - 无退火 `MSCA_NoAnneal` 终局 `B40Gap = -1.551%`；
   - 连续预算退火 `MSCA_v2_Adapted`（`-2.689%`，提升 `-1.14%`）与两段硬切换 `MSCA_HybridSwitch`（`AUC = 10.86%`, `B40Gap = -3.167%`，提升 `-1.62%`）均确凿验证了**后期释放解析 cEI 局部开发能力**的关键增益。
3. **消融 3（宽速域物理任务编码 $\phi_{\rm phys}(\tau)$）**：
   - 完整 10D 物理编码（`ID AUC 12.09% / OOD AUC 9.90% / B40Gap -2.69%`）在域内和域外均优于退化为 4D 原始 $\tau$ 的 `MSCA_RawTau4D`（`13.17% / 10.94% / -2.39%`）与零任务 `MSCA_ConstTask`（`13.17% / 10.21%`），并优于错配任务 `MSCA_ShufTask`（`OOD 10.50%, B40Gap -2.01%`）。
4. **消融 4（4 项结构化物理约束分解 $g_1\text{–}g_4$）**：
   - 坍缩为单标量可行概率 `MSCA_ScalarFeas` 导致 `AUC` 由 `11.21%` 恶化至 `13.03%`（`+1.82%`）、`B40Gap` 由 `-2.69%` 恶化至 `-0.37%`（`+2.32%`）；同时去掉任务编码与约束分解的 `Unconditioned_FSAF` 进一步恶化至 `AUC 17.71%, B40Gap +5.81%`。
5. **消融 5（CPU 决策扩展性与离线-在线盈亏平衡，`validation/p2_compute_breakeven.json` & `fig11`）**：
   - 单线程单步决策耗时：`Standard_cEI = 12.53 ms`（$O(1)$）、`MSCA_v2 = 13.18 ms`（$O(1)$），而 `RGPE` 随 $N_{\rm src} \in \{8, 16, 32, 48\}$ 线性增长：`40.3 → 61.9 → 89.6 → 109.5 ms`（$N_{\rm src}=48$ 时 `MSCA 2.0` 提速 **8.3×**）。
   - 基于 Phase 1 实测离线建库总核时 $C_{\rm off} = 107.40 + 0.02 = \mathbf{107.42\;\mathrm{core\cdot h}}$ 与单次在线 4 工况评估 `0.275 core·h`（敏感区间 `0.25–0.30`）：
     - 相对 `Standard_cEI` 单任务平均节省 **`10.38` 次评估（`2.855 core·h`）**，盈亏平衡任务数 **$K^* = \mathbf{37.6}$ 任务**（区间 `34.5–41.4`；域内 ID 任务 $K^* = \mathbf{32.3}$；若按全 12 工况 `0.671 core·h` 计仅 **$K^* = \mathbf{15.4}$ 任务**）；相对 `TuRBO` 仅 **$K^* = \mathbf{30.9}$ 任务**。

---

## 5. Phase 3 在线真实半模 SU2 闭环盲测 4 任务推荐清单

依据 Phase 2 正迁移有效半径（$Ma\;1.25\text{–}3.80$）与四类主导瓶颈约束（$g_1$ 油箱 / $g_2$ 静稳配平 / $g_3$ 起降场长 / $g_4$ L0 几何）覆盖要求，推荐 **Phase 3 (`BroadSpeed-P3`)** 直接零修改加载冻结检查点 `runs/frozen_p3/msca_p2_frozen_winner.pt`，在以下 4 个未见宽速域目标任务上开展 $B=40$ 真实半模 SU2（`lc_prod = 0.35 m`）闭环优化 + Stage-2 RCAIDE 全剖面 & L3 RANS 验收：

1. **`P3_M140_LowSup_ShortField`**：$M_{\rm cr}=1.40,\; R=5200\;\mathrm{km},\; m_{\rm pay}=32\;\mathrm{t},\; \mathrm{TOFL}_{\max}=2750\;\mathrm{m}$（低超跨声速 OOD + `g2/g3` 双瓶颈）
2. **`P3_M220_MidSup_HeavyLong`**：$M_{\rm cr}=2.20,\; R=7500\;\mathrm{km},\; m_{\rm pay}=38\;\mathrm{t},\; \mathrm{TOFL}_{\max}=3150\;\mathrm{m}$（中超核心区 + 极紧 `g1` 油箱闭环瓶颈）
3. **`P3_M320_HighSup_FastRange`**：$M_{\rm cr}=3.20,\; R=7200\;\mathrm{km},\; m_{\rm pay}=26\;\mathrm{t},\; \mathrm{TOFL}_{\max}=3250\;\mathrm{m}$（高超声速波阻/热防护耦合瓶颈）
4. **`P3_M380_NearHyp_Waverider`**：$M_{\rm cr}=3.80,\; R=7000\;\mathrm{km},\; m_{\rm pay}=28\;\mathrm{t},\; \mathrm{TOFL}_{\max}=3450\;\mathrm{m}$（近高超乘波 OOD 外推 + 激波/配平极限验收）

---

## 6. 关键交付产物与一键复现命令

```powershell
# 1. 10/10 强制单元测试
& "D:\Anaconda\envs\RCAIDE\python.exe" "supersonic_mdo_cfd\broad_speed_v52\msca_p2\test_msca_p2.py"

# 2. Task 2.1 - 2.3 全量离线训练、val_12 冻结、7 臂盲测与 5 组消融
& "D:\Anaconda\envs\RCAIDE\python.exe" "supersonic_mdo_cfd\broad_speed_v52\msca_p2\run_phase2_pipeline.py" --workers 20

# 3. Task 2.4 生成全部 6 套 300 dpi 论文图表 + PDF + 源数据
& "D:\Anaconda\envs\RCAIDE\python.exe" "supersonic_mdo_cfd\broad_speed_v52\msca_p2\plotting\generate_phase2_figures.py"
```

- **核心审计 JSON**：
  - `validation/p2_surrogate_cv_audit.json`（SHA-256: `fe2520e38060df6674333c7b8241a0d7aa8027cb156d376c65c09e0667f49eec`）
  - `validation/p2_val12_selection.json`（SHA-256: `3d2dec772c03246aa772017e9fd70102d198cfd4a26cf6b7e31583561da1527e`）
  - `validation/p2_benchmark_results.json`（SHA-256: `b1340481ebb9b203ac090e7b3af3d4a97a137a1d1164258a784698292a599624`）
  - `validation/p2_ablations_results.json`（SHA-256: `196897d7e02be6a106f6879b32360bd97aa144185e06b0261d985cb9bafd7273`）
  - `validation/p2_compute_breakeven.json`（SHA-256: `2ba9be1aa2d3cf244dd463e4a33fff5c117d7eb32e1b148245c80fb7b87b70fa`）
  - `validation/p2_physics_traces.json`（SHA-256: `97082285b6a7d5138ea07a811248593e57c5b0c6f743d256a2a97a74fcf23af1`）
- **Phase 3 冻结模型**：`runs/frozen_p3/msca_p2_frozen_winner.pt`（39.4 KB，SHA-256: `677061d2803e915b0f797de57fbe0fad361b0f96b98a4fe1fbd40893e981724a`）。
- **6 套论文级高清图表（PNG 300 dpi + 矢量 PDF + 源 CSV/JSON）**：
  - `figures/fig07_p2_convergence_id_ood.{png,pdf}`（SHA-256: `ef37d499a4bad5cdc5d18a68f9a9624dfe0debf24c785611fd6573a429b7b6cc`）
  - `figures/fig08_p2_feasibility_safety_ttff.{png,pdf}`（SHA-256: `06e4c1a5eb5745a8ae159e6b5ce5ef750ecc92c092d9236faa4ed83362b78ce9`）
  - `figures/fig09_p2_transfer_radius_and_ablations.{png,pdf}`（SHA-256: `be1fbb8a5a0b2a504c787b268e922a31e7d3438dff5c729dfb47082b2338991b`）
  - `figures/fig10_p2_physics_sampling_interpretability.{png,pdf}`（SHA-256: `2bba33b600ac0950e5231f9be648082cae800be48d4b07beab592325be44e02f`）
  - `figures/fig11_p2_compute_breakeven_analysis.{png,pdf}`（SHA-256: `1a4aeb12c64cd4da31b642c61f27803dbfca8a4d432bf4aca5bd801e4dff5114`）
  - `figures/fig12_p2_surrogate_cv_audit.{png,pdf}`（SHA-256: `1ed50124231cac23ee43b077953328b831311051e395299c062c15f69773b496`）
