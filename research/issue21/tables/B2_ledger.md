# B2 逐作业台账（账面步 vs 真实调用 / 耗时 / 失败重试 / 缓存）

全部数字由 `b2_ledger.py` 从 `out/b2/*.json` 与调度器日志自动汇总，不手工抄录。

## 1 计费口径定义

| 量 | 定义 | 说明 |
|---|---|---|
| 账面优化步 | `T`（该臂实际执行的 BO 迭代数） | 协议量，**不等于**真实函数调用数 |
| 账面采样步 | `n_episodes × T` | 并行 episode 数 × horizon，用于核对计算规模 |
| 真实目标函数调用 / 任务 | `n_init + adapt_cost + T` | `adapt_cost(FSAF)=5×50=250`，其余臂 0；`n_init` GP=10、黑盒 5/5/0/0/10 |
| 真实目标函数调用 / 作业 | `n_episodes × (n_init + adapt_cost + T)` | 每个独立配对实例各记账一次 |
| 适配成本摊销 | 适配按**任务类型（格）**预注册共享，不按 episode 重复 | 每格一个 `shota3_*` 目录；成本 250 次调用按每实例摊销计入 |

## 2 汇总

| 项 | 值 |
|---|---|
| 结果文件数（不含 paired） | 140 |
| 成功 / 失败 | 127 / 13 |
| 调度器重试次数（全部 `_b2r_*.log`，共 24 个日志） | 7 |
| 结果缓存 | 无（每个 job 独立重算；断点续跑以 `ok=True` 的结果文件为判据） |
| 适配权重缓存 | 有：26 个 `shota3_*` 目录（13 格 × 2 训练档），跨 episode 复用 |

## 3 逐作业台账（140 项）

