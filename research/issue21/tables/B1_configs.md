# B1/B2 逐格运行配置（Issue #21 B3 交付项）

每格的完整配置见 data/b1_config/<Bxx>.json；下表为格内协议摘要（臂数 / T / n_episodes / n_workers / checkpoint / 适配档）。

| 图号 | 函数 | B1 臂数 | B1 T | n_ep/n_workers | B1 FSAF checkpoint+适配 | B2x 臂数 | B2x T | B2e 臂数 | B2e T |
|---|---|---|---|---|---|---|---|---|---|
| B01 | Matern-3/2 3D | 8 | 100 | 100/100 | ck710 / adapt=1 / li=5 | 7 | 200 | 0 | — |
| B02 | Matern-3/2 5D | 8 | 100 | 100/100 | ck710 / adapt=1 / li=5 | 8 | 200 | 0 | — |
| B03 | RBF 3D | 8 | 100 | 100/100 | ck710 / adapt=1 / li=5 | 7 | 200 | 0 | — |
| B04 | RBF 5D | 8 | 100 | 100/100 | ck710 / adapt=1 / li=5 | 7 | 200 | 0 | — |
| B05 | SM[0.2,0.4,0.8] 3D | 8 | 100 | 100/100 | ck710 / adapt=1 / li=5 | 7 | 200 | 0 | — |
| B06 | SM[0.2,0.4,0.8] 5D | 8 | 100 | 100/100 | ck710 / adapt=1 / li=5 | 7 | 200 | 0 | — |
| B07 | SM[0.3,0.6,0.9] 3D | 8 | 100 | 100/100 | ck710 / adapt=1 / li=5 | 7 | 200 | 0 | — |
| B08 | SM[0.3,0.6,0.9] 5D | 8 | 100 | 100/100 | ck710 / adapt=1 / li=5 | 7 | 200 | 0 | — |
| B09 | Styblinski-Tang 2D | 8 | 80 | 200/200 | ck710 / adapt=1 / li=5 | 2 | 160 | 0 | — |
| B10 | Eggholder 2D | 8 | 80 | 200/200 | ck710 / adapt=1 / li=5 | 2 | 160 | 0 | — |
| B11 | Ackley 2D | 8 | 80 | 200/200 | ck710 / adapt=1 / li=5 | 1 | 160 | 0 | — |
| B12 | Dixon-Price 7D | 8 | 80 | 200/200 | ck710 / adapt=1 / li=5 | 1 | 160 | 0 | — |
| B13 | Powell 10D | 8 | 80 | 200/200 | ck710 / adapt=1 / li=5 | 0 | — | 0 | — |

字段含义：`T` = horizon（优化步数）；`n_episodes/n_workers` = 独立配对实例数；`best_iter` = FSAF 训练 checkpoint；
`adapt` = 是否走 5-shot 适配；`li` = 适配迭代档（0 = 未适配权重）；`shot_path` = 适配产物目录名。