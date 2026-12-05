# ISSUE20-H2 / A2 核心机制验收报告

- 上游：`pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae`
- 训练产物：`D:/RCAIDE/research/fsaf_reproduction/fsaf_src/fsaf/log/FSAF-GP-v0/2026-12-05-15-09-43`（并行训练器 1000 轮运行，本报告取用 checkpoint 150）
- 环境：`D:/RCAIDE/research/fsaf_reproduction/env2`（Python 3.11.17 / torch 2.8.0+cu128 / numpy 1.23.5 / GPy 1.13.1 / gym 0.17.1）
- 本报告回答：**FSAF 的核心机制是否被完整复现并可运行**。它不是性能报告（性能对照在 A3，且 A3 只在 A2 通过后启动）。

## 0 一句话结论

**核心机制验收：通过（5/5 条原子链均有源码入口、配置值与运行证据支撑）**。同时给出三条必须在 A3 中保持的口径边界（第 4 节），其中「5-shot ≠ 5 次函数评价」「适配后性能方向不作结论」两条最关键。

## 1 验收方法

不依赖「代码看起来一样」，而用三类可复核证据：

1. **源码入口**：机制在哪个文件哪一行实现（行号基于上游 SHA 的原始文件，未改动的行）。
2. **配置值**：运行时实际取值（从 `train_fsaf.py` / `evaluate_fsaf_blackbox.py` 现场读出，不是照抄论文）。
3. **运行证据**：在真实 checkpoint 上跑出的指纹、梯度、kernel、动作与 regret 序列（`a2_probe.py` / `a2_adapt_smoke.py` / `a2_adapt_chain.py` / `a2_adapt_chain_eval.py` / `a2_theta_ab.py`）。

判据：一条链只有在「入口存在 + 配置非空 + 运行时留下可验证痕迹」三项同时成立时记为通过；任一项缺失记为部分通过。

## 2 机制—源码入口—配置—运行证据表（五条原子链）

