# A3 协议冻结声明（预注册）

冻结时间：2026-12-05 18:45（北京时间）。此文件在 A3 全量结果汇总前写定，用于满足 ISSUE20-H2 A3 的「预先冻结」要求。

## 1. 任务与超参（全部取自上游官方入口，未作任何调整）

| 项 | GP（Table 2） | 黑盒（Figure 2） | 来源 |
|---|---|---|---|
| 函数集 | 8 格：Matern32-3D/5D、RBF-3D/5D、SM[0.2,0.4,0.8]-3D/5D、SM[0.3,0.6,0.9]-3D/5D | 5 个：STYBLINSKI_TANG-2D、egg-2D、ackley-2D、DIXON_PRICE-7D、POWELL-10D | evaluate_fsaf_gps.py / evaluate_fsaf_blackbox.py |
| 维度 | [3,5,3,5,3,5,3,5] | [2,2,2,7,10] | 同上 |
| lengthscale | low=0.5 high=0.55 | 五组硬编码 | 同上 |
| n_init_samples | 10 | [5,5,0,0,10] | 同上 |
| 测试长度 T | 100 | 80 | 同上 |
| 独立试验数 | 100 | 200（本轮因算力降为 50，见第 4 节） | 同上 |
| 环境种子 | 100..199（env_seed_offset=100） | 100..149 | evaluate.py:98 |
| AF 最大化 | local_af_opt=True，N_MS=10000 / N_S=2000 / N_LS=1000 / k=10 | 同左 | 同上 |
| reward_transformation（评测） | none | none | 同上 |
| f_opts.min_regret | 0 | 0 | 同上 |

## 2. 适配协议（仅 FSAF/MetaBO 走）

| 项 | 值 | 来源 |
|---|---|---|
| checkpoint | 710（作者评测脚本硬编码 best_iter=710） | evaluate_fsaf_gps.py / _blackbox.py |
| shot_step（适配迭代） | 5 | 同上 |
| shot（支持轨迹数） | 5 | 同上 |
| 适配阶段 T | 50 | 同上 |
| 适配阶段打分 | reward_transformation=neg_log10，min_regret=1e-20，local_af_opt=False，cardinality_domain=2000 | 同上 |
| 适配函数评价总次数 | 5 条轨迹 × 50 步 = 250 次 | metaAdapt.py（batch_size=50，n_workers=shot=5，iter=5） |
| MetaBO | 用作者发布 iclr2020_weight/weights_1200 预训练权重（li=0 档），不做 PPO 迁移 | 见第 4 节偏差 |
| MetaBO-T | 不可得（需 PPO 迁移，ppo_batchrecorder 依赖 mp.Queue，本机沙箱不可用） | 见第 4 节偏差 |

## 3. 指标口径（三口径并存，全部报告）

1. **raw（作者原指标）**：`simple_regret = min_t(y_max − Y_t)`，y_max 取 env 内部离散候选集（local_af_opt 时 xi_init 的 2000 点子集）上的最大值。可为负。
2. **audit（审计指标）**：把参考最优换成「离散候选集 + 三档扰动局部加密」的更大参考集最大值，再算 regret。保证 ≥0，用于回答「负值是否影响结论」。
3. **author（论文口径）**：按作者 plot_results.py:42-87 的 R_best 修正——同一 episode 内取全臂 final_regret 最小值 R_best[i]，若为负则该 episode 全臂轨迹同时加 −R_best[i]。同 episode 全臂共享偏移 ⇒ 不改相对排名，只把负值平移为非负。这一口径是对论文 Table 2 的直接对账口径。

分位数：p25/p50/p75/p90（跨 episode），GP 报 step 25 与 50（3D）/ 50 与 100（5D），黑盒报 step 20/40/60/80。

## 4. 已声明的偏差（事前，不是事后）

