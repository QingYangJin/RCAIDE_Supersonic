# A1 多 seed 复验汇总（300 轮/seed）

数据源：a1_seed_sweep_300.json

## 跨 seed 末段一致性（末 10 个 checkpoint 的 avg_ep_reward 均值）

| seed | ckpt 范围 | n | avg_ep_reward(末段 mean±sd) | avg_step_reward | avg_ep_len | t_train(s) |
|---|---|---|---|---|---|---|
| 1 | 0-299 | 31 | 418.81 ± 187.73 | 5.101 | 89.1 | 7931 |
| 2 | 0-299 | 31 | 334.36 ± 208.63 | 4.426 | 81.2 | 7968 |
| 3 | 0-299 | 31 | 431.83 ± 197.37 | 6.102 | 77.5 | 7947 |

跨 seed：mean=395.00  sd=52.92  CV=13.4%  range=[334.36, 431.83]

## 主训练（1000 轮）

目录 2026-12-05-15-09-43，共 101 个 checkpoint（0..999）。
末个 checkpoint：avg_ep_reward=363.71 avg_step_reward=4.169 avg_ep_len=87.2 n_timesteps=128000 t_train=28111 s

> 说明：avg_ep_reward 在训练中存在强震荡（见 a1_train_curve.png 面板 a/d），单点不可作为收敛判据；本表用末 10 个 checkpoint 的均值与标准差刻画该 seed 的近期水平。