| # | 机制 | 源码入口（上游 SHA 行号） | 配置（运行实取值） | 运行证据 | 判定 |
|---|---|---|---|---|---|
| M1 | 源任务分布与 GP/BO 状态、动作构建 | `train_fsaf.py:26-30`（lengthScale / dim / kernels）；`fsaf/environment/function_gym.py:43` `general_setting`、`:91-103` cardinality、`:117-139` features / observation_space / action_space、`:233` `draw_new_function`、`:508` `get_state` | 9 个任务 = 3 核 × 3 lengthscale：`lengthScale=[0.1,0.2,0.3,0.1,0.2,0.3,0.3,0.5,0.6]`、`kernels=[RBF]×3+[Matern32]×3+[SM]×3`、`kernel='Matern32'`、`dim=[3]`、`lengthscale_low/high=0.05/0.6`、`noise_var=0.1`、`signal_var=1.0`、`T_min=30/T_max=100`、`n_init_samples=0`、`cardinality_domain=200`、`features=[posterior_mean,posterior_std,incumbent,timestep_perc]`、`task_size=3` | `a2_probe.json.M1_spaces`：observation_shape **[200,4]**、n_features **4**、action_space_n **200**、cardinality_xi_t **200**、xi_t_shape **[200,3]**（200 个 Sobol 候选点 × 3 维）；`M1_task_distribution`：9 任务、switch_task 抖动 ±0.03（源码 `batchrecorder.py:427-433` 把 `f_opts[kernel]`、`general_setting(D)`、`lengthscale_low/high=±0.03` 一起播给 worker） | 通过 |
| M2 | 原版 RL（Q/采集策略）训练、示范先验与 replay 更新路径 | `fsaf/policies/policies.py:29` `class NeuralAF`、`:42` `demoPolicy=EI(...)`、`:66-88` dueling 前向、`:113-132` `act`；`fsaf/RL/DQN.py:108` `Adam([self.theta])`、`:109` CosineAnnealingLR、`:124-131` 18 个 `CustomPrioritizedReplayBuffer`、`:236-313` `optimize_on_batch`；`fsaf/RL/batchrecorder.py:129-221` `EnvRunner.record_batch` | `batch_size=128`、`lr=1e-3`、`inner_lr=1e-2`、`gamma=0.98`、`buffer_size=1e3`、`prior_alpha=0.3`/`prior_beta=0.6`、`n_steps=3`、`max_norm=40`、`target_update_interval=5`、`demo_prob=1/128`、`arch_spec=4×[200]`、`num_particles=5`、`using_chaser=True` | ① 指纹：`weights_150` sha256=`69700eb1…`、`theta_150` sha256=`6d46b4d0…`、pi 状态指纹 `59e750b7…`（`a2_probe.json.M2_fingerprint`）；② `theta` shape **[5, 243202]**，与 pi 参数总量 **243202** 完全相等（`match_theta_vs_pi=true`）；③ 内层梯度：20 个参数张量**全部**有非零梯度（20/20），grad_norm_total=**4.855089**，loss=**3.238205**；求梯度后 pi 指纹不变（`pi_unchanged_by_grad=true`）⇒ autograd.grad 只产梯度、真正写回由 worker `load_state_dict` 完成；④ 示范路径：`M5_closed_loop` 中 `a_greedy` 与 `a_demo` 不同（t=0: 0 vs 56；t=1: 62 vs 173）⇒ EI 示范策略与 epsilon-greedy 采集策略两路并存，与 `policies.py:122-132` 的 demoFlag 分支一致 | 通过 |
| M3 | Bayesian MAML：元参数/粒子与内外层更新（按源码核实） | `fsaf/RL/DQN.py:84-107`（theta 初始化）、`:453-471`（每个粒子内层：`get_weights_target_net` → `p.data.copy_` → `sampling_data` → `optimize_on_batch` → `autograd.grad`）、`:473-476`（`kernel()` + SVGD 更新 `q = theta − inner_lr*(K@distance_NLL − grad_kernel)/len(names_weights_copy)`）、`:360-388` `kernel`、`:480-505`（inner_loop_steps−1 次续算）、`:507-536`（外层 + chaser + clip + optimizer.step） | `num_particles=5`、`inner_loop_steps=5`、`outer_w=0.01`、`task_size=3`、`max_norm=40`、优化器 **Adam([self.theta])**（只优化元参数，不优化 pi）、scheduler `T_max=max_steps/batch_size`、`eta_min=lr/100` | ① 粒子结构：5 粒子 × 243202 维，逐粒子 L2 范数 43.2766–43.4962；② **SVGD kernel 实测**：对角 0.00770–0.00778（远小于 1，非单位核），off-diagonal max **0.0007**；③ 粒子两两余弦相似度 0.0811–0.0906（近正交，Xavier 初始化 + 独立更新）；④ `pi.set_requires_grad(False)` 之后 20 个参数张量**全部** requires_grad=False（`M3_frozen_after_set_requires_grad_false=true`）；⑤ 内层梯度 20/20 非零（见 M2） | 通过 |
| M4 | 冻结源模型后经官方 `metaAdapt` 少样本适配 | `fsaf_src/metaAdapt.py:24` `def metaAdapt(best_iter, iter, dim, kernel, shot, logpath, shot_path, env_spec=None)`；`:31-64` dqn_spec（**ML=True**、`load=True`、`load_itr=best_iter`、`load_path=logpath`、`inner_loop_steps=1`、`seed=1000`、`batch_size=50`、`n_workers=shot`）；`DQN.py:58-82`（从 `weights_{load_itr}`/`theta_{load_itr}` 载入）、`:478`（ML 分支 **原地更新 theta**，不产生 pi 梯度） | 本机实跑 `metaAdapt(best_iter=150, iter=5, dim=2, kernel='RBF', shot=5, env_spec=<blackbox FSAF-2Dackley>)`：T=30、n_init_samples=0、reward_transformation='neg_log10'、batch_size=50、1 次迭代 5 条轨迹 | ① 产物齐全：`shotadapt_a2chain5/` 含 `weights_0..4`/`theta_0..4`/`stats_0..4`/`params_0..4`（22 个文件）；② **theta 确实被更新**：源 theta norm **98.21398** → 适配后逐轮 98.17027 / 98.21782 / 98.19988 / 98.25581 / 98.24348，sha256 每轮都变（`a2_adapt_chain.json.theta_chain`）；单次 1 轮适配（`a2_adapt_smoke.json`）delta_norm=**0.77405**、rel_change=**0.788%**、cosine=**0.9999989**、5 粒子位移 0.34599–0.34633（均匀微调）；③ **pi 未被优化**：`stats_0..4` 的 `n_optsteps` **恒为 0**、`losses` 长度 **0**、`n_iters` 0→4、每轮 `n_timesteps` +50（50/100/150/200/250）⇒ ML 分支只更新元参数，不产生策略梯度步；④ 时间：5 轮适配 wall **272.1 s**（`t_batch` 10.6–11.0 s，13 sps，单进程串行） | 通过 |
| M5 | 适配后参数实际用于序贯 BO 决策（完整闭环） | `fsaf/eval/evaluate.py:51` `load_fsaf_policy`、`:121-138`（**只有 `eval_spec["bmaml"]=True` 才载入 `theta_{load_iter}`**）、`:161-167`（BatchRecorder + `set_worker_weights(pi, theta, latent)` + `record_batch`）；`fsaf/RL/batchrecorder.py:148-172`（theta 非 None 时逐粒子 `get_weights_target_net` → `p.data.copy_` 覆盖 pi 权重后再取动作）；`function_gym.py:203` `step`（`add_data`→`get_reward`→`update_gp`→`optimize_AF`→`get_state`） | `evaluate_fsaf_blackbox.py:199-212` 的 eval_spec 固定 `"bmaml": True`；`test_iters=[0,1,2,3,4,5]`，li=0 用 `load_iter=best_iter`、li>0 用 `load_iter=li-1`；`n_workers=10`、`n_episodes=200`（官方预算；本报告为机制冒烟，用 n_episodes=10、T=30） | ① **闭环逐步证据**（`a2_probe.json.M5_closed_loop`，6 步）：每步 `gp_updated_each_step=true`（`n_data` 严格递增）、`action_from_policy=true`（动作为策略 argmax 的索引）、`demo_policy_differs=true`；② **theta 因果对照**（`a2_theta_ab.json`，固定环境/种子，只改 theta）：`a_no_theta`（theta=None）final median regret=**0.180836**、`b_theta_source`（theta_150）=**0.0785523**、`c_theta_adapted`（适配后 theta_0）=**0.108457**；逐时刻平均后悔轨迹 `diff_a_vs_b_max=0.153072`、`diff_b_vs_c_max=0.065562`，两条轨迹均 **不完全相同** ⇒ theta 参与决策，且**适配后的 theta 改变了决策**；③ 适配档位扫描（`a2_adapt_chain.json`，n_episodes=10、T=30）：li=0..5 的 final median regret = 0.122634 / 0.150426 / 0.122182 / 0.211495 / 0.192988 / 0.171415 | 通过（机制）/ 方向不作结论（见第 4 节） |

