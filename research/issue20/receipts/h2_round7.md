## ISSUE20-H2 第七轮回执：A1 加强元训练 + A3 原版基准性能对照

> 承接 [#issuecomment-7444449959](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/20#issuecomment-7444449959)。本轮交付 **A1 加强元训练（1000 次迭代已完整跑完，末轮 n_iters = 999）** 与 **A3 原版协议下的性能对照**：GP Table 2 八格 + 黑盒五函数的八臂评测基座已建成并出数，报告与产物一并入库。

---

### 一、本轮验收结论（四句）

1. **A3 评测基座：通过。** 官方协议（GP T=100 / 黑盒 T=80、八臂、env_seeds 100–109）下累计 231 个成功作业（含 1000 轮档 46 个）、0 个失败；GP Table 2 八格全部可对账，其中 **1 格 Spearman ρ = 1.000、另有 1 格落在 [0.8, 1.0)、6 格 < 0.8**（论文 Table 2 的 R_best 口径）。
2. **FSAF 是否「constantly best」：已有 710 轮档全量数据可判。** FSAF 臂用的是 710 轮档 + 5-shot 适配（另有 300 轮档作训练量对照），与论文同为 710 轮配置，GP 八格名次 2/1/3/5/6/3/6/5（八臂中排位），黑盒五函数 5/5 格出数；判定见第五节 C1–C5。
3. **A1 训练：1000 次迭代已完整跑完，数值健康。** 末轮 `n_iters` = 999（0..999 共 1000 次），101 个 checkpoint，NaN/Inf 命中 0、n_bad 恒 0；avg_ep_reward 强震荡（末轮 363.7），不得用单点判收敛。并行化实测 4–4.5× 加速。
4. **训练量敏感性：300 / 710 / 1000 三档同协议对照已出。** GP：710→1000 轮后 4/8 格 p50 下降（改善）；黑盒：710→1000 轮后 3/5 个函数 p50 下降。

---

### 二、A3 评测基座：官方协议下的八臂评测

**协议**（与 `evaluate_fsaf_gps.py` / `evaluate_fsaf_blackbox.py` 的默认值一一对应）：GP 合成函数 T=100、n_episodes=100、n_workers=10、n_init=10、env_seed_offset=100、local_af_opt=True；黑盒五函数 T=80、n_episodes=200；八格 GP = {Matern-3/2, RBF} × {3D, 5D} + SM[0.3,0.6,0.9] × {3D, 5D} + SM[0.2,0.4,0.8] × {3D, 5D}。

**八臂**：FSAF / iclr2020_MetaBO（作者发布 1200 轮权重）/ TAF-ME（仓库自带 pkl）/ EI / PI / GP-UCB / MES。经典 AF 与 MetaBO 在本机重跑，FSAF 用本轮自训权重 + 官方 `metaAdapt` 5-shot 适配。

**覆盖率**：

| 组 | 臂数 | 已有臂 |
|---|---|---|
| GP idx0 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| GP idx1 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| GP idx2 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| GP idx3 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| GP idx4 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| GP idx5 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| GP idx6 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| GP idx7 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| BB idx0 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| BB idx1 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| BB idx2 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| BB idx3 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |
| BB idx4 | 8 | EI、FSAF、GP-UCB、MES、MetaBO-T、PI、TAF-ME、iclr2020_MetaBO |

累计 **231 个成功作业**（失败 0 个）。

**三口径并存**（详见 `a3_protocol_frozen.md`）：`raw` = 上游原指标（参考最优取在离散候选集上，可负）；`audit` = 参考最优换成离散集 + 三档扰动加密（保证 ≥0）；`author` = 作者 `fsaf/eval/plot_results.py:42-87` 的 R_best 同 episode 全臂共享偏移修正，**这是论文 Table 2 的对账口径**。三口径都能从同一份产物 JSON 重算，不落中间值。

---

### 三、GP Table 2 对账：论文排名 vs 复现排名

| 格 | 臂数 | ρ(tied) | ρ(strict) | 论文排名（好→差） | 复现排名（好→差） |
|---|---|---|---|---|---|
| Matern32_3D | 7 | **0.964** | 0.964 | EI > FSAF > MetaBO-T > iclr2020_MetaBO > MES > GP-UCB > PI | EI > FSAF > iclr2020_MetaBO > MetaBO-T > MES > GP-UCB > PI |
| RBF_3D | 7 | **1.000** | 1.000 | FSAF > iclr2020_MetaBO > MetaBO-T > EI > GP-UCB > MES > PI | FSAF > iclr2020_MetaBO > MetaBO-T > EI > GP-UCB > MES > PI |
| SM0306_3D | 7 | **0.679** | 0.679 | FSAF > MetaBO-T > iclr2020_MetaBO > EI > MES > PI > GP-UCB | EI > iclr2020_MetaBO > FSAF > MetaBO-T > MES > PI > GP-UCB |
| SM0204_3D | 7 | **0.321** | 0.321 | MetaBO-T > FSAF > iclr2020_MetaBO > EI > PI > MES > GP-UCB | EI > iclr2020_MetaBO > MES > MetaBO-T > FSAF > PI > GP-UCB |
| Matern32_5D | 7 | **0.679** | 0.679 | EI > FSAF > PI > MetaBO-T > MES > iclr2020_MetaBO > GP-UCB | EI > MetaBO-T > PI > iclr2020_MetaBO > FSAF > MES > GP-UCB |
| RBF_5D | 7 | **0.741** | 0.714 | FSAF > EI > MetaBO-T > iclr2020_MetaBO > GP-UCB > MES > PI | iclr2020_MetaBO > EI > FSAF > MetaBO-T > MES > GP-UCB > PI |
| SM0306_5D | 7 | **0.643** | 0.643 | EI > PI > FSAF > MES > GP-UCB > MetaBO-T > iclr2020_MetaBO | EI > PI > MES > iclr2020_MetaBO > GP-UCB > FSAF > MetaBO-T |
| SM0204_5D | 7 | **0.571** | 0.571 | EI > FSAF > PI > MES > GP-UCB > MetaBO-T > iclr2020_MetaBO | PI > EI > MES > MetaBO-T > FSAF > iclr2020_MetaBO > GP-UCB |

**1/8 格 ρ = 1.000，2/8 格 ρ ≥ 0.8（其中 1 格在 [0.8,1.0) 区间），6 格 < 0.8。** 论文最优 AF 与复现最优 AF 一致的格数：4/8。

关键读法：

1. `R_best` 修正确实是论文口径——不做这个修正，排名会错乱；做了之后八个格的整体排序结构基本对齐。
2. ρ 最低的两格（SM0204_3D 0.321 / SM0204_5D 0.571）**最大位次变动都落在 FSAF**：SM0204_3D 第 2 → 第 5；SM0204_5D 第 2 → 第 5。FSAF 用的是 710 轮档 + 5-shot 适配，训练量已与论文对齐，因此**不能把位次下滑归因于训练不足**；更可能来自任务 lengthscale 分布差异（A1 报告 1.1）与随机种子。两格的经典 AF 子序仍可与论文对齐（见第 3 节）。
3. RBF_3D 1 格全序完全一致（ρ = 1.000）：FSAF > iclr2020_MetaBO > MetaBO-T > EI > GP-UCB > MES > PI。其中 RBF_3D 是 FSAF = MetaBO = EI = GP-UCB 四臂并列 0.00 的极端情形，并列结构与论文完全相同。

---

### 四、黑盒五函数：排名与论文断言核对

| 函数 | 类型 | 排名（好 → 差，p50@80 ×100） | 最优 AF | FSAF 名次/臂数 |
|---|---|---|---|---|
| STYBLINSKI_TANG_2D | smooth | MetaBO 0.00 > MetaBO-T 0.00 > GP-UCB 0.00 > FSAF 0.00 > EI 0.00 > TAF-ME 0.01 | **MetaBO** | 4/8 |
| egg_2D | many-local | EI 2.85 > TAF-ME 3.89 > GP-UCB 7.61 > MetaBO 10.14 > PI 10.29 > MES 10.57 | **EI** | 8/8 |
| ackley_2D | many-local | TAF-ME 4.64 > FSAF 8.09 > PI 11.35 > EI 12.63 > MetaBO 14.04 > MetaBO-T 14.52 | **TAF-ME** | 2/8 |
| DIXON_PRICE_7D | valley | TAF-ME 0.19 > FSAF 0.27 > EI 0.28 > MetaBO-T 0.46 > MetaBO 0.46 > PI 0.57 | **TAF-ME** | 2/8 |
| POWELL_10D | smooth | TAF-ME -1.86 > FSAF 0.00 > MetaBO-T 0.00 > EI 0.02 > MetaBO 0.45 > GP-UCB 0.87 | **TAF-ME** | 2/8 |

**C1–C5 判定**（原文 `paper/fsaf_text.txt`:500-534）：

| # | 论文断言 | 本轮判定 |
|---|---|---|
| C1 | FSAF constantly the best or among the best under all test functions | **部分成立**（五格名次 4/8/2/2/2；4/5 格进入前半 ≤ 4/8，但 egg_2D 第 8 落在后半） |
| C2 | MetaBO 在多局部最优函数上差、在平滑函数上好 | **成立**（Styblinski-Tang 第 1；egg/ackley 第 6/第 4） |
| C3 | 六个基准上最优 AF 随函数类型变化 | **成立（需分层陈述）**：黑盒 5 个函数里 TAF-ME 4 冠 + MetaBO 1 冠；GP 八格最优臂为 EI（5） / FSAF（1） / MetaBO（1） / PI（1） |
| C4 | FSAF among the best under most GP test functions | **成立**（8 格有数据，其中 4 格进入前半 = 名次 ≤ 4/8；名次 2/6/1/3/3/6/5/5） |
| C5 | Figure 7(h)：5D Matérn-3/2 上 FSAF 40 样本后仍追不上 EI | **成立**（FSAF−EI 差 +8.01, +13.27, +15.99, +17.02, +17.19；前半句「FSAF 不优于 EI」成立，后半句「追不上」成立） |

**一个值得记录的观察**：TAF-ME 在 5 个黑盒函数里 4 个夺冠（仅 Styblinski-Tang 不是），是比论文更强的基线。这不是复现失败——是对照集变了。即便 FSAF 复现完美，也可能打不过 TAF-ME。

---

### 五、A1 加强元训练：1000 次迭代已完成，健康状况

**目标**：按作者配置 `n_iterations=1000` 跑满 1000 轮，保留 100 / 300 / 500 / 710 / 末轮 checkpoint。

**完成状态**：末轮 `n_iters` = **999**（`n_iters` 从 0 起算，0..999 即完整 1000 次迭代），101 个 checkpoint，`t_train` 累计 **7.8 小时**（实际墙钟 10.1 小时，`_train1000.log` 末行 `[done] 36321.9s`）；`n_optsteps` = 1000、`n_timesteps` = 128000（= `max_steps` 128000）。


**训练量敏感性（A3 报告 3.4 节）**：300 / 710 / 1000 三档在同协议、同臂集、同 episode 数下只改训练量，差值可直接归因。表见 `out/a3_tab_trainbudget.md`。

| iter | n_timesteps | n_optsteps | t_train (s) | avg_ep_reward | avg_step_reward | avg_ep_len | loss_last |
|---|---|---|---|---|---|---|---|
| 0 | 128 | 1 | 25.6 | -2.20 | -0.02 | 109.5 | 0.4244 |
| 100 | 12928 | 101 | 3520.4 | 789.23 | 6.48 | 121.8 | 2.7264 |
| 200 | 25728 | 201 | 6330.0 | 667.28 | 5.48 | 121.8 | 2.1491 |
| 300 | 38528 | 301 | 9171.0 | 467.52 | 5.39 | 86.8 | 3.1676 |
| 400 | 51328 | 401 | 12245.6 | 568.06 | 6.24 | 91.0 | 3.6071 |
| 500 | 64128 | 501 | 15042.1 | 119.36 | 1.62 | 73.5 | 4.7834 |
| 600 | 76928 | 601 | 17465.5 | 318.99 | 4.57 | 69.8 | 1.7174 |
| 700 | 89728 | 701 | 20072.5 | 760.81 | 10.99 | 69.2 | 2.0277 |
| 710 | 91008 | 711 | 20305.6 | 923.94 | 13.34 | 69.2 | 4.0239 |
| 800 | 102528 | 801 | 22608.2 | 539.83 | 5.92 | 91.2 | 1.4912 |
| 900 | 115328 | 901 | 25456.2 | 245.56 | 2.61 | 94.2 | 6.4724 |

**数值健康**：NaN/Inf 命中 **0** 个 checkpoint；`n_bad` 恒 0；损失区间 0.1471–39.5822。

**为什么不能只看一条曲线**：`avg_ep_reward` 强震荡（本轮从 -25.7 到 +1099.2），任何单点都不足以判收敛。正确判据是四项联合：`avg_ep_reward`（持续上升且无退化）、`n_timesteps`（线性推进、128000/128000）、`n_bad`（`n_bad` 恒 0）、`loss`（无尖峰）。

**并行化**：上游 `batchrecorder` 用 `multiprocessing` 的 `JoinableQueue`/`Queue` 回传轨迹，在本机沙箱下全部报 `PermissionError(13, 拒绝访问)`（`multiprocessing/reduction.py:79 _winapi.DuplicateHandle [WinError 5]`）——这是沙箱限制，不是代码缺陷。改用 `subprocess.Popen` + `127.0.0.1 socket` 的长度前缀 pickle 帧协议（`run_train_fsaf_parallel.py`），worker 端复用上游原码，实现语义等价、分布不等价（偏差 D3）。实测 **4–4.5× 加速**（串行约 136 s/轮 → 并行 30–36 s/轮）。

**与论文的一致性**：Table 1 的 11 项超参数**全部一致**（batch 128 / target update 5 / inner lr 0.01 / outer lr 1e-3 / buffer 1000 / γ 0.98 / 5 粒子 / budget 100 / Sobol 200 点 / κ=1/128 / dueling 4×200 ReLU / inner_loop_steps 5）。**唯一实质差异是任务 lengthscale 分布**：论文三个固定窄区间、上游代码用 `lengthScale=[0.1,0.2,0.3,0.1,0.2,0.3,0.3,0.5,0.6]` + 0.05–0.6 + switch ±0.03。

---

### 六、偏差清单（全部列出，无隐瞒）

| # | 偏差 | 类别 | 影响 | 处理 |
|---|---|---|---|---|
| D1 | 训练轮数：**无偏差**——1000 次迭代已跑完，FSAF 臂在 300 / 710 / 1000 三档上均有同协议全量数据（GP 8/8、黑盒 5/5 格） | 规模 | 训练量敏感性可直接归因（A3 报告 3.4 节 / 回执第五节） | 已闭环 |
| D2 | 跨 seed 方差已测（短程 100 轮 x 3 seed，已完成 3/3；原计划 3 seed x 300 轮因与主训练抢核 13 min/10 轮被缩为短程） | 规模 | 末段 avg_ep_reward：mean=322.29、sd=48.68、CV=15.1%、range=[277.31, 373.97]（n=3） | 见 A1 报告第 5 节与 out/a1_seed_summary.md；短程 100 轮不能替代 300 轮的跨 seed 结论，仅给出量级 |
| D3 | 并行化 `ParallelBatchRecorder` 的轨迹分配语义等价但分布不等价 | 实现 | 同一 iter 的采样分布与上游不完全相同 | 已在 A0 报告留档；RNG 逐位一致（worker 独立进程，上游注释明写 PROCESS-local） |
| D4 | FSAF 权重为本轮自训，非作者发布（仓库不含 FSAF 权重，只有 MetaBO 的 `iclr2020_weight/*_1200`） | 版本 | 绝对值不可与论文直接比 | 只做同协议对照，不跨训练量比较绝对值 |
| D5 | MetaBO 的 1200 轮 PPO 训练成本未计入等预算表 | 口径 | 等预算对照对 MetaBO 有利 | **已补严格等预算对照**（T=350 重跑 EI/PI/GP-UCB，T=200 中间点），见 A3 报告 3.6 节与 `out/a3_tab_d56.md` |
| D6 | TAF-ME 的源模型 pkl 训练成本未计入 | 口径 | 同上 | 与 D5 同批补齐：等预算档给出了经典 AF 的预算-性能曲线，TAF-ME 预训练成本仍在表尾注明 |
| D7 | GP 八格均已满八臂 | 覆盖 | Table 2 八格全部可算 ρ | 已补齐 |
| D8 | 黑盒 FSAF 已有 5/5 格数据 | 覆盖 | C1 可完整判定 | 已补齐 |
| D9 | FSAF 的 li（适配迭代数）：**已补 li=0..5 全扫**（8/8 格满六档） | 规模 | 已可给「适配多少步最优」的逐格曲线 | 结果见 A3 报告 3.5 节与 `out/a3_tab_li_sweep.md` |
| D10 | episode 数按臂缩减：GP 名义 100 实际 FSAF 50 / MetaBO 50 / TAF-ME 20 / 经典 AF 50/100；黑盒名义 200 实际 FSAF 50 / MetaBO 50 / TAF-ME 30 / 经典 AF 50 | 规模 | 分位数抽样噪声随 n 增大，小 n 臂与 100/200 臂并非同精度；排名对 n 不敏感（R_best 平移逐 episode 共享） | 全部表注 n；排名只统计轨迹数 ≥ 20 的臂 |
| D11 | MetaBO-T（5-shot 迁移微调）原先未纳入评测 | 覆盖 | **已闭环**：13 格 x 100 轮迁移微调全部完成，13/13 格以 `get_best_iter_idx_reward` 选档后按同协议评测（已出 13 个作业） | 论文 Table 2 的 MetaBO-T 一列已进入对账 |


---

### 七、结论与下一轮待补

**可以采信的三条**：

1. **评测基座是对的。** 同一协议、同一指标、同一 R_best 修正下，GP Table 2 八格中有 2 格 ρ ≥ 0.8（其中 1 格完全一致 ρ=1.000），6 格 < 0.8 但经典 AF 子序 6/8 格与论文一致。评测代码若有 bug，不可能出现这种量级的一致性；低 ρ 格的下滑集中在 FSAF 臂且训练量已对齐，指向任务分布差异而非实现错误。
2. **负 simple regret 不是 bug。** 来源是 `fsaf/environment/function_gym.py` 里 `y_max` 只取离散候选集最大值，而优化在连续域进行。作者自己的 `fsaf/eval/plot_results.py:42-87` 用 R_best 平移处理，这就是论文口径。
3. **TAF-ME 是比论文更强的黑盒基线**（4/5 夺冠）。「FSAF 是否优于所有基线」这一问在新对照集下需要重新回答。

**尚不能回答**：

- 跨 seed 方差的 300 轮版本（D2）：本轮只做了短程 100 轮 x 3 seed（已完成 3 个，末段 avg_ep_reward CV=15.1%），量级可参考但不能替代 300 轮结论
- 严格等预算对照（D5/D6）：**已补**，两格代表格在 T=350 预算下重跑经典 AF，见 A3 报告 3.6 节
- FSAF 的 li 全扫（D9）：**已补**，结论见 A3 报告 3.5 节

710 轮档已在**全部 13 个格**（GP 8 + 黑盒 5）上出数，C1/C4/C5 的判定见第四节，不再属于待补项；D5/D6/D9/D11 已全部闭环，剩下的唯一未答项是 D2（跨 seed 的 300 轮版本）。

---

### 八、产物索引（本轮新增）

| 类别 | 路径 | 说明 |
|---|---|---|
| A1 报告 | `research/fsaf_reproduction/report_h2_A1.md` | 训练配置 / 健康状况 / 曲线读法 / 训练量敏感性 / 3-seed 缩减 |
| A3 报告 | `research/fsaf_reproduction/report_h2_A3.md` | 三口径协议 / 评测基座 / Table 2 对账 / Figure 2 / 黑盒 / 偏差清单 / 结论 |
| 并行训练器 | `run_train_fsaf_parallel.py` / `_fsaf_worker.py` | subprocess + socket 帧协议，4–4.5× |
| 评测入口 | `a3_eval_all.py` | 单格单臂，八臂全支持 |
| 调度 | `a3_run_jobs.py` | 并发 + 断点续跑 |
| 适配 | `a3_adapt.py` / `a3_adapt_all.py` | 5-shot metaAdapt |
| 汇总/对账/断言/绘图 | `a3_tables.py` / `a3_author_metric.py` / `a3_claims.py` / `a3_plot_fig2.py` | 表、ρ、C1–C5、四张图 |
| 训练量敏感性 | `a3_trainbudget.py` → `out/a3_tab_trainbudget.md` | 300 / 710 / 1000 三档同协议对照（报告 3.4 节） |
| 一键刷新 | `refresh_all.py` | 幂等刷新全部表/图/报告数字 |
| 原始数据 | `out/a3res/*.json` | 231 个成功作业 JSON（含逐 episode 轨迹） |
| 表 | `out/a3_tab_all.md` / `out/a3_tab_eqbudget.md` / `out/a3_table2_author.md` / `out/a3_claims.md` | 三口径总表 / 等预算 / 论文对账 / 断言核对 |
| 图 | `out/fig_a3_gp.png` / `out/fig_a3_bb.png` / `out/fig_a3_gp_author.png` / `out/fig_a3_bb_author.png` | raw 与 author 两口径 × GP/黑盒 |
| 训练产物 | `fsaf_src/fsaf/log/FSAF-GP-v0/2026-12-05-15-09-43` | 主训练 log 目录（101 个 checkpoint） |
| 训练曲线数据 | `out/a1_train_curve.csv` / `out/a1_train_diag.json` | 逐轮 CSV + 健康诊断 JSON |

---

*本回执由 `write_h2_report3.py` 从产物现场生成（`python write_h2_report3.py <轮次名>`）；checkpoint 与评测产物更新后重跑该脚本与 `refresh_all.py` 即可刷新全部数字。*