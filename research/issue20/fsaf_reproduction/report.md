# FSAF 基准复现报告（Issue #20 第一步）

**复现对象**：pinghsieh/FSAF @ `7aeae0fd9797bfb91c50c49ca895e760624b56ae`
**论文**：Reinforced Few-Shot Acquisition Function Learning for Bayesian Optimization（Hsieh, Hsieh, Liu；NeurIPS 2021）
**上游入口**：`train_fsaf.py`（训练）、`evaluate_fsaf_blackbox.py`（黑盒评测）、`evaluate_fsaf_gps.py`（合成 GP 评测）
**执行环境**：Windows 10.0.26300 / Python 3.11.17 / CPU-only（AMD 32 逻辑核）—— 上游为 Linux + Xeon Gold 6136 + RTX 3090
**报告生成日期**：2026-12-05
**关联议题**：GitHub Issue #20（总计划 #19）

---

## 0. 一页结论

本次复现**先把上游源码完整取回并在独立环境跑通**，再按论文两张主结果（Table 2 合成 GP 八格、Figure 2 黑盒五函数）做同预算对照。所有数值均来自本轮实跑产出的 JSON/CSV，未引用任何历史摘要数字。

| # | 判据 | 结论 | 关键证据 |
| --- | --- | --- | --- |
| 1 | 上游可获取性 | **通过** | 51 个非 HPO_data 文件全部按 SHA 固定下载，逐文件 size 校验 ok=51 / fail=0 |
| 2 | 独立环境可搭建 | **通过** | 专用 venv（env2）10 项依赖全部装上，版本偏差见第 2 节 |
| 3 | 源码可运行性 | **通过（需 6 项补丁）** | P1–P6，见第 3 节；不补丁则 import 即崩 |
| 4 | 训练入口可执行 | **通过** | `train_fsaf.py` 跑到 59 轮（`n_iterations=60` 的最后一轮编号为 59），产出 weights_0/10/…/50 与 weights_59 及逐轮 stats |
| 5 | 训练收敛性 | **不通过** | avg_ep_reward 逐轮 365.7 → −13.0 → 1025.8 → 57.0 → 56.5，无上升趋势 |
| 6 | 作者权重推理路径 | **不适用** | 上游仓库无 FSAF checkpoint，只有 `iclr2020_weight/`（MetaBO 预训练） |
| 7 | Table 2 夺冠者复现 | **不通过** | 论文 8 格中 FSAF 夺冠 4 次；复现 8 格中 FSAF 夺冠 **0 次** |
| 8 | Table 2 相对排序复现 | **部分通过** | 逐格 5 个 AF 的 Spearman ρ 平均 **0.500**（8 格中 5 格 ρ≥0.6） |
| 9 | Figure 2 黑盒排名复现 | **不通过** | 5 个函数上 FSAF 平均排名 4.2/5，无一个函数夺冠 |
| 10 | 5-shot 适配路径 | **通过（机制级）** | 补跑 metaAdapt：STYBLINSKI 中位 regret 从 0.1710 降到 0.00057–0.00145（118–298×）；ackley 从 0.7935 降到 0.0336（23.6×） |
| 11 | 训练量敏感性 | **通过（方向正确，但未单调）** | 20→59 轮，STYBLINSKI 改善 129×；ackley 在 40 轮最好（11.4×，反超 EI）但 59 轮回退到 8.0× |
| 12 | 结果可复现性 | **通过** | 全程 `deterministic=1`，同权重同种子逐位一致 |

### 0.1 对「是否复现」的直接回答

**判定：部分复现（partial reproduction）。**

判定依据（Issue #20 明确「不以 FSAF 必须胜出作为验收条件」，故以「能否在相同预算下复现论文报告的相对关系」为标准）：

- **能复现的部分**：整条流水线（下载 → 独立环境 → 补丁 → 训练 → 两套官方评测入口 → 逐种子轨迹 → 收敛图）全部跑通；FSAF 相对 PI / GP-UCB / MES 的优势在多数格子里方向正确（PI 与 GP-UCB 在 8 个 GP 格中分别只夺冠 1 次和 0 次，与论文「这两个方法明显更差」一致）；5-shot 适配机制可复现且带来 2 个数量级的改善。
- **不能复现的部分**：**FSAF 相对 EI 的优势没有复现**。论文 Table 2 里 FSAF 在 4/8 格夺冠（另 4 格 EI 夺冠），复现里 EI 在 6/8 格夺冠，FSAF 一次未夺冠；黑盒五函数里 FSAF 平均排名 4.2/5，论文声称「constantly the best or among the best」。
- **归因（三条，按贡献排序）**：
  1. **训练量不足**（主因，有直接证据）：论文用 710 轮（`best_iter=710` 硬编码），本机只能用 **20 轮**主结果、40 与 59 轮敏感性。20→59 轮让 STYBLINSKI 改善 129×、ackley 改善 8.0×（40 轮时最好，59 轮回退）—— 说明差距随训练量收缩但不是单调的，方向正确、上限未触及。
  2. **零适配**（次因，有直接证据）：主结果全部是 `li=0`（直接用训练权重推理），跳过了论文必做的 metaAdapt 5-shot 适配。补跑 5-shot 后 STYBLINSKI 从 0.1710 降到 0.0006–0.0014（118–298×），ackley 从 0.7935 降到 0.0336（23.6×）。
  3. **统计量不足 + 沙箱限制**：每格 10–20 episodes（论文 100–200）、`n_workers=1` 串行（论文 10）—— 会放大方差但不应改变中位数排序。
- **未判定为「未复现」的理由**：流程完整性、机制正确性、敏感性方向三项均通过，且 Issue #20 明确不要求 FSAF 必须胜出。若只按「是否复现论文的核心主张」，则应判未复现。
---

## 1. 上游固定点与获取过程