## 3 逐条说明与边界

### 3.1 M1：源任务分布与论文是「近似、不等价」

论文附录给出的训练任务 lengthscale 区间是三个固定窄区间 [0.07,0.13] / [0.17,0.23] / [0.27,0.33]；上游 `train_fsaf.py:26` 用的是 `lengthScale=[0.1,0.2,0.3,0.1,0.2,0.3,0.3,0.5,0.6]` 配合 `lengthscale_low/high=0.05/0.6`，且每次 `switch_task` 在 ±0.03 内抖动（`batchrecorder.py:427-433`）。两条分布**覆盖同一量级但形状不同**（上游更宽、且 SM 任务延伸到 0.5/0.6）。这一点在 A0 报告中已记录，A3 引用时必须沿用「近似、不等价」，不能写成「完全一致」。

### 3.2 M2：pi 与 theta 的分工是这套方法的关键

`DQN.py:108` 的优化器是 `Adam([self.theta])`——**pi 从不在主进程被优化**。pi 的权重只在内层被 worker 的 `p.data.copy_(w)` 临时覆盖（`batchrecorder.py:155-173`），采样完成后不保留。所以：

- 训练结束后 `weights_N` 保存的是「初始化的 + 内层最后一次载入的」策略网络，而**真正的学习结果在 `theta_N`（元参数）里**；
- 这解释了为什么 A2 探针里「求梯度前后 pi 指纹不变」——梯度只回传给 theta 的 SVGD 更新，不落到 pi。

这条是整个复现的口径基础，A3 的 checkpoint 选择也因此必须以 `theta_N` 为准。

### 3.3 M4：「适配」在源码里是纯元参数更新

`metaAdapt` 把 `ML=True` 传给 DQN，`DQN.train` 的 ML 分支（`:478`）直接 `self.theta = self.theta − inner_lr*(K@distance_NLL − grad_kernel)/...`，并跳过 optimizer/scheduler/backward（`:526-536` 被 `if not self.params["ML"]` 包住）。实测 `n_optsteps` 恒 0、`losses` 为空，与源码完全一致。

