# B0 协议审计与预注册（Issue #21 / B 工作包 P1）

生成时间：2026-12-07 | 分支 `research/airborne-mission-fsaf-benchmark` | 上游 `pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae`

本文件冻结 B 工作包的评测协议。B1（原论文预算复现）、B2（扩展 horizon + 等成本对照）、B3（逐图交付 B01–B13）全部按此执行；**任何偏离必须在 B3 报告中单列**。

## 1 冻结的模型臂（谁是原协议主臂，谁是补充）

### 1.1 预注册表

| 臂 | 定义 | 协议地位 | 权重来源 |
|---|---|---|---|
| **FSAF（主臂）** | 作者 **710 checkpoint + 5-shot 适配** | **原协议主臂** | `weights_710` / theta_0..4（`shota3_*` 目录） |
| FSAF-999 未适配 | 999 末轮 checkpoint，零适配 | **预注册补充臂**（不是主臂） | `weights_999` |
| FSAF-1000 适配 | 999 末轮 + 5-shot 适配 | 预注册补充臂 | theta_0..4（`shota3_*_b1000`） |
| MetaBO | iclr2020 预训练（1200 轮 PPO） | 原协议 | `SRC/iclr2020_weight/*_1200` |
| MetaBO-T | MetaBO + 100 轮元数据微调 | 原协议 | `iclr2020_weight/<task_tag>`（自写并行微调层产出） |
| EI / PI / GP-UCB / MES | 经典 AF | 原协议 | 无权重（解析） |
| TAF-ME | 迁移采集函数（源+目标加权） | **扩展臂**（论文 Table 2 七臂中**没有**，Figure 2 图例中**有**） | 仓库自带 16 个 pkl |

### 1.2 关键口径澄清（Issue #21 要求「回读 #20 排名与计数矛盾」）

**论文 Table 2 实际表头是七臂**（`paper/fsaf_text.txt:1182-1239`）：FSAF / MetaBO / **MetaBO-T** / EI / PI / GP-UCB / MES。**没有 TAF-ME。**

**论文 Figure 2 图例是八臂**（`paper/fsaf_text.txt:405-448`）：FSAF / MetaBO / MetaBO-T / EI / PI / GP-UCB / MES / **TAF-ME**。

⇒ 结论：**TAF-ME 是论文 Figure 2（黑盒函数）的基线之一，但不属于 Table 2（GP 合成函数）**。Issue #21 要求「Figure 2 按原文图例复核（TAF-ME 是黑盒原论文基线之一，不是论文发表时不存在的算法）」——实测确认成立。

因此：
- **GP 八格（B01–B08）的原协议对照集 = Table 2 七臂**（不含 TAF-ME），TAF-ME 作为**扩展臂**单列。
- **黑盒五函数（B09–B13）的原协议对照集 = Figure 2 八臂**（含 TAF-ME）。
- #20 的「8 臂统一对照」是扩展口径，不能与原论文预算混为一谈。

## 2 上游与权重核验

| 项 | 值 | 核验方式 |
|---|---|---|
| 上游仓库 | `pinghsieh/FSAF` | — |
| commit | `7aeae0fd9797bfb91c50c49ca895e760624b56ae` | 早期 jsDelivr 拉取时固定 |
| `weights_710` | sha256 **`29559a8077fde8d394cdd7a8cd68abf0a32f36366a8ab37e3ddee3531f81572b`，979,623 B | 本次实测 |
| `weights_999` | sha256 **`4b07c85eb8ff5a6d73fdc1bc981b63a7d7491310608a17ef130c4e6d49bcc50a`，979,623 B | 本次实测 |
| `stats_710` | sha256 `5404fb7df74bea21f1c24aca296fdc36ffbb0a395441505c4e9941f01d6901f5` | — |
| `stats_999` | sha256 `70f1a63f27dc54a33b590ff07d3dcec2d82d5f84d0921338a0a1e584d11c101b` | — |
| 训练 run | `2026-12-05-15-09-43`（1000 轮，n_timesteps=128000=max_steps，t_train=28111.25 s） | — |
| 适配目录 | 26 个 `shota3_*`（13 格 × 2 训练档），每个 26 文件（weights/theta/stats/params 的 0..4 + 710/1000） | `ls -d shota3_*` |