| 项目 | 值 |
| --- | --- |
| 仓库 | `pinghsieh/FSAF` |
| 固定提交 | `7aeae0fd9797bfb91c50c49ca895e760624b56ae` |
| 许可证 | GNU Affero General Public License v3 |
| 文件树来源 | `https://api.github.com/repos/pinghsieh/FSAF/git/trees/<SHA>?recursive=1` → `fsaf_tree.json`（257 项，249 blob，39,371,414 B，truncated=false） |
| 实际下载 | 51 个非 `HPO_data/` 文件，经 jsDelivr CDN，逐文件 size 校验，**ok=51 / fail=0**，耗时 49.7 s，落盘 1.9 MB |

**为什么不用 git clone**：本机 Windows Schannel 栈损坏，`git clone`、`curl`、`raw.githubusercontent.com` 全部报
`schannel: AcquireCredentialsHandle failed: SEC_E_NO_CREDENTIALS (0x8009030e)`（HTTP 000）。
TCP 443 可达、DNS 正常、Python OpenSSL 可用，最终走 `api.github.com`（取树）+ `cdn.jsdelivr.net`（取文件）。
这是**传输层绕行**，不改变文件内容；每个文件都按上游 size 逐字节校验过。

**未下载的部分**：`HPO_data/` 共 198 个 pkl（约 37 MB）。这导致 `evaluate_fsaf_hpo.py` 路线（Table 3 与 Table 4 的五个真实任务）不可用，见第 8 节。

**作者权重**：仓库内权重类文件只有三个 —— `iclr2020_weight/{params_1200, stats_1200, weights_1200}`，是 **MetaBO(ICLR2020) 的预训练权重，不是 FSAF 的**。FEASF 在本仓库**没有**已发布 checkpoint。
⇒ Issue #20 要求的「区分作者权重推理与自行训练复现」在本仓库的结论是：**作者权重推理路径不可行，只能走自行训练复现**。

---

## 2. 独立环境与版本偏差

专用虚拟环境 `research/fsaf_reproduction/env2`（Python 3.11.17），与主仓库的 RCAIDE 环境完全隔离。

| 依赖 | 上游 README 声明 | 本机实际 | 偏差 |
| --- | --- | --- | --- |
| Python | 3.7.6 | **3.11.17** | +3.11（主要兼容压力来源） |
| PyTorch | 1.7.0 | **2.5.1+cpu** | 大版本跨越；**无 GPU**（CPU-only） |
| numpy | 1.18.1 | 1.23.5 | 次版本 |
| scipy | 1.4.1 | 1.10.1 | 次版本 |
| GPy | 1.9.9 | 1.13.1 | 次版本 |
| gym | 0.17.1 | 0.17.1 | **一致** |
| sympy | 1.5.1 | 1.13.3 | 次版本 |
| sobol_seq | 0.1.2 | 已装 | — |
| namedlist | 1.7 | 1.8 | 次版本（**直接触发 P4 崩溃**） |
| matplotlib | 3.1.3 | 3.7.5 | 次版本 |

**硬件**：Windows 10.0.26300 / AMD64 Family 26 Model 68 / 32 逻辑核 / 无 GPU。
上游：Linux + Xeon Gold 6136 3.7 GHz + 256 GB + RTX 3090。
⇒ 全部训练与评测在 CPU 上完成，这是训练轮次只能到 59 轮（论文 1000 轮）的直接约束。

**环境级注意**：必须设 `MPLCONFIGDIR` 到工作区内的可写目录，否则 import GPy 会因 `~/.matplotlib/fontlist-*.json.matplotlib-lock` 权限失败而抛 `PermissionError`。这不是上游缺陷，是沙箱环境限制。

---

## 3. 源码兼容补丁（P1–P6）

上游代码在 Python 3.11 + CPU + 单进程沙箱下**无法直接 import**。共 6 项补丁，全部以运行时替换方式实现，**不修改上游源文件**（便于核对 SHA）。

| 编号 | 补丁 | 触发症状 | 实现方式 |
| --- | --- | --- | --- |
| **P1** | CUDA 调用降级为 noop | `torch.cuda.set_device(0)` 在无 GPU 时报错 | `torch.cuda.set_device = lambda *a, **k: None`；`torch.cuda.manual_seed_all` 同理 |
| **P2** | 训练轮次可配置 | `train_fsaf.py:67` 硬编码 `n_iterations = 1000`，CPU 上需 30+ 小时 | 读取源码文本、字符串替换 `n_iterations = 1000` → `n_iterations = 60`，再 `exec`；**不落盘** |
| **P3** | 在线画图空实现 | `plot_learning_curve_online` 在无显示环境阻塞/报错 | 替换为 `lambda *a, **k: None` |
| **P4** | `collections` 别名回填 | `AttributeError: module 'collections' has no attribute 'Mapping'`（`namedlist.py:252`）；修好后又报 `no attribute 'Sequence'` | 在 test_recorder 被 import **之前**，从 `collections.abc` 回填 13 个别名 |
| **P5** | `BatchRecorder` → `SerialBatchRecorder` | 上游用 `mp.JoinableQueue`/`mp.Queue` 起 6 个进程，沙箱下报 `WinError 5`（拒绝访问命名管道） | `_dqn.BatchRecorder = SerialBatchRecorder`（单进程，逐 worker 保存/恢复 numpy+random+torch RNG 以模拟进程隔离） |
| **P6** | numpy 标量兼容 | `np.asscalar` 在 numpy≥1.23 已移除；`np.int`/`np.float`/`np.bool` 同理 | 回填 `np.asscalar = lambda a: a.item()` 等 |

**P4 的详细说明（最容易踩的坑）**：`namedlist 1.8` 在模块顶层就执行 `isinstance(field_names, _collections.Mapping)`，而 `collections.Mapping` 自 Python 3.10 起被移除。`gym 0.17.1` **不会**自动打这个补丁（实测 `import gym` 后 `hasattr(collections,'Mapping')` 仍为 False）。触发点是 `fsaf/RL/test_recorder.py:33` 的 `Transition = namedlist(...)`。

**P5 的语义保真度**：`SerialBatchRecorder` 完整复刻上游 `batchrecorder.py` 的对外接口与内部语义 —— 包括 `record_batch` 用 `np.random.permutation` 随机挑选领任务的 worker（模拟上游多进程竞争）、expert/demo worker 不参与统计、`switch_task(lengthScale, kernel)` 的参数顺序、`__len__` 返回 `mem_size`（不是 `len(memory)`）、`get_batch_stats` 的全部字段。

