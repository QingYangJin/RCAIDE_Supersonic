# B2 启动前预检（horizon 与等成本配置实测）

生成时间：2026-12-08 01:57:46

## 1 horizon 冒烟（新 env 配置是否可跑）

| 配置 | 命令要点 | 结果 | wall |
|---|---|---|---|
| GP T=200 | gp idx0 EI, eps=4, nw=4 | ok=True | 64.9 s |
| GP T=490 | gp idx0 EI, eps=2, nw=2 | ok=True | 202.9 s |
| GP T=200 FSAF adapt | gp idx0 FSAF li=5 adapt=1, eps=2, nw=2 | ok=True | 65.3 s |
| BB T=160 | bb idx0 EI, eps=2, nw=2 | ok=True | 19.3 s |

结论：`function_gym` 只在 kwargs 里无 `T` 时才读 `T_min`/`T_max`（`function_gym.py:53-60`）；本项目 env_spec 只传 `T`，故 T=200/240/490/160 均为合法新配置，`assert self.T_min <= self.T_max` 与 `assert n_init_samples <= self.T_max` 都满足。三个 horizon 均实测可跑。

## 2 等成本预算核对（B=500 真实目标函数调用）

逐作业总调用 = n_init + 适配成本(仅 FSAF 250) + T，实测清单核对结果：**195/195 个作业总调用恰为 500**。

| 清单 | 作业数 | n_workers | n_episodes | T 取值 | 总调用 |
|---|---|---|---|---|---|
| _b2r_e_gp.json | 56 | 100 | 100 | 240(FSAF)/490(其余) | 10+250+240=500 / 10+0+490=500 |
| _b2r_e_bb.json | 35 | 200 | 200 | 240–250(FSAF)/490–500(其余) | 逐格 n_init 后仍=500 |

注：黑盒五函数的 n_init 分别为 5/5/0/0/10（`a3_eval_all.py` 的 BB n_inits），故 T 逐格不同（245/245/250/250/240 for FSAF），脚本 `_chk_eqbb.py` 已逐项验算。

## 3 扩展 horizon 清单核对

| 清单 | 作业数 | T | n_workers | n_episodes |
|---|---|---|---|---|
| _b2r_x_gp.json | 64 | 200 | 100 | 100 |
| _b2r_x_bb.json | 40 | 160 | 200 | 200 |

配对种子沿用 B1：`env_seeds = [100+i for i in range(n_workers)]`（`a3_eval_all.py:254-263`）⇒ GP 100 个独立 seed（100–199）、黑盒 200 个（100–299），与 B1 完全一致。

## 4 出图层已加的三类统计（Issue #21 B2 硬性要求）

`b2_plot.py` 本轮新增（预注册第 6 节全部 6 项）：①分位数轨迹 p25/p50/p75 逐 step；②指定节点分位数（extended: 3D 25/50/100/160、5D 50/100/160/200；equal_cost: 50/100/350/500，注意 3D extended 的 200 节点对 3D 无定义故用 160）；③配对差（Wilcoxon）；④不确定性（IQR 带）；⑤**达标率 raw_sr1/raw_sr10（simple_regret ≤ 1e-2 / 1e-1 的实例占比）+ n_hit_sr1 + steps_to_sr1_med/steps_to_sr10_med（达标所需评价次数中位数，未达标记 −1）**；⑥Spearman ρ 与夺冠计数见 B1 报告。

另加 **bootstrap 中位数 95% CI**（`raw_p50_lo/raw_p50_hi`，2000 次重采样、固定 RandomState(12345) 保证可复现），满足「配对置信区间/分位数」要求。

## 5 执行顺序与并发

`b2_pipeline2.py` 守 `out/.b1_all_done`（B1 13 格全部出图并推送完成后才启动），顺序：xgp(64) → figs(extended) → xbb(40) → figs → egp(56) → figs(equal_cost) → ebb(35) → figs，最后写 `.b2_all_done` + `.b2v2_done`。冻结并发：GP 6 / 黑盒 5（B0 预算矩阵 §7）。