**注**：作者仓库**不含 FSAF 权重**（只有 MetaBO 的 iclr2020_weight），本仓库的 FSAF 权重全部由 #20 自训产出。这一点必须在任何「复现」声明中写明。

## 3 元参数与运行配置（与论文 Table 1 对账）

#20 A0 已对账 11 项超参数，**全部一致**：

| 参数 | 论文 Table 1 | 上游 `train_fsaf.py` | 一致 |
|---|---|---|---|
| batch size | 128 | 128 | ✓ |
| target update | 5 | 5 | ✓ |
| inner lr | 0.01 | 0.01 | ✓ |
| outer lr | 1e-3 | 1e-3 | ✓ |
| replay buffer | 1000 | 1000 | ✓ |
| γ | 0.98 | 0.98 | ✓ |
| particles N | 5 | 5 | ✓ |
| budget K | 100 | 100 | ✓ |
| Sobol cardinality | 200 | 200 | ✓ |
| κ | 1/128 | 1/128 | ✓ |
| dueling net | 4×200 ReLU | 4×200 ReLU | ✓ |
| inner_loop_steps | 5 | 5 | ✓ |

### 3.1 唯一实质差异：任务 lengthscale 分布

- 论文：三个**固定窄区间** [0.07,0.13] / [0.17,0.23] / [0.27,0.33]
- 上游 `train_fsaf.py:26`：`lengthScale=[0.1,0.2,0.3,0.1,0.2,0.3,0.3,0.5,0.6]` + 0.05–0.6 范围 + `switch_task` ±0.03
⇒ **近似、不等价**。这是训练分布偏差，**记录并保留，不修改**（改了就变成另一套实验）。

## 4 任务生成与评测协议（冻结）

### 4.1 GP 合成函数（B01–B08）

| 项 | 冻结值 | 证据 |
|---|---|---|
| 格数 | 8 | `evaluate_fsaf_gps.py` |
| dims | [3, 5, 3, 5, 3, 5, 3, 5] | 同上 |
| kernels | [Matern32, Matern32, RBF, RBF, SM, SM, SM, SM] | 同上 |
| SM periods（idx4/5） | [0.3, 0.6, 0.9] | 同上 |
| SM periods（idx6/7） | [0.2, 0.4, 0.8] | 同上 |
| lengthscale 采样 | U[0.5, 0.55] | `LS_LOW,LS_HIGH=0.5,0.55` |
| n_init_samples | 10 | — |
| horizon T（原协议） | **100** | `evaluate_fsaf_gps.py` |
| 每格每臂实例数 | **100** | 论文 Table 2 表题「100 independent trials」 |
| 统计节点（3D） | **step 25 / 50** | 论文 Table 2 表题 |
| 统计节点（5D） | **step 50 / 100** | 同上 |
| 提交口径 | 统一 ×100 | 同上 |
| AF 最大化 | local_af_opt=True，N_MS 10000 / N_S 2000 / N_LS 1000 / k 10 | `evaluate_fsaf_gps.py` |
| min_regret | 0 | 同上 |
| env_seed | **100..109 硬编码**（n_workers 决定） | `a3_eval_all.py:281` |

### 4.2 黑盒函数（B09–B13）