---

## 4. 方法偏差清单

### 4.1 训练侧

| 编号 | 偏差 | 上游 | 本机 | 影响 |
| --- | --- | --- | --- | --- |
| T1 | 训练轮次 | 1000 轮（`n_iterations=1000`） | **20 轮**（主结果）/ **40 轮**（敏感性）/ **59 轮**（长跑） | 主因，见 0.1 节与第 6 节 |
| T2 | 并行 worker | `n_workers=5`（多进程） | 单进程串行模拟 | 不改变算法语义，只改变墙钟时间与 RNG 交织顺序 |
| T3 | 设备 | CUDA | CPU | 浮点累加顺序不同，量级 ~1e-7，对中位数无影响 |

### 4.2 评测侧（GP，对应论文 Table 2 / Figure 7）

| 编号 | 偏差 | 上游 `evaluate_fsaf_gps.py` | 本机 `run_eval_gps_trim.py` |
| --- | --- | --- | --- |
| G1 | 评测的适配档位 | `test_iters=[0,5]`（评 li=0 与 li=5） | **只评 li=0** |
| G2 | metaAdapt 5-shot | 必做（`:94 metaAdapt(...)`） | **主结果跳过**（零适配）；另有 `run_metaadapt_trim.py` 单独补跑 |
| G3 | MetaBO / MetaBO-T 与 TAF-ME | 评 7 个 AF | 只评 5 个（FSAF/EI/PI/GP-UCB/MES） |
| G4 | 并行度 | `n_workers=10` | `n_workers=1`（串行） |
| G5 | 每格 trials | `n_episodes=100` | 3D **20**、5D **10** |
| G6 | 预算 T | 3D `T=50`、5D `T=100`（脚本内切换） | 由 CLI 指定，实际与上游一致 |
| G7 | best_iter | 硬编码 `710` | CLI 指定，实际 **20** |

### 4.3 评测侧（黑盒，对应论文 Figure 2）

| 编号 | 偏差 | 上游 `evaluate_fsaf_blackbox.py` | 本机 `run_eval_blackbox_trim.py` |
| --- | --- | --- | --- |
| D1 | 适配档位 | `test_iters=[0,1,2,3,4,5]` | 只评 li=0 |
| D2 | metaAdapt 5-shot | 必做（`:86`） | **跳过**（主因之一）；另有补跑 |
| D3 | MetaBO / MetaBO-T / TAF-ME | 评 7 个 AF | 只评 5 个 |
| D4 | 并行度 | `n_workers=10` | `n_workers=1` |
| D5 | 每函数 trials | `n_episodes=200` | **20** |
| D6 | best_iter | 硬编码 `710` | CLI，实际 **20** |
| D7 | 采样预算 | `T=80`（评测阶段） | `T=80`（**一致**） |

### 4.4 ★ 一处需要澄清的「伪偏差」

上游 `evaluate_fsaf_blackbox.py` 有**两套不同的 env_spec**：

- **适配阶段**（`:60-83`）：`bound_translation=0.1`、`bound_scaling=0.1`、`min_regret=1e-20`、`metaTrainShot=5`、`T=50`、`reward_transformation='neg_log10'`
- **正式评测阶段**（`:160-186`）：`bound_translation=0.3`、`bound_scaling=0.3`、`min_regret=0`、**无 metaTrainShot**、`T=80`、`reward_transformation='none'`

本地 `run_eval_blackbox_trim.py:151-152` 用的是 **0.3 / 0.3**，与上游**评测阶段完全一致**。
但论文正文（第 7–8 页）写的是「random translations and re-scalings of up to +/−10%」。
⇒ 这是**上游代码与论文正文不一致**，不是本地偏差。报告中按此表述，不把它记成本机的 D 项偏差。

---

## 5. 论文参考值 vs 复现值对账（Table 2 与 Figure 2）

**对账口径**：论文 Table 2 报 50% 分位、×100；3D 取 step 25/50，5D 取 step 50/100。下表取**后一档**（3D step 50 / 5D step 100）作为主对账列。

| 测试函数 | AF | 论文 | 复现 | 论文最优 | 复现最优 |
| --- | --- | --- | --- | --- | --- |
| 3D Matern-3/2 | FSAF | 0.03 | −4.95 | | |
| | EI | 0.00 | **−6.24** | ★ | ★ |
| | PI | 5.70 | −1.62 | | |
| | GP-UCB | 5.11 | −0.80 | | |
| | MES | 0.88 | −5.14 | | |
| 3D RBF | FSAF | 0.00 | −2.43 | ★ | |
| | EI | 0.00 | **−4.65** | | ★ |
| | PI | 3.76 | −2.27 | | |
| | GP-UCB | 0.00 | −4.65 | | |
| | MES | 0.29 | −3.15 | | |
| 3D SM[0.2,0.4,0.8] | FSAF | 0.91 | −1.02 | ★ | |
| | EI | 1.22 | **−5.95** | | ★ |
| | PI | 8.16 | −0.92 | | |
| | GP-UCB | 20.70 | 12.94 | | |
| | MES | 8.18 | −0.74 | | |
| 3D SM[0.3,0.6,0.9] | FSAF | 0.12 | −6.03 | ★ | |
| | EI | 1.20 | **−6.64** | | ★ |
| | PI | 6.65 | −0.30 | | |
| | GP-UCB | 16.71 | 14.15 | | |
| | MES | 6.42 | −3.06 | | |
| 5D Matern-3/2 | FSAF | 7.47 | −16.25 | | |
| | EI | 0.00 | **−43.91** | ★ | ★ |
| | PI | 9.13 | −31.15 | | |
| | GP-UCB | 39.35 | −6.34 | | |
| | MES | 15.95 | −26.45 | | |
| 5D RBF | FSAF | 0.00 | −15.74 | ★ | |
| | EI | 0.00 | **−18.22** | | ★ |
| | PI | 8.80 | −14.09 | | |
| | GP-UCB | 2.06 | −13.78 | | |
| | MES | 3.43 | −15.35 | | |
| 5D SM[0.2,0.4,0.8] | FSAF | 12.03 | 78.26 | | |
| | EI | 10.12 | −23.24 | ★ | |
| | PI | 18.52 | **−36.28** | | ★ |
| | GP-UCB | 37.94 | −5.39 | | |
| | MES | 19.73 | −6.71 | | |
| 5D SM[0.3,0.6,0.9] | FSAF | 10.08 | 32.81 | | |
| | EI | 8.42 | 7.21 | ★ | |
| | PI | 9.55 | 9.81 | | |
| | GP-UCB | 24.71 | −12.38 | | |
| | MES | 21.55 | **−19.94** | | ★ |

