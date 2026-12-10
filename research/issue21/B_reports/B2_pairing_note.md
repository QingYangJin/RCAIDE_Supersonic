# B1 / B2 配对前提核验

生成 2026-12-08 07:16:02（脚本 `b2_pair_check.py`，数据 `out/b_pair_check.json`）

## 1 为什么不能比对 trajectories，而要比 reference_y_max

B2 扩展档把 horizon 从 T=100 拉到 T=200。T 在本实现里不是纯外生参数：

- `fsaf/environment/function_gym.py:532-537` 的 `timestep_perc` 特征 = `t / self.T`，随 T 变化；
- `function_gym.py:232` 的 early-stop 判定 `self.t >= 30 and np.min(self.y_max-self.Y) < min_regret` 也受 T 影响；
- 因此同一个臂在 T=100 与 T=200 下走出的**轨迹本来就不同**，逐位比对 trajectories 没有意义。

能且必须相同的是**任务侧随机性**：同一 `env_seed` 抽到的任务函数（GP 的 lengthscale/noise/signal/periods 与 SPS 采样种子，黑盒函数的平移/缩放）以及由它算出的参考最优 `y_max`。
`a3_eval_all.py` 把该值逐 episode 记入 `reference_y_max`（`_audit_reference` 另记 `reference_audit_max`），它只依赖任务函数、**不依赖臂的策略**，因此是配对性的直接证据。

## 2 B1 内部：同格各臂是否共享任务序列

| 图号 | kind/idx | 臂数 | n | max abs Δ(reference_y_max) | 不一致元素 | 判定 |
|---|---|---|---|---|---|
| B01 | gp0 | 8 | 100 | 0 | 0 | PASS |
| B02 | gp1 | 8 | 100 | 0 | 0 | PASS |
| B03 | gp2 | 8 | 100 | 0 | 0 | PASS |
| B04 | gp3 | 8 | 100 | 0 | 0 | PASS |
| B05 | gp6 | 8 | 100 | 0 | 0 | PASS |
| B06 | gp7 | 8 | 100 | 0 | 0 | PASS |
| B07 | gp4 | 8 | 100 | 0 | 0 | PASS |
| B08 | gp5 | 8 | 100 | 0 | 0 | PASS |
| B09 | bb0 | 8 | 200 | 0 | 0 | PASS |
| B10 | bb1 | 8 | 200 | 0 | 0 | PASS |
| B11 | bb2 | 8 | 200 | 0 | 0 | PASS |
| B12 | bb3 | 8 | 200 | 0 | 0 | PASS |
| B13 | bb4 | 8 | 200 | 0 | 0 | PASS |

## 3 B1 与 B2 跨批次：同 seed 任务是否一致

| 图号 | 共有臂 | n | max abs Δ | 不一致元素 | 判定 |
|---|---|---|---|---|---|
| B01 | 7 | 100 | 0 | 0 | PASS |
| B02 | 6 | 100 | 0 | 0 | PASS |

## 4 结论与适用范围

- 已核验 15 组，PASS 15 组，FAIL 0 组。
- 本核验是**随 B2 数据增长而增量重跑**的：B2 未跑完的格会显示 skipped，不代表失败。
- 配对成立 ⇒ B2 扩展档与 B1 原协议可以直接做**同 seed 配对检验**（Wilcoxon signed-rank，逐 episode 配对），不需要换独立样本口径。
- 该结论只覆盖任务侧随机性；策略侧随机性由 `deterministic=True`（`a3_eval_all.py` 里 `SerialBR(..., deterministic=...)`）与固定 `env_seeds` 控制。