| 项 | 冻结值 |
|---|---|
| 函数 | STYBLINSKI_TANG 2D / egg 2D / ackley 2D / DIXON_PRICE 7D / POWELL 10D |
| dims | [2, 2, 2, 7, 10] |
| n_inits | [5, 5, 0, 0, 10] |
| horizon T（原协议） | **80** |
| 每函数每臂实例数 | **200** | Issue #21 B1 硬要求 |
| 函数值缩放 | 全部缩放到 [−2, 2] | 论文 :450 |
| x/y 扰动 | x 每维平移 U[−0.1·xlim, 0.1·xlim]；y 每值 ×U[0.9,1.1] | 论文 :452 |
| 后验 | RBF kernel GP，lengthscale **按边际似然逐函数估计** | 论文 :931 |
| AF 最大化 | 分层：coarse Sobol N=2000 → Nm=10 个极大点 → 每点 local Sobol N=1000 | 论文 B.2 |
| 适配 | **5-shot**（FSAF）；MetaBO-T 同量元数据 | 论文 :920-922 |

### 4.3 不同臂为何能配对（关键）

由 `EnvRunner.__init__` 的 `set_all_seeds()`（`np.random.seed(seed)/random.seed(seed)/torch.manual_seed(seed)`）与 `function_gym.seed(seed)`（`self.rng = np.random.RandomState(seed)`）可知：**同一 env_seed 下所有算法看到完全相同的任务序列与初始点**。

因此 `n_workers=100`（GP）/ `n_workers=200`（黑盒）即等价于「100 / 200 个独立配对实例」——每个 worker 拿到 seed=100+i，各跑自己的一份任务。这一点已由实跑验证：
- `b1_gp_0_EI.json`：n_episodes=100、n_workers=100、wall=315.4 s、**唯一 seed 数=100**
- `b1_bb_0_EI.json`：n_episodes=200、n_workers=200、wall=592.7 s、**唯一 seed 数=200**

### 4.4 测试轨迹隔离

每个 worker 独立建 env，env 的 `reset()` 用自身 rng 抽新任务 ⇒ 不同实例、不同臂之间**无状态共享**。同一格同一臂的 100/200 个实例共享同一 seed 集 [100..199]/[100..299]，与臂无关 ⇒ 配对成立。

### 4.5 失败处理（预注册）

- 单实例异常 ⇒ 该实例记 `failed`，不进入统计；**不允许用其他实例替代**。
- 整作业失败 ⇒ 重试 1 次；仍失败则标 `FAILED` 并在 B3 逐图报告中如实标注，**不静默跳过**。
- 失败率写入每张图的 summary CSV 的 `n_failed` 列。

## 5 三种口径（全部保留）

| 口径 | 定义 | 用途 |
|---|---|---|
| **raw** | 上游原指标 `simple_regret = min(y_max − Y)`，其中 y_max 只在离散候选集上取 ⇒ **可为负** | 上游原值 |
| **audit** | 把参考最优换成「离散集最大值 + 三档扰动加密」的 >=0 版本 | 保证非负，用于审计 |
| **author（R_best）** | 作者 `plot_results.py:42-87`：同 episode 全臂取 min final_regret 得 R_b，若 R_b<0 则全臂整条轨迹加 −R_b | **论文 Table 2 对账口径** |

### 5.1 Issue #21 对 R_best 的明确警告（必须遵守）

> 「R_best 按作者方法复算，**不能在不同臂集/预算/适配档下用变化偏移比较边际收益，也不能假定逐 episode 平移不改变跨 episode 中位数排名**」

契约执行方式：
1. R_best **只在同一格、同一臂集、同一预算、同一适配档内**计算（即每次出图时，该格的 8 臂全部就位后才算）。
2. 由于偏移是按 episode 加的，**特定 episode 内的臂间排序不变**，但**跨 episode 的中位数**会因不同 episode 的偏移量不同而改变 —— 所以本报告**同时给 raw / audit / author 三套中位数**，并在图注中写明用的是哪一套。
3. **不做**「用 710 的 R_best 偏移去比 999 的分位数」这类跨档比较；跨档比较一律用 raw 或 audit。