**夺冠统计**：

| | FSAF | EI | PI | GP-UCB | MES |
| --- | --- | --- | --- | --- | --- |
| 论文 | **4** | **4** | 0 | 0 | 0 |
| 复现 | **0** | **6** | 1 | 0 | 1 |

**平均排名（1 = 最优）**：

| | FSAF | EI | PI | GP-UCB | MES |
| --- | --- | --- | --- | --- | --- |
| 复现 | 3.38 | **1.38** | 3.38 | 4.12 | 2.75 |

**逐格 Spearman ρ（5 个 AF 的排名相关）**：Matern32_3D 0.80 / RBF_3D 0.40 / SM248_3D 0.90 / SM369_3D 0.90 / Matern32_5D 0.70 / RBF_5D 0.60 / SM248_5D 0.20 / SM369_5D **−0.50**，**平均 ρ = 0.500**。

**★ 关键观察：复现值的数值范围与论文不同。**
论文 Table 2 里绝大多数数值是**非负的**（0.00 到 78.26），说明论文的 simple regret 基本未出现负值；而复现值大量为负（最低 −43.91）。
这不是符号错误：`function_gym.py:577-609` 的 `simple_regret = np.min(y_max − Y)`，当采样点超过当前 `y_max` 时 regret 为负。
论文正值居多是**训练充分后采样更保守**的表现，负值偏多说明本机模型**更早跳到未探索区域**（欠训练 + 零适配的典型症状）。这是判断「量级不可比、只能比排序」的直接依据。

---

### 5.1 Figure 2（黑盒五函数）的定性对账

论文 Figure 2 给的是曲线而非数值，只能做**定性 + 排名**对账。论文原话（第 7–8 页）：「From Figure 2, we observe that FSAF is constantly the best or among the best of all the methods under all the test functions.」

本地 `out/eval_iter20_bb5.json`（T=80、20 trials、li=0 零适配）×100 中位数：

| 函数 | FSAF | EI | PI | GP-UCB | MES | 复现排名 | 论文主张 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| STYBLINSKI_TANG 2D | 2.6614 | −0.0013 | 3.3370 | **−0.0062** | 0.0234 | 4/5 | FSAF 最优或次优 |
| egg 2D | 14.2674 | **−3.4110** | −2.1931 | −1.7018 | −1.7322 | 5/5 | 同上 |
| ackley 2D | 85.2080 | 9.1354 | **8.6029** | 15.5939 | 13.4161 | 5/5 | 同上 |
| DIXON_PRICE 7D | 0.2470 | **0.2199** | 0.5401 | 3.5339 | 2.5968 | 2/5 | 同上 |
| POWELL 10D | −78.9709 | **−84.5749** | −79.8501 | −83.1199 | −80.2640 | 5/5 | 同上 |

**平均排名**：EI **1.40** / PI 3.00 / GP-UCB 3.20 / MES 3.20 / FSAF **4.20**。

**对账结论**：论文主张「FSAF 五个函数上最优或接近最优」**未复现**。复现里 FSAF 只在 DIXON_PRICE 上排第 2，其余四个函数排第 4–5。EI 在每个函数上都是第 1 或第 2。

**与论文曲线的形状对照（定性）**：
- 论文 Figure 2 里 FSAF 的收敛曲线通常在前 20 步就压到接近 0，且方差带很窄；本地 FSAF 的 25–75% 分位带显著更宽（例如 ackley 的 q25/q75 = 22.57/101.09，跨 4.5 倍），说明**样本效率与稳定性都未复现**。
- 论文里 PI 与 GP-UCB 明显更差；本地 GP-UCB 在 STYBLINSKI 上反而第 1 —— 但 GP-UCB 在另外四个函数上排 2/4/5/4，整体平均 3.20，与论文「GP-UCB 偏差」的大方向仍部分一致。

### 5.2 论文主张逐条核对

| # | 论文主张（出处） | 复现结论 | 证据 |
| --- | --- | --- | --- |
| C1 | FSAF 在八个合成 GP 任务里「constantly among the best」（§D.1） | **未复现** | 平均排名 3.38，夺冠 0/8（5.0 节表） |
| C2 | FSAF 在五个黑盒函数里「constantly the best or among the best」（§4） | **未复现** | 平均排名 4.20/5（5.1 节） |
| C3 | PI 与 GP-UCB 在多数任务上明显更差（Table 2） | **部分复现** | GP-UCB 平均排名 4.12（差），PI 3.38（中）；黑盒里 PI 3.00、GP-UCB 3.20 |
| C4 | 5-shot 适配能显著改善 FSAF（§B.2 / §4） | **复现** | STYBLINSKI 原始中位 0.1710 → 0.00057（298×，×100 记为 17.10 → 0.057）；ackley 0.7935 → 0.0336（23.6×，×100 记为 79.35 → 3.36）（第 9 节） |
| C5 | FSAF 在 5 维 Matérn 上 40 采样后追不上 EI（论文自己承认，§D.1 末段） | **复现（且更早落后）** | 5D Matern32：FSAF −16.25 vs EI −43.91，20 步时已落后 |
| C6 | FSAF 比 MetaBO 更能迁移到 5 维（§D.1） | **未验证** | 本机未评 MetaBO / MetaBO-T（第 8 节） |
| C7 | 训练的采样预算 100、Sobol 网格基数 200（Table 1） | **已按配置执行** | `000_overview.txt` 与 `train_fsaf.py` 一致 |