- **偏差 1（试验数）**：黑盒 n_episodes 由官方 200 降为 50，GP 经典 AF 保持 100、FSAF 保持 50。原因：本机 32 逻辑核同时承载 6 worker 训练，A3 并发上限 4，官方全量约 35 h 超出预算。降采样只影响分位数精度，不改协议。
- **偏差 2（MetaBO-T）**：不可得。上游 MetaBO_transfer 内部用 ppo_batchrecorder，其 IPC 依赖 mp.JoinableQueue/mp.Queue，本机 workspace-write 沙箱下 multiprocessing Queue/Pipe/Pool 均 PermissionError(13)。**不做替代实现**，报告标为不可得。
- **偏差 3（MetaBO）**：只跑 li=0（预训练 weights_1200），不做 100 轮 PPO 域迁移（同因）。
- **偏差 4（TAF-ME）**：GP 用 eps=20、黑盒 eps=30（单步成本 0.56 s，是 EI 的 18 倍）。
- **偏差 5（FSAF 训练量）**：主结果用 710 轮（作者指定），另报末轮 1000 轮作为训练量敏感性。

## 5. 容差（冻结）

- 与论文 Table 2 对账用**分位数相对差**描述，不做二值「通过/不通过」判定（论文未给标准差）。
- 排名一致性用 Spearman ρ（逐格，按 step2 的 p50 排序）。ρ=1.0 记「完全一致」，ρ≥0.8 记「基本一致」。
- 复现性：同一配置两次独立运行的逐点相对差 ≤1e-9 视为 bit-identical（与 B3 同一容差）。

## 6. 本轮验收判据（冻结）

「原版性能复现」的判定分三档，按以下顺序：
1. **通过**：核心机制验收通过（已达成，A2 5/5）＋ 论文原协议下经典 AF 的分位数与排名可复现（ρ≥0.8 且量级一致）＋ FSAF 臂完成同协议评测。
2. **部分通过**：机制通过且经典 AF 可复现，但 FSAF 臂因训练量/适配数量不足或基线缺项（MetaBO-T）不能与论文数值直接对账。
3. **未通过**：经典 AF 的论文数值无法复现（量级或排名系统性偏离）。

注意：**算法优劣不是本轮判据**。FSAF 未胜过 EI 不构成「未通过」。

## 7. 事后追加：适配层缺口与补救（2026-12-05 19:25 追加，先于 FSAF 臂任何结果）

**缺口**：细则第 2 节虽已写明适配协议，但 `a3_eval_all.py` 最初的 FSAF 分支只做 `load_fsaf_policy` + 读 `theta_<load_iter>`，**没有调用 metaAdapt**。因此 19:00 之前提交的 5 个黑盒 FSAF 作业（a3_bb_0/1/2_FSAF_li0 等）本质是「零适配」跑法，不是论文口径。

**补救**（已完成编码与冒烟，结果尚未产生）：
- 新增 `a3_adapt.py`：逐格复刻 `evaluate_fsaf_gps.py:62-99` / `evaluate_fsaf_blackbox.py:57-90` 的适配 env_spec 与 `metaAdapt(best_iter=710, iter=5, dim, kernel, shot=5)`，随后 copy weights/stats/params/theta_710 到 `shota3_<kind><idx>_<tag>` 目录。
- `a3_eval_all.py` 新增 `--adapt 1` / `--shot-dir`：FSAF 臂在适配目录上评测，li=0 → `weights_710`（未适配基线），li=k → `theta_{k-1}`（第 k 步适配后）。
- 评测清单一律改为适配口径：GP 8 格 × li{0,5}（16 个），黑盒 5 函数 × li{0..5}（30 个），共 46 个；**li=0 与零适配逐位等价**，故不再单列零适配批。
- 冒烟证据：`a3_adapt.py --kind gp --idx 2 --best-iter 370 --shot-step 1` → 15.0 s、产物 10 个文件；`a3_eval_all.py --li 1 --shot-dir shota3_gp2_RBF3_smoke` → ok=True、med_final=−0.066866。

**结论口径**：本节之后产生的 FSAF 数值一律标注「5-shot 适配（论文口径）」；19:00 之前的零适配结果仅作训练量/机制诊断，不进 Table 2 对账。
