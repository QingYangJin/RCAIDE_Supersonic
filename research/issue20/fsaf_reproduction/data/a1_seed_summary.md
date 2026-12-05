# A1 多 seed 复验汇总（100 轮/seed）

## 跨 seed 末段一致性（末 10 个 checkpoint 的 avg_ep_reward 均值）

| seed | ckpt 范围 | n | avg_ep_reward(末段 mean±sd) | avg_step_reward | avg_ep_len | t_train(s) |
|---|---|---|---|---|---|---|
| 1 | 0-99 | 11 | 277.31 ± 315.10 | 3.576 | 91.1 | 2817 |
| 2 | 0-99 | 11 | 373.97 ± 266.39 | 6.045 | 76.4 | 2958 |
| 3 | 0-99 | 11 | 315.58 ± 243.09 | 3.533 | 103.0 | 2647 |

跨 seed：mean=322.29  sd=48.68  CV=15.1%  range=[277.31, 373.97]

## 主训练（1000 轮）

目录 2026-12-05-15-09-43，共 101 个 checkpoint（0..999）。
末个 checkpoint：avg_ep_reward=363.71 avg_step_reward=4.169 avg_ep_len=87.2 n_timesteps=128000 t_train=28111 s

> 说明：avg_ep_reward 在训练中存在强震荡（见 a1_train_curve.png 面板 a/d），单点不可作为收敛判据；本表用末 10 个 checkpoint 的均值与标准差刻画该 seed 的近期水平。