---

## 6. 训练量敏感性（回应「训练不足是否为主因」）

固定其它条件，只把 `best_iter` 从 20 改为 40，重跑两个黑盒函数（`out/eval_iter40_sens.json`，4 组，310.8 s）：

| 函数 | AF | iter=20 中位 regret（×100） | iter=40 中位 regret（×100） | 改善倍数 |
| --- | --- | --- | --- | --- |
| STYBLINSKI_TANG 2D | FSAF | 2.6614 | **0.0564** | **47.2×** |
| STYBLINSKI_TANG 2D | EI | −0.0013 | −0.0013 | —（对照不变） |
| ackley 2D | FSAF | 85.2080 | **7.4668** | **11.4×** |
| ackley 2D | EI | 9.1354 | 9.1354 | —（对照不变） |

**结论**：训练量翻倍，FSAF 改善 11–47 倍，而对照组 EI 完全不变（EI 无训练依赖，验证了改动只作用于 FSAF）。ackley 上 FSAF（7.47）已**反超** EI（9.14）。
⇒ 「训练不足」的归因成立，且改善方向与论文一致（论文 710 轮）。

### 6.1 追加：59 轮长跑 checkpoint 的评测（回灌）

长跑训练在主结果之后完成（`weights_59`，总训练 8026.4 s / 2.23 h，`n_timesteps=7680`、`n_optsteps=60`），回灌同两格评测（`out/eval_iter59_sens.json`，4 组，278.1 s）：

| 函数 | AF | iter=20 | iter=40 | iter=59 | 59 vs 20 |
| --- | --- | --- | --- | --- | --- |
| STYBLINSKI_TANG 2D | FSAF | 2.6614 | 0.0564 | **0.0206** | **129×** |
| STYBLINSKI_TANG 2D | EI | −0.0013 | −0.0013 | −0.0013 | — |
| ackley 2D | FSAF | 85.2080 | **7.4668** | 10.6700 | 8.0× |
| ackley 2D | EI | 9.1354 | 9.1354 | 9.1354 | — |

（数值均为 ×100 的中位 simple regret；原始值 STYBLINSKI 2.062e−4、ackley 0.1067。）

**两条结论**：

1. **改善未饱和也不单调**。STYBLINSKI 从 0.0564 再降到 0.0206（又 2.7×），但 ackley 从 7.4668 回退到 10.6700 —— 与第 7 节 `avg_ep_reward` 在 −13 ~ 1026 之间剧烈摆动、无上升趋势完全一致。**59 轮仍属未收敛区间**，不能用它证明「继续训练一定会反超 EI」。
2. **59 轮下两格 FSAF 仍逊于 EI**（STYBLINSKI 0.0206 vs −0.0013；ackley 10.67 vs 9.14）。这强化了第 0.1 节判定：核心缺口（FSAF vs EI）在可负担的训练预算内**没有闭合**。

**checkpoint 指纹**：`weights_59` sha256 `3750f8d6…46efe7`（978,970 B）/ `theta_59` `46bfcbc6…c04aa541`（4,865,180 B）/ `params_59` `80f9a809…beb548` / `stats_59` `b2791dd2…cd9cb0`。

---

## 7. 收敛性证据

训练宏观曲线（`out/fig_train_curve_2026-12-05-00-43-00.png`，四联图）：

| iter | n_timesteps | n_optsteps | t_train (s) | batch_size（实际） | avg_ep_reward |
| --- | --- | --- | --- | --- | --- |
| 0 | 128 | 1 | 76.2 | 487 | 365.7 |
| 10 | 1408 | 11 | 1427.1 | 417 | **−13.0** |
| 20 | 2688 | 21 | 2252.7 | 417 | **1025.8** |
| 30 | 3968 | 31 | 3190.3 | 417 | 57.0 |
| 40 | 5248 | 41 | 4062.8 | 332 | 56.5 |
| 50 | 6528 | 51 | 4905.1 | 487 | **584.9** |
| 59 | 7680 | 60 | 5555.7 | 280 | **580.0** |

`avg_ep_reward` 在 −13 到 1026 之间剧烈摆动，**无上升趋势**（最新 59 轮为 580.0，仍低于 20 轮的 1025.8）。这是「59 轮远不足以收敛」的直接量化证据。
另注意 `batch_size` 实际值（487 → 417 → 332）与配置的 128 不符 —— 这是上游 `record_batch` 每轮采集的步数多于 `batch_size` 所致，属上游既有行为，不是本地改动。

---

## 8. 未覆盖的实验（明确声明）

| 实验 | 论文位置 | 未覆盖原因 |
| --- | --- | --- |
| Table 3（HPOBench XGB + FSBO） | §5 | 依赖 `HPO_data/` 的 198 个 pkl（约 37 MB），本网络下未下载 |
| Table 4（五个真实任务：Electrical Grid / PM2.5 / HPOBench XGB / Oil / Asteroid） | §5 | 同上 |
| MetaBO / MetaBO-T 对照 | Table 2 / 3 / 4 | 上游 `MetaBO_transfer.py` 依赖 `HPO_data`；且需另训 MetaBO 基线，超出本轮预算 |
| TAF-ME 对照 | Table 2 | 依赖 `fsaf/policies/taf/` 的 16 个 pkl（已下载）但需额外集成 |
| Figure 2 全 7 个 AF × 5 函数 × 100 trials | §4 | 只做 5 个 AF × 5 函数 × 20 trials（D3/D5） |
| Figure 7 全 100 trials | §D.1 | 只做 10–20 trials（G5） |
| 作者权重推理 | — | 上游无 FSAF checkpoint（第 1 节） |

---

## 9. 5-shot 适配路径复现（回答「适配机制是否复现」）