### 5.2 参考最优值标注

GP 与黑盒的 y_max 都是**离散候选集上的近似最优**，不是严格全局最优（STYBLINSKI_TANG / egg / ackley / DIXON_PRICE / POWELL 的解析全局最优部分已知，但本实现用的是 multistart_grid 上的值）。⇒ **所有图表与报告一律写「reference optimum (grid-approximated)」，不写「global optimum」**。

## 6 统计口径（Issue #21 明确要求，不只报 Spearman 或夺冠计数）

每格每臂必须输出：

1. **分位数轨迹**：p25 / p50 / p75 逐 step（对应 Figure 2/7 的曲线）
2. **指定节点的分位数**：3D step25/50、5D step50/100、黑盒按需给 20/40/60/80
3. **配对差**：同一 env_seed 下，FSAF 与该臂在最终 step 的 simple_regret 之差（配对样本），给 mean / median / sd / 配对 t 或 Wilcoxon
4. **不确定性**：按 task（即 episode）× 训练 seed 分层；当前只有 1 套完整训练（999），跨训练 seed 只能给 3×300 轮短程作补充（已在 A1 报告说明「不等于 3 次完整训练」）
5. **达标率**：simple_regret ≤ 阈值（如 1e-2 / 1e-1）的实例占比
6. **Spearman ρ**（与论文排序对比）与**夺冠计数**作为辅助指标，不是唯一指标

## 7 预算矩阵（B1 启动前冻结）

### 7.1 实测单位成本（#20 231 个结果统计，s / episode-step）

| 类别 | 臂 | s/ep-step |
|---|---|---|
| GP | EI / PI / GP-UCB | 0.043–0.046 |
| GP | MES | 0.075 |
| GP | MetaBO / MetaBO-T | 0.078–0.082 |
| GP | FSAF | 0.109 |
| GP | TAF-ME | 0.258 |
| 黑盒 | EI / PI / GP-UCB | 0.033–0.034 |
| 黑盒 | MES | 0.064 |
| 黑盒 | MetaBO / MetaBO-T | 0.066–0.078 |
| 黑盒 | FSAF | 0.097 |
| 黑盒 | TAF-ME | 0.290 |

### 7.2 B1 满规模预算

**GP（B01–B08）：每格 8 臂 × 100 eps × T=100**

每格估算：100 eps × 100 steps × (0.045×3 + 0.075 + 0.082 + 0.078 + 0.109 + 0.258) ≈ 100×100×0.737 ≈ **7,370 s**（单格串行）
8 格 ≈ 59,000 s ≈ **16.4 h** 单进程；**6 并发 ≈ 2.7 h**

**黑盒（B09–B13）：每函数 8 臂 × 200 eps × T=80**

每函数估算：200 × 80 × (0.034×3 + 0.064 + 0.078 + 0.066 + 0.097 + 0.290) ≈ 200×80×0.727 ≈ **11,600 s**
5 函数 ≈ 58,000 s ≈ **16.1 h** 单进程；**4 并发 ≈ 4 h**

⇒ **B1 总计约 6–7 h 墙钟**（6+4 并发，与 A 工作包共享 32 核）。

### 7.3 运行数与存储

| 项 | 数量 |
|---|---|
| GP 作业 | 8 格 × 8 臂 = **64** |
| 黑盒作业 | 5 函数 × 8 臂 = **40** |
| 每个结果 JSON | 0.3–1.2 MB（含 trajectories） |
| 总存储 | ≈ 60 MB（未压缩）+ 图表 ≈ 20 MB |

### 7.4 B2 额外预算

| 项 | 规模 | 估算 |
|---|---|---|
| GP 扩展 T=200 | 8 格 × 8 臂 × 100 eps × 200 steps | 单格 ≈ 14,700 s，8 格 6 并发 ≈ **5.5 h** |
| 黑盒扩展 T=160 | 5 函数 × 8 臂 × 200 eps × 160 steps | 每函数 ≈ 23,200 s，5 函数 4 并发 ≈ **8 h** |
| 等成本 B=500 | 13 格 × 8 臂 × 500 真实调用 | **V2 待定**（依赖 A 资源释放） |