同时 **`weights_0` 不等于源 `weights_150`**（`weights_0_vs_source_l2=1.76898`）：`weights_0` 是内层最后一次 `p.data.copy_(w)` 后的策略网络快照，不是「适配后的源模型」。官方评测在 li=0 时用的是 `shutil.copy` 从源 logpath 复制过来的 `weights_{best_iter}`（`evaluate_fsaf_blackbox.py:86-90`）。这条容易被误读，必须写明。

### 3.4 M5：适配档位扫描不是性能结论

li=0..5 的 median 在 0.12–0.21 之间**非单调**（li=2 最好、li=3 最差），单格 10 episodes、T=30、单函数（ackley 2D）。这只能说明「不同 checkpoint 会给出不同决策」这一机制事实，**不能用于判断适配是否有益**。真正的适配收益评估需要 A3 的官方预算（n_episodes=200、T=50、5 个黑盒函数、100 trials）+ 多种子，并且要区分「适配轨迹数」「内循环步数」「每条轨迹的函数评价数」。

## 4 A3 必须遵守的四条口径边界

1. **5-shot ≠ 5 次函数评价。** 官方 `shot_step=5` 是 `metaAdapt(iter=5)` 的迭代数，每次迭代 `batch_size=50`，即适配阶段实际消耗 **5 × 50 = 250 个采样步**（`stats_4`：n_timesteps 250）。把它与 5 次函数评价等同会严重高估样本效率。
2. **源训练轨迹、支持轨迹、正式测试轨迹严格隔离。** 源训练环境是 9 个 GP 任务（3 核 × 3 lengthscale）；适配与测试是黑盒函数（STYBLINSKI_TANG / egg / ackley / DIXON_PRICE / POWELL），互不重叠。
3. **适配后的性能方向不作结论**（本节 3.4）。
4. **口径以 `theta` 为准，不以 `weights` 为准**（本节 3.2）。

## 5 结论

**A2 核心机制验收：通过（5/5）**。

- M1 任务分布与状态/动作构建：通过（与论文近似不等价，已单列）
- M2 RL + 示范先验 + replay 更新路径：通过
- M3 Bayesian MAML 内外层与 SVGD：通过
- M4 官方 metaAdapt 少样本适配：通过
- M5 适配参数进入序贯 BO 决策闭环：通过

据此，`task-6（A3 正式性能对照）` 的阻塞条件解除。

## 附录 A 产物清单

| 文件 | 大小 | 内容 |
|---|---|---|
| `a2_probe.py` | — | M1/M2/M3/M5 探针脚本 |
| `a2_probe.json` | 70 118 B | M1_task_distribution / M1_spaces / M2_fingerprint / M2_inner_grad / M3_svgd_kernel / M3_theta / M3_frozen_after_set_requires_grad_false / M5_closed_loop / M5_verdict / M3_theta_fingerprint_before |
| `a2_adapt_smoke.py` → `a2_adapt_smoke.json` | 2 544 B | 1 轮适配（iter=1）的 theta 位移与 n_optsteps=0 证据 |
| `a2_adapt_chain.py` → `a2_adapt_chain.json` | — | 官方 shot_step=5 的 5 轮适配 + 6 档评测（theta_chain + eval_rows） |
| `a2_adapt_chain_eval.py` | — | 适配链评测段（断点复用已生成的 shot 目录） |
| `a2_theta_ab.py` → `a2_theta_ab.json` | 3 651 B | theta=None / theta_source / theta_adapted 三组因果对照 |
| `shotadapt_a2chain5/` | 22 文件 | weights/theta/stats/params × 5 轮 + overview + log |

## 附录 B 复跑命令

```bash
cd /d/RCAIDE/research/fsaf_reproduction
MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" \
PYTHONIOENCODING=utf-8 ./env2/Scripts/python.exe a2_probe.py
MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" \
PYTHONIOENCODING=utf-8 ./env2/Scripts/python.exe a2_adapt_smoke.py
MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" \
PYTHONIOENCODING=utf-8 ./env2/Scripts/python.exe a2_adapt_chain.py
MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" \
PYTHONIOENCODING=utf-8 ./env2/Scripts/python.exe a2_adapt_chain_eval.py
MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" \
PYTHONIOENCODING=utf-8 ./env2/Scripts/python.exe a2_theta_ab.py
```

（注意：`MPLCONFIGDIR` 必须是 Windows 绝对路径，否则 matplotlib 字体缓存会写入沙箱临时目录并报 `PermissionError: [Errno 13] ... fontlist-v330.json.matplotlib-lock`。）