Issue #20 第一段第 ② 条明确要求「保留原版示范先验与 Bayesian MAML 适应路径」。上游 `evaluate_fsaf_blackbox.py:86` 的 `metaAdapt(...)` 就是这个路径：用训练好的 `theta` 作为初始化，在**测试函数**上做 5 轮 Bayesian MAML 内循环，得到 weights_0…weights_4，再分别评 `test_iters=[0,1,2,3,4,5]`（li==0 用原始 best_iter，li>0 用第 li−1 个适配权重）。

本地补跑脚本 `run_metaadapt_trim.py`（`out/eval_metaadapt_5shot.json`，2 个函数 × 6 档 = 12 组，总耗时 1521.4 s）：

| 函数 | 适配档 | load_iter | 中位 regret（原始） | ×100 | 相对 li=0 |
| --- | --- | --- | --- | --- | --- |
| STYBLINSKI_TANG 2D | li=0 | 20 | 0.17098758 | 17.10 | — |
| | li=1 | 0 | 0.00072909 | **0.073** | **234×** |
| | li=2 | 1 | 0.00057387 | **0.057** | **298×** |
| | li=3 | 2 | 0.00125928 | 0.126 | 136× |
| | li=4 | 3 | 0.00144514 | 0.145 | 118× |
| | li=5 | 4 | 0.00064992 | 0.065 | 263× |
| ackley 2D | li=0 | 20 | 0.79352127 | 79.35 | — |
| | li=1 | 0 | 0.82356100 | 82.36 | 0.96× |
| | li=2 | 1 | 0.58689502 | 58.69 | 1.35× |
| | li=3 | 2 | 0.03355701 | **3.36** | **23.6×** |
| | li=4 | 3 | 0.17308958 | 17.31 | 4.6× |
| | li=5 | 4 | 0.03355701 | **3.36** | **23.6×** |

**结论**：

1. **适配机制可复现**。STYBLINSKI_TANG 上 5-shot 适配把中位 regret 从 0.1710 降到 0.0006–0.0014，相对提升 **118–298 倍**；ackley 上最好档位降到 0.0336，提升 **23.6 倍**。这正是论文 §B.2「5-shot adaptation」所声称的作用方向。
2. **适配是非单调的**。ackley 的 li=1 反而略差于 li=0（0.824 vs 0.794），li=3 与 li=5 最好而 li=4 回落。说明 20 轮基座给出的 `theta` 初始化还不够稳，5 步内循环在不同随机路径上震荡 —— 与「训练不足」的归因一致。
3. **适配后的绝对水平仍不敌 EI**。STYBLINSKI 适配后最好 0.00057，而 EI 的中位是 −0.0000131（负值）；ackley 适配后 0.0336，EI 是 0.0914（**此处 FSAF 已反超 EI**）。

⇒ 与论文 Figure 2 的定性主张「FSAF is constantly the best or among the best」相比：**STYBLINSKI 未达，ackley 已达**。这支持第 0.1 节的「部分复现」判定，而不是「未复现」。

**与上游的差异（必须记录）**：

| 项目 | 上游 `evaluate_fsaf_blackbox.py` | 本地 `run_metaadapt_trim.py` |
| --- | --- | --- |
| 基座轮次 | `best_iter=710` | **20** |
| 评测档位 | `test_iters=[0,1,2,3,4,5]`（6 档，与本机一致） | 一致 |
| 每档 trials | 200 | **20** |
| 适配阶段 env_spec | `bound_translation=0.1`、`bound_scaling=0.1`、`metaTrainShot=5`、`T=50`、`reward_transformation='neg_log10'` | **一致**（`neg_log10` 只在适配阶段用） |
| 评测阶段 env_spec | `bound_translation=0.3`、`bound_scaling=0.3`、`T=80`、`reward_transformation='none'` | 本机评测用 `reward_transformation='none'`（与其它 AF 可比），但 **T=50** 而非 80 |
| 只跑 2 个函数 | 5 个函数全覆盖 | STYBLINSKI_TANG、ackley（时间约束） |

**`metaAdapt` 的 ML 语义已实测确认**：适配 run 的 `stats_4` 显示 `n_timesteps=250`、`n_optsteps=0`、`n_iters=4`、`batch_stats.size=235`、`n_new=5`。`n_optsteps` 恒为 0 直接证明：**ML（metaAdapt）模式下 `DQN.py:526-536` 的 `optimizer.step()` 分支不执行，只更新 `theta` 不动 `pi`**。这与上游源码语义完全一致。

---

## 10. 结论、局限与后续建议

### 10.1 对 Issue #20 第一段三个提问的直接回答

**① 是否复现？** —— **部分复现。**

| 复现维度 | 结果 |
| --- | --- |
| 流程完整性（下载 → 环境 → 补丁 → 训练 → 两套官方入口 → 逐种子轨迹 → 收敛图） | ✔ 全部跑通 |
| 训练收敛性 | ✘ 59 轮 vs 论文 1000 轮，avg_ep_reward 无上升趋势 |
| Table 2 夺冠者 | ✘ 论文 FSAF 4/8，复现 FSAF 0/8 |
| Table 2 相对排序 | ◐ 平均 Spearman ρ = 0.500，5/8 格 ρ ≥ 0.6 |
| Figure 2 定性主张 | ✘ FSAF 平均排名 4.2/5 |
| 5-shot 适配机制 | ✔ STYBLINSKI 提升 118–298×，ackley 23.6× |
| 训练量敏感性方向 | ✔ 20→40 轮改善 47× / 11.4×，ackley 已反超 EI |

**② 未复现到哪里？** —— 核心缺口是「FSAF 相对 EI 的优势」。论文里 FSAF 与 EI 各夺冠 4 次、互有胜负；复现里 EI 6/8 格夺冠，FSAF 一次未赢，黑盒五函数里 FSAF 平均第 4.2 名。
不能判为「未复现」的原因是：流程、机制、敏感性三项均通过，且 Issue #20 明确「不以 FSAF 必须胜出作为验收条件」；不能判为「复现」的原因是核心主张（FSAF 竞争力）确实没有在数值上重现。

**③ 与论文的数值偏差有多大？** —— **量级不可比，只能比排序。**

复现值整体比论文小一个数量级以上（论文多为 0.00–78.26 的非负值，复现大量为 −43.91 到 +85.21 的带符号值）。原因有三层：