⇒ B2 总计约 **14 h**，**在 B1 完整 13 格交付之后**启动（Issue #21 明确优先 B1）。

### 7.5 训练预算（Issue #21「资源允许时另做 2 个独立完整 1000 轮」）

| 项 | 值 |
|---|---|
| 单套 1000 轮实测 | 36,322 s 墙钟（10.1 h），含 6-worker 并行 |
| 另做 2 套 | **72,644 s ≈ 20.2 h** |
| 存储 | 每套 101 checkpoint ≈ 600 MB ⇒ 2 套 1.2 GB（D: 剩 299.9 GB，充裕） |
| 是否阻塞 B1 | **不阻塞**（B1 主要用冻结的 710 主臂） |
| 决策 | **排在 B1 首格出图之后启动**，避免与 B1 抢核 |

## 8 与我方 #20 实现的差异（回读 #20 排名与计数矛盾）

#20 最终报告里出现了两类不一致，原因已定位：

| 现象 | 根因 | 本轮处理 |
|---|---|---|
| 「8 格 ρ」与「夺冠计数」给出不同结论 | ρ 用的是 author 口径 step2 中位数；夺冠计数用的是 raw final_regret | **B3 的每张图同时给 raw/audit/author 三套数字**，脚本统一重算 |
| 「FSAF 在 RBF_3D 最优」但 Table 2 原文该格四臂并列 0.00 | 并列时排序不稳定（浮点差 <1e-12） | 报告写「并列」而非「最优」，排序用 round(x, 10) |
| 旧 GP 100-trial 结果实际只有 10 个独立任务实例 | `a3_eval_all.py` 的 env_seeds 硬编码 [100..109]，n_workers=10 时每 seed 跑 10 个 episode | **B1 全部用 n_workers=100（GP）/ 200（黑盒）重跑**，不复用旧结果 |
| TAF-ME 被当作「论文 Table 2 基线」 | 混淆了 Figure 2 与 Table 2 的表头 | 已在 §1.2 澄清：TAF-ME 只属 Figure 2 黑盒；GP 格标为扩展臂 |

## 9 预注册的补充臂（不参与主结论）

| 补充臂 | 定义 | 用途 |
|---|---|---|
| FSAF-999-unadapted | weights_999，li=0 | 训练量敏感性（710 vs 999） |
| FSAF-1000-adapted | weights_999 + 5-shot | 训练量敏感性（适配后） |
| FSAF-710-unadapted | weights_710，li=0 | 适配贡献（适配 vs 未适配） |
| FSAF li=1..4 | 5-shot 中间步 | 适配步数敏感性（作为诊断，不参与主结论） |

**不得在最终测试集上挑最优适配档或 checkpoint 当主结果**（Issue #21 硬约束）。主结果固定 = 710 + 5-shot。

## 10 覆盖边界（必须写进最终报告）

1. **HPO 真实数据集未复现**（`HPO_data` 的 198 个 pkl 未下载）⇒ 论文 Figure 3 的五类真实任务不在本轮范围。
2. **MetaBO-T 为自写并行微调层产出**，不是作者发布的权重 ⇒ 需在 B3 报告中标注「MetaBO-T 权重为我方训练」。
3. **FSAF 权重为我方自训**（作者未发布），710 与 999 两档均来自同一套 1000 轮训练。
4. **训练种子只有 1 套完整 1000 轮**；跨训练 seed 的完整对照需 2 套额外训练（§7.5）。
5. **TAF-ME 的源模型为仓库自带 pkl**（16 个），原论文未说明其生成成本 ⇒ 在等成本对照（B2）中单列。