| 文件 | 图号 | 模式 | 臂 | T | n_ep | 账面采样步 | 真实调用/任务 | 真实调用/作业 | wall (s) | ok |
|---|---|---|---|---|---|---|---|---|---|---|
| b2e_bb_0_FSAF.json | B09 | equal_cost | FSAF | 245 | 200 | 49000 | 500 | 100000 | 8207.1 | Y |
| b2e_bb_0_iclr2020_MetaBO.json | B09 | equal_cost | iclr2020_MetaBO | 0 | 0 | 0 | 5 | 0 | 0.0 | N |
| b2e_bb_0_MES.json | B09 | equal_cost | MES | 0 | 0 | 0 | 5 | 0 | 0.0 | N |
| b2e_bb_0_TAF-ME.json | B09 | equal_cost | TAF-ME | 0 | 0 | 0 | 5 | 0 | 0.0 | N |
| b2e_bb_1_FSAF.json | B10 | equal_cost | FSAF | 245 | 200 | 49000 | 500 | 100000 | 8158.0 | Y |
| b2e_bb_1_TAF-ME.json | B10 | equal_cost | TAF-ME | 0 | 0 | 0 | 5 | 0 | 0.0 | N |
| b2e_bb_2_FSAF.json | B11 | equal_cost | FSAF | 250 | 200 | 50000 | 500 | 100000 | 8318.8 | Y |
| b2e_bb_2_iclr2020_MetaBO.json | B11 | equal_cost | iclr2020_MetaBO | 0 | 0 | 0 | 0 | 0 | 0.0 | N |
| b2e_bb_2_MES.json | B11 | equal_cost | MES | 0 | 0 | 0 | 0 | 0 | 0.0 | N |
| b2e_bb_3_FSAF.json | B12 | equal_cost | FSAF | 250 | 200 | 50000 | 500 | 100000 | 7595.7 | Y |
| b2e_bb_3_iclr2020_MetaBO.json | B12 | equal_cost | iclr2020_MetaBO | 0 | 0 | 0 | 0 | 0 | 0.0 | N |
| b2e_bb_3_MES.json | B12 | equal_cost | MES | 0 | 0 | 0 | 0 | 0 | 0.0 | N |
| b2e_bb_4_FSAF.json | B13 | equal_cost | FSAF | 240 | 200 | 48000 | 500 | 100000 | 7826.3 | Y |
| b2e_bb_4_iclr2020_MetaBO.json | B13 | equal_cost | iclr2020_MetaBO | 0 | 0 | 0 | 10 | 0 | 0.0 | N |
| b2e_gp_0_FSAF.json | B01 | equal_cost | FSAF | 240 | 100 | 24000 | 500 | 50000 | 5569.6 | Y |
| b2e_gp_0_iclr2020_MetaBO.json | B01 | equal_cost | iclr2020_MetaBO | 490 | 100 | 49000 | 500 | 50000 | 15119.2 | Y |
| b2e_gp_0_EI.json | B01 | equal_cost | EI | 490 | 100 | 49000 | 500 | 50000 | 12899.3 | Y |
| b2e_gp_0_PI.json | B01 | equal_cost | PI | 490 | 100 | 49000 | 500 | 50000 | 12812.1 | Y |
| b2e_gp_0_GP-UCB.json | B01 | equal_cost | GP-UCB | 490 | 100 | 49000 | 500 | 50000 | 12766.6 | Y |
| b2e_gp_0_MES.json | B01 | equal_cost | MES | 490 | 100 | 49000 | 500 | 50000 | 8826.7 | Y |
| b2e_gp_1_FSAF.json | B02 | equal_cost | FSAF | 240 | 100 | 24000 | 500 | 50000 | 5690.7 | Y |
| b2e_gp_1_iclr2020_MetaBO.json | B02 | equal_cost | iclr2020_MetaBO | 490 | 100 | 49000 | 500 | 50000 | 12957.9 | Y |
| b2e_gp_1_EI.json | B02 | equal_cost | EI | 490 | 100 | 49000 | 500 | 50000 | 7870.4 | Y |
| b2e_gp_1_PI.json | B02 | equal_cost | PI | 490 | 100 | 49000 | 500 | 50000 | 7853.4 | Y |
| b2e_gp_1_GP-UCB.json | B02 | equal_cost | GP-UCB | 490 | 100 | 49000 | 500 | 50000 | 7860.9 | Y |
| b2e_gp_1_MES.json | B02 | equal_cost | MES | 490 | 100 | 49000 | 500 | 50000 | 9139.5 | Y |
| b2e_gp_1_TAF-ME.json | B02 | equal_cost | TAF-ME | 490 | 100 | 49000 | 500 | 50000 | 23024.4 | Y |
| b2e_gp_2_FSAF.json | B03 | equal_cost | FSAF | 240 | 100 | 24000 | 500 | 50000 | 5181.8 | Y |
| b2e_gp_2_iclr2020_MetaBO.json | B03 | equal_cost | iclr2020_MetaBO | 490 | 100 | 49000 | 500 | 50000 | 9338.2 | Y |
| b2e_gp_2_EI.json | B03 | equal_cost | EI | 490 | 100 | 49000 | 500 | 50000 | 6819.5 | Y |
| b2e_gp_2_PI.json | B03 | equal_cost | PI | 490 | 100 | 49000 | 500 | 50000 | 6515.4 | Y |
| b2e_gp_2_GP-UCB.json | B03 | equal_cost | GP-UCB | 490 | 100 | 49000 | 500 | 50000 | 6439.7 | Y |
| b2e_gp_3_FSAF.json | B04 | equal_cost | FSAF | 240 | 100 | 24000 | 500 | 50000 | 5225.0 | Y |
| b2e_gp_4_FSAF.json | B05 | equal_cost | FSAF | 240 | 100 | 24000 | 500 | 50000 | 5168.3 | Y |
| b2e_gp_5_FSAF.json | B06 | equal_cost | FSAF | 240 | 100 | 24000 | 500 | 50000 | 4355.6 | Y |
| b2e_gp_6_FSAF.json | B07 | equal_cost | FSAF | 240 | 100 | 24000 | 500 | 50000 | 3979.4 | Y |
| b2e_gp_7_FSAF.json | B08 | equal_cost | FSAF | 240 | 100 | 24000 | 500 | 50000 | 4015.3 | Y |
| b2x_bb_0_FSAF.json | B09 | extended | FSAF | 160 | 200 | 32000 | 415 | 83000 | 7002.1 | Y |
| b2x_bb_0_iclr2020_MetaBO.json | B09 | extended | iclr2020_MetaBO | 160 | 200 | 32000 | 165 | 33000 | 5004.8 | Y |
| b2x_bb_0_MetaBO-T.json | B09 | extended | MetaBO-T | 160 | 200 | 32000 | 165 | 33000 | 3762.4 | Y |
| b2x_bb_0_EI.json | B09 | extended | EI | 160 | 200 | 32000 | 165 | 33000 | 2190.1 | Y |
| b2x_bb_0_PI.json | B09 | extended | PI | 160 | 200 | 32000 | 165 | 33000 | 2882.5 | Y |
| b2x_bb_0_GP-UCB.json | B09 | extended | GP-UCB | 160 | 200 | 32000 | 165 | 33000 | 3355.7 | Y |
| b2x_bb_0_MES.json | B09 | extended | MES | 160 | 200 | 32000 | 165 | 33000 | 2690.4 | Y |
| b2x_bb_0_TAF-ME.json | B09 | extended | TAF-ME | 0 | 0 | 0 | 5 | 0 | 0.0 | N |
| b2x_bb_1_FSAF.json | B10 | extended | FSAF | 160 | 200 | 32000 | 415 | 83000 | 7042.9 | Y |
| b2x_bb_1_iclr2020_MetaBO.json | B10 | extended | iclr2020_MetaBO | 160 | 200 | 32000 | 165 | 33000 | 3768.2 | Y |
| b2x_bb_1_MetaBO-T.json | B10 | extended | MetaBO-T | 160 | 200 | 32000 | 165 | 33000 | 3748.7 | Y |
| b2x_bb_1_EI.json | B10 | extended | EI | 160 | 200 | 32000 | 165 | 33000 | 2212.1 | Y |
| b2x_bb_1_PI.json | B10 | extended | PI | 160 | 200 | 32000 | 165 | 33000 | 2887.8 | Y |
| b2x_bb_1_GP-UCB.json | B10 | extended | GP-UCB | 160 | 200 | 32000 | 165 | 33000 | 2852.6 | Y |
| b2x_bb_1_MES.json | B10 | extended | MES | 160 | 200 | 32000 | 165 | 33000 | 3307.8 | Y |
| b2x_bb_1_TAF-ME.json | B10 | extended | TAF-ME | 0 | 0 | 0 | 5 | 0 | 0.0 | N |
| b2x_bb_2_FSAF.json | B11 | extended | FSAF | 160 | 200 | 32000 | 410 | 82000 | 6040.5 | Y |
| b2x_bb_2_iclr2020_MetaBO.json | B11 | extended | iclr2020_MetaBO | 160 | 200 | 32000 | 160 | 32000 | 6233.8 | Y |
| b2x_bb_2_MetaBO-T.json | B11 | extended | MetaBO-T | 160 | 200 | 32000 | 160 | 32000 | 6699.5 | Y |
| b2x_bb_2_EI.json | B11 | extended | EI | 160 | 200 | 32000 | 160 | 32000 | 4764.6 | Y |
| b2x_bb_2_PI.json | B11 | extended | PI | 160 | 200 | 32000 | 160 | 32000 | 4701.6 | Y |
| b2x_bb_2_GP-UCB.json | B11 | extended | GP-UCB | 160 | 200 | 32000 | 160 | 32000 | 2845.4 | Y |
| b2x_bb_2_MES.json | B11 | extended | MES | 160 | 200 | 32000 | 160 | 32000 | 5901.5 | Y |
| b2x_bb_2_TAF-ME.json | B11 | extended | TAF-ME | 0 | 0 | 0 | 0 | 0 | 0.0 | N |
| b2x_bb_3_FSAF.json | B12 | extended | FSAF | 160 | 200 | 32000 | 410 | 82000 | 5808.2 | Y |
| b2x_bb_3_iclr2020_MetaBO.json | B12 | extended | iclr2020_MetaBO | 160 | 200 | 32000 | 160 | 32000 | 9213.4 | Y |
| b2x_bb_3_MetaBO-T.json | B12 | extended | MetaBO-T | 160 | 200 | 32000 | 160 | 32000 | 8834.3 | Y |
| b2x_bb_3_EI.json | B12 | extended | EI | 160 | 200 | 32000 | 160 | 32000 | 5507.7 | Y |
| b2x_bb_3_PI.json | B12 | extended | PI | 160 | 200 | 32000 | 160 | 32000 | 5535.7 | Y |
| b2x_bb_3_GP-UCB.json | B12 | extended | GP-UCB | 160 | 200 | 32000 | 160 | 32000 | 2838.2 | Y |
| b2x_bb_3_MES.json | B12 | extended | MES | 160 | 200 | 32000 | 160 | 32000 | 7142.0 | Y |
| b2x_bb_3_TAF-ME.json | B12 | extended | TAF-ME | 0 | 0 | 0 | 0 | 0 | 0.0 | N |
| b2x_bb_4_FSAF.json | B13 | extended | FSAF | 160 | 200 | 32000 | 420 | 84000 | 10187.8 | Y |
| b2x_bb_4_iclr2020_MetaBO.json | B13 | extended | iclr2020_MetaBO | 160 | 200 | 32000 | 170 | 34000 | 6955.8 | Y |
| b2x_bb_4_MetaBO-T.json | B13 | extended | MetaBO-T | 160 | 200 | 32000 | 170 | 34000 | 6581.4 | Y |
| b2x_bb_4_EI.json | B13 | extended | EI | 160 | 200 | 32000 | 170 | 34000 | 4566.4 | Y |
| b2x_bb_4_PI.json | B13 | extended | PI | 160 | 200 | 32000 | 170 | 34000 | 3684.4 | Y |
| b2x_bb_4_GP-UCB.json | B13 | extended | GP-UCB | 160 | 200 | 32000 | 170 | 34000 | 3586.2 | Y |
| b2x_bb_4_MES.json | B13 | extended | MES | 160 | 200 | 32000 | 170 | 34000 | 4757.1 | Y |
| b2x_gp_0_FSAF.json | B01 | extended | FSAF | 200 | 100 | 20000 | 460 | 46000 | 3303.3 | Y |
| b2x_gp_0_iclr2020_MetaBO.json | B01 | extended | iclr2020_MetaBO | 200 | 100 | 20000 | 210 | 21000 | 2930.5 | Y |
| b2x_gp_0_MetaBO-T.json | B01 | extended | MetaBO-T | 200 | 100 | 20000 | 210 | 21000 | 2945.5 | Y |
| b2x_gp_0_EI.json | B01 | extended | EI | 200 | 100 | 20000 | 210 | 21000 | 1951.4 | Y |
| b2x_gp_0_PI.json | B01 | extended | PI | 200 | 100 | 20000 | 210 | 21000 | 1925.7 | Y |
| b2x_gp_0_GP-UCB.json | B01 | extended | GP-UCB | 200 | 100 | 20000 | 210 | 21000 | 1916.6 | Y |
| b2x_gp_0_MES.json | B01 | extended | MES | 200 | 100 | 20000 | 210 | 21000 | 2254.3 | Y |
| b2x_gp_0_TAF-ME.json | B01 | extended | TAF-ME | 200 | 100 | 20000 | 210 | 21000 | 31496.3 | Y |
| b2x_gp_1_FSAF.json | B02 | extended | FSAF | 200 | 100 | 20000 | 460 | 46000 | 3264.0 | Y |
| b2x_gp_1_iclr2020_MetaBO.json | B02 | extended | iclr2020_MetaBO | 200 | 100 | 20000 | 210 | 21000 | 3080.8 | Y |
| b2x_gp_1_MetaBO-T.json | B02 | extended | MetaBO-T | 200 | 100 | 20000 | 210 | 21000 | 3059.6 | Y |
| b2x_gp_1_EI.json | B02 | extended | EI | 200 | 100 | 20000 | 210 | 21000 | 1831.2 | Y |
| b2x_gp_1_PI.json | B02 | extended | PI | 200 | 100 | 20000 | 210 | 21000 | 1769.8 | Y |
| b2x_gp_1_GP-UCB.json | B02 | extended | GP-UCB | 200 | 100 | 20000 | 210 | 21000 | 1746.2 | Y |
| b2x_gp_1_MES.json | B02 | extended | MES | 200 | 100 | 20000 | 210 | 21000 | 3507.8 | Y |
| b2x_gp_1_TAF-ME.json | B02 | extended | TAF-ME | 200 | 100 | 20000 | 210 | 21000 | 11430.6 | Y |
| b2x_gp_2_FSAF.json | B03 | extended | FSAF | 200 | 100 | 20000 | 460 | 46000 | 4004.4 | Y |
| b2x_gp_2_iclr2020_MetaBO.json | B03 | extended | iclr2020_MetaBO | 200 | 100 | 20000 | 210 | 21000 | 3599.8 | Y |
| b2x_gp_2_MetaBO-T.json | B03 | extended | MetaBO-T | 200 | 100 | 20000 | 210 | 21000 | 3553.2 | Y |
| b2x_gp_2_EI.json | B03 | extended | EI | 200 | 100 | 20000 | 210 | 21000 | 2313.2 | Y |
| b2x_gp_2_PI.json | B03 | extended | PI | 200 | 100 | 20000 | 210 | 21000 | 2395.5 | Y |
| b2x_gp_2_GP-UCB.json | B03 | extended | GP-UCB | 200 | 100 | 20000 | 210 | 21000 | 2392.8 | Y |
| b2x_gp_2_MES.json | B03 | extended | MES | 200 | 100 | 20000 | 210 | 21000 | 2738.1 | Y |
| b2x_gp_2_TAF-ME.json | B03 | extended | TAF-ME | 200 | 100 | 20000 | 210 | 21000 | 14724.2 | Y |
| b2x_gp_3_FSAF.json | B04 | extended | FSAF | 200 | 100 | 20000 | 460 | 46000 | 4057.8 | Y |
| b2x_gp_3_iclr2020_MetaBO.json | B04 | extended | iclr2020_MetaBO | 200 | 100 | 20000 | 210 | 21000 | 3825.9 | Y |
| b2x_gp_3_MetaBO-T.json | B04 | extended | MetaBO-T | 200 | 100 | 20000 | 210 | 21000 | 3756.3 | Y |
| b2x_gp_3_EI.json | B04 | extended | EI | 200 | 100 | 20000 | 210 | 21000 | 2353.9 | Y |
| b2x_gp_3_PI.json | B04 | extended | PI | 200 | 100 | 20000 | 210 | 21000 | 2374.0 | Y |
| b2x_gp_3_GP-UCB.json | B04 | extended | GP-UCB | 200 | 100 | 20000 | 210 | 21000 | 2434.5 | Y |
| b2x_gp_3_MES.json | B04 | extended | MES | 200 | 100 | 20000 | 210 | 21000 | 2959.4 | Y |
| b2x_gp_3_TAF-ME.json | B04 | extended | TAF-ME | 200 | 100 | 20000 | 210 | 21000 | 10340.6 | Y |
| b2x_gp_4_FSAF.json | B05 | extended | FSAF | 200 | 100 | 20000 | 460 | 46000 | 3989.4 | Y |
| b2x_gp_4_iclr2020_MetaBO.json | B05 | extended | iclr2020_MetaBO | 200 | 100 | 20000 | 210 | 21000 | 3480.9 | Y |
| b2x_gp_4_MetaBO-T.json | B05 | extended | MetaBO-T | 200 | 100 | 20000 | 210 | 21000 | 3443.0 | Y |
| b2x_gp_4_EI.json | B05 | extended | EI | 200 | 100 | 20000 | 210 | 21000 | 2211.0 | Y |
| b2x_gp_4_PI.json | B05 | extended | PI | 200 | 100 | 20000 | 210 | 21000 | 2297.0 | Y |
| b2x_gp_4_GP-UCB.json | B05 | extended | GP-UCB | 200 | 100 | 20000 | 210 | 21000 | 2392.0 | Y |
| b2x_gp_4_MES.json | B05 | extended | MES | 200 | 100 | 20000 | 210 | 21000 | 2811.8 | Y |
| b2x_gp_4_TAF-ME.json | B05 | extended | TAF-ME | 200 | 100 | 20000 | 210 | 21000 | 10170.3 | Y |
| b2x_gp_5_FSAF.json | B06 | extended | FSAF | 200 | 100 | 20000 | 460 | 46000 | 4136.3 | Y |
| b2x_gp_5_iclr2020_MetaBO.json | B06 | extended | iclr2020_MetaBO | 200 | 100 | 20000 | 210 | 21000 | 3710.7 | Y |
| b2x_gp_5_MetaBO-T.json | B06 | extended | MetaBO-T | 200 | 100 | 20000 | 210 | 21000 | 3923.2 | Y |
| b2x_gp_5_EI.json | B06 | extended | EI | 200 | 100 | 20000 | 210 | 21000 | 2258.8 | Y |
| b2x_gp_5_PI.json | B06 | extended | PI | 200 | 100 | 20000 | 210 | 21000 | 2372.2 | Y |
| b2x_gp_5_GP-UCB.json | B06 | extended | GP-UCB | 200 | 100 | 20000 | 210 | 21000 | 2434.0 | Y |
| b2x_gp_5_MES.json | B06 | extended | MES | 200 | 100 | 20000 | 210 | 21000 | 2964.7 | Y |
| b2x_gp_5_TAF-ME.json | B06 | extended | TAF-ME | 200 | 100 | 20000 | 210 | 21000 | 10471.5 | Y |
| b2x_gp_6_FSAF.json | B07 | extended | FSAF | 200 | 100 | 20000 | 460 | 46000 | 4741.6 | Y |
| b2x_gp_6_iclr2020_MetaBO.json | B07 | extended | iclr2020_MetaBO | 200 | 100 | 20000 | 210 | 21000 | 3567.8 | Y |
| b2x_gp_6_MetaBO-T.json | B07 | extended | MetaBO-T | 200 | 100 | 20000 | 210 | 21000 | 3573.3 | Y |
| b2x_gp_6_EI.json | B07 | extended | EI | 200 | 100 | 20000 | 210 | 21000 | 2188.2 | Y |
| b2x_gp_6_PI.json | B07 | extended | PI | 200 | 100 | 20000 | 210 | 21000 | 2319.3 | Y |
| b2x_gp_6_GP-UCB.json | B07 | extended | GP-UCB | 200 | 100 | 20000 | 210 | 21000 | 2386.5 | Y |
| b2x_gp_6_MES.json | B07 | extended | MES | 200 | 100 | 20000 | 210 | 21000 | 2818.7 | Y |
| b2x_gp_6_TAF-ME.json | B07 | extended | TAF-ME | 200 | 100 | 20000 | 210 | 21000 | 10470.1 | Y |
| b2x_gp_7_FSAF.json | B08 | extended | FSAF | 200 | 100 | 20000 | 460 | 46000 | 4817.8 | Y |
| b2x_gp_7_iclr2020_MetaBO.json | B08 | extended | iclr2020_MetaBO | 200 | 100 | 20000 | 210 | 21000 | 3909.0 | Y |
| b2x_gp_7_MetaBO-T.json | B08 | extended | MetaBO-T | 200 | 100 | 20000 | 210 | 21000 | 3889.5 | Y |
| b2x_gp_7_EI.json | B08 | extended | EI | 200 | 100 | 20000 | 210 | 21000 | 2269.7 | Y |
| b2x_gp_7_PI.json | B08 | extended | PI | 200 | 100 | 20000 | 210 | 21000 | 2369.9 | Y |
| b2x_gp_7_GP-UCB.json | B08 | extended | GP-UCB | 200 | 100 | 20000 | 210 | 21000 | 2442.4 | Y |
| b2x_gp_7_MES.json | B08 | extended | MES | 200 | 100 | 20000 | 210 | 21000 | 3057.6 | Y |
| b2x_gp_7_TAF-ME.json | B08 | extended | TAF-ME | 200 | 100 | 20000 | 210 | 21000 | 10347.8 | Y |

**合计**：账面采样步 3573000；真实目标函数调用 4592000；成功作业 wall 合计 191.42 h。

注：真实调用 4592000 / 账面采样步 3573000 = **1.285**。差异来自初始点（每实例 n_init 次）与 FSAF 适配成本（250 次/实例，仅 FSAF 臂）；两者都不能用账面步数代替。

## 4 覆盖边界

1. 本表只登记**已完成（ok=True）**的作业；未运行项见 `B_runstats.md` 的「B2 未运行数」表。
2. `wall` 为并发争抢下的实测墙钟，**不是**串行工时的可加量；串行等效工时见 `B2_budget_matrix.md`。
3. 离线元训练成本（MetaBO 的 1200 轮 PPO、FSAF 的 1000 轮 36,322 s）不计入任何单作业台账，单独登记于 `B2_facts.md`。