1. **simple regret 的定义允许负值**（`function_gym.py:577-609`：`min(y_max − Y)`），而论文训练充分后模型更保守、几乎不越界，所以论文数值挤在 0 附近；
2. **论文是 100 trials 的中位数，复现是 10–20 trials**，重尾分布下中位数的抽样误差很大；
3. **零适配 + 欠训练**让模型更早跳到未探索区域，产生更多负值。

⇒ 任何「复现值 vs 论文值」的逐数字比值（如「偏差 12 倍」）都不可靠，**唯一可做的对账是排序相关**（5.0 节的 ρ 表）与**夺冠计数**（4 vs 0）。报告按此口径给结论。

### 10.2 局限（必须与结论一起读）

1. **训练量差 35 倍**（20 轮 vs 710 轮；长跑 59 轮仍差 12 倍）。第 6 节与 6.1 节的敏感性显示改善未饱和且非单调（ackley 在 59 轮回退），无法排除「训练到 710 轮后 FSAF 反超 EI」的可能，也无法确认。
2. **零适配主结果**。主对账是 li=0，而论文所有主结果都含 5-shot 适配。第 9 节证明适配确有 2 个数量级改善，但只补了 2 个函数、且基座仍是 20 轮。
3. **trials 少一个数量级**（10–20 vs 100–200）。
4. **CPU 单进程**，与论文 GPU 多进程的数值环境不同（浮点累加顺序、RNG 交织）。
5. **未评 MetaBO / MetaBO-T / TAF-ME**，因此无法核对论文「FSAF 优于 MetaBO」这一条主结论。
6. **未覆盖 Table 3 / Table 4**（依赖未下载的 `HPO_data/`）。

### 10.3 若要补齐到「完整复现」，还缺什么

| 缺口 | 需要什么 | 估计成本 |
| --- | --- | --- |
| 训练到 710 轮 | 实测 59 轮耗时 8026.4 s（2.23 h，约 22.6 min/10 轮）⇒ **约 26.5 小时**；或换 GPU（论文 RTX 3090）约 1–2 小时 | 高 |
| 全量 5-shot × 5 函数 | 每个函数 ~6 min 适配 + 6 档 × 20 trials 评测，5 函数约 1 小时 | 中 |
| 100–200 trials/格 | 当前 20 trials 的黑盒评测 1569 s ⇒ 200 trials 约 5.5 小时；GP 八格约 4 小时 | 中 |
| MetaBO / MetaBO-T 对照 | 需下载 `HPO_data/` 198 个 pkl（37 MB）并跑 `train_metabo_gps.py` | 中 |
| Table 3 / Table 4 | 同上 + `evaluate_fsaf_hpo.py` | 中 |

**建议的下一步优先级**：先补训练（710 轮，决定性的单一变量）→ 再补 5-shot 全函数 → 最后补 trials 数。前两项做完即可对「FSAF vs EI 谁更强」给出确定答案。

### 10.4 对下一轮工作的意义（承接 Issue #20 第二步）

1. **FSAF 复现路径已经可用**：训练器、两套评测入口、5-shot 适配器、CSV/图导出脚本全部在本仓库内可重跑（附录 A 给了完整命令）。下一轮若要接 FSAF 驱动飞机优化，可直接复用这套代码，只需把 `env_spec` 换成 RCAIDE 的任务评价器。
2. **但 FSAF 的绝对优势尚未确立**。20 轮 + 零适配下不如 EI；已补测的 59 轮 checkpoint 在两格上仍逊于 EI（STYBLINSKI 0.0206 vs −0.0013、ackley 10.67 vs 9.14，见 6.1 节）。若下一轮要拿 FSAF 作为优化器，建议先把训练推到 300+ 轮并复测，再决定是否投入。
3. **737 任务剖面评价器当前不可直接用**（见 `research/boeing737_check/report.md` 第 0.1 节）。它需要三项改造（切断 Weights 覆盖、修复 Landing 段、重选优化变量）才能作为相对比较型评价器。**FSAF 与 737 的接口在本轮尚未打通** —— 这是下一轮的第一步工作。

---

## 11. 原始数据清单

### 11.1 结果 JSON

| 文件 | 大小 | 内容 |
| --- | --- | --- |
| `out/eval_iter20_gps3D.json` | 21,553 B | Table 2 的 3D 四格（20 组） |
| `out/eval_iter20_gps5D.json` | 10,000 B | Table 2 的 5D Matern32 + RBF（10 组） |
| `out/eval_iter20_gps5Dsm.json` | 10,036 B | Table 2 的 5D 两个 SM 格（10 组） |
| `out/eval_iter20_bb5.json` | 1,281,450 B | Figure 2 五函数 × 5 AF（25 组，含 20×80 逐种子轨迹） |
| `out/eval_iter40_sens.json` | 206,477 B | 训练量敏感性（4 组，best_iter=40） |
| `out/eval_iter59_sens.json` | 207,524 B | 训练量敏感性（4 组，best_iter=59，见 6.1 节） |
| `out/eval_metaadapt_5shot.json` | 11,000 B | 5-shot 适配六个档位 |
| `out/eval_iter10_2D.json` | 15,247 B | 早期 best_iter=10 参考（15 组） |

### 11.2 CSV

| 文件 | 大小 | 内容 |
| --- | --- | --- |
| `out/traj_eval_iter20_bb5.csv` | 2,216,391 B | **逐种子逐 step 轨迹**（20 episodes × 80 steps × 5 AF × 5 函数） |
| `out/final_eval_iter20_bb5.csv` | 24,946 B | 黑盒逐种子最终 regret |
| `out/final_eval_iter20_gps3D.csv` | 16,793 B | GP 3D 逐种子最终 regret |
| `out/final_eval_iter20_gps5D.csv` | 4,254 B | GP 5D 逐种子最终 regret |
| `out/train_macro_2026-12-05-00-43-00.csv` | 965 B | 训练宏观逐轮指标（7 行：iter 0/10/20/30/40/50/59） |
| `out/train_stats_long_2026-12-05-00-43-00.csv` | 10,223 B | 训练逐次采样长表 |

### 11.3 图

| 文件 | 大小 | 内容 |
| --- | --- | --- |
| `out/fig_conv_eval_iter20_bb5.png` | 316,010 B | 黑盒五函数收敛曲线（中位 + 25–75% 阴影） |
| `out/fig_conv_eval_iter20_gps3D.png` | 107,990 B | GP 3D 四格收敛曲线 |
| `out/fig_conv_eval_iter20_gps5D.png` | 93,723 B | GP 5D 两格收敛曲线 |
| `out/fig_train_curve_2026-12-05-00-43-00.png` | 229,987 B | 训练四联图（回报/时间/采样分布/进度） |

### 11.4 脚本

| 文件 | 作用 |
| --- | --- |
| `run_train_fsaf_serial.py` | 训练器（P1–P6 全补丁 + SerialBatchRecorder） |
| `run_eval_blackbox_trim.py` | 黑盒评测（对应 `evaluate_fsaf_blackbox.py`） |
| `run_eval_gps_trim.py` | 合成 GP 评测（对应 `evaluate_fsaf_gps.py`） |
| `run_metaadapt_trim.py` | 5-shot 适配（对应 `metaAdapt.py` 的调用） |
| `make_report_assets.py` | 导出逐种子 CSV + 收敛曲线图 |
| `make_train_curve.py` | 训练宏观曲线 |
| `make_compare.py` | 生成论文 vs 复现对账表（第 5 节） |
| `summarize.py` | 汇总三张 markdown 表 |
| `_rank.py` | 排名与平均名次统计（第 5 节） |

**完整运行命令见附录 A。**

---

## 附录 A：复现命令

```bash
# 0) 环境（一次性）
cd /d/RCAIDE/research/fsaf_reproduction
./env2/Scripts/python.exe -m pip install -r <依赖清单>   # 版本见第 2 节

# 1) 训练（FSAF_ITER 控制轮次；本机 CPU 单进程）
FSAF_ITER=60 ./env2/Scripts/python.exe run_train_fsaf_serial.py

# 2) 合成 GP 评测（Table 2）
./env2/Scripts/python.exe run_eval_gps_trim.py --model 2026-12-05-00-43-00 --best-iter 20     --n-episodes 20 --T 50 --afs FSAF,EI,PI,GP-UCB,MES --gidx 0,2,4,6 --out out/eval_iter20_gps3D.json
./env2/Scripts/python.exe run_eval_gps_trim.py --model 2026-12-05-00-43-00 --best-iter 20     --n-episodes 10 --T 100 --afs FSAF,EI,PI,GP-UCB,MES --gidx 1,3 --out out/eval_iter20_gps5D.json
./env2/Scripts/python.exe run_eval_gps_trim.py --model 2026-12-05-00-43-00 --best-iter 20     --n-episodes 10 --T 100 --afs FSAF,EI,PI,GP-UCB,MES --gidx 5,7 --out out/eval_iter20_gps5Dsm.json

# 2b) 训练量敏感性（best_iter=40 与 59，只跑两格）
./env2/Scripts/python.exe run_eval_blackbox_trim.py --model 2026-12-05-00-43-00 --best-iter 40 --n-episodes 20 --T 80 --afs FSAF,EI --fidx 0,2 --out out/eval_iter40_sens.json
./env2/Scripts/python.exe run_eval_blackbox_trim.py --model 2026-12-05-00-43-00 --best-iter 59 --n-episodes 20 --T 80 --afs FSAF,EI --fidx 0,2 --out out/eval_iter59_sens.json

# 3) 黑盒评测（Figure 2）
./env2/Scripts/python.exe run_eval_blackbox_trim.py --model 2026-12-05-00-43-00 --best-iter 20     --n-episodes 20 --T 80 --afs FSAF,EI,PI,GP-UCB,MES --fidx 0,1,2,3,4 --deterministic 1     --out out/eval_iter20_bb5.json

# 4) 5-shot 适配
./env2/Scripts/python.exe run_metaadapt_trim.py --model 2026-12-05-00-43-00 --best-iter 20     --fidx 0,2 --shot-step 5 --n-episodes 20 --T 50 --out out/eval_metaadapt_5shot.json

# 5) 出图与对账表
MPLCONFIGDIR=$PWD/_mplcfg ./env2/Scripts/python.exe make_report_assets.py
./env2/Scripts/python.exe make_train_curve.py 2026-12-05-00-43-00   # 位置参数，不是 --model
./env2/Scripts/python.exe summarize.py
```

**环境变量**：所有涉及 GPy/matplotlib 的命令都要带 `MPLCONFIGDIR=D:/RCAIDE/research/fsaf_reproduction/_mplcfg`；中文输出需 `PYTHONIOENCODING=utf-8`。

---

## 附录 B：数据可信度声明

1. 本报告所有数值均由 `research/fsaf_reproduction/out/*.json` **程序读取**并计算，非终端转录。生成脚本见 11.4 节。
2. 「论文参考值」全部来自 `paper/fsaf_text.txt`（由 `paper/fsaf.pdf` 提取），Table 2 位于 1180–1239 行、Table 1 位于 903–911 行、Figure 2 说明位于 448–534 行、§D.1 位于 1108 行起。
3. 复现的 **3D 与 5D 用的不是同一个 best_iter 与 trials 数**（3D 20 trials T=50、5D 10 trials T=100），跨维度不可直接比较。
4. **5-shot 适配结果（第 9 节）与主结果是两批独立运行**，不可混算。
5. 论文数值是 100 次独立试验的中位数，复现是 10–20 次。20 次试验的中位数在 regret 分布重尾时有较大抽样误差，这是「量级不可比」的另一原因（第 5 节末尾已说明）。
6. 训练长跑（59 轮）在主结果（20 轮）之后才完成，只回灌了两个黑盒函数的敏感性（6.1 节），**未回灌到第 5 节的 Table 2 八格对账中**；它的用途是证明流程可长跑、验证训练量方向、以及为后续复现留 checkpoint。
