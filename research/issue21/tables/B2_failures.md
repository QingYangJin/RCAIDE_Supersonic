# B2 失败与未运行登记

> 生成 2026-12-10 13:53:22；由 b2_failures.py 扫描 out/b2 与四份计划清单自动生成，错误摘要取自 out/_a3logs/<作业名>.log 末条异常。

## 1 计数

| 状态 | 作业数 |
|---|---|
| 计划合计 | 195 |
| 成功 ok=True | 107 |
| 失败 ok=False | 13 |
| 未运行（无结果文件） | 75 |

## 2 失败清单（ok=False）

| 图号 | 模式/臂 | T | 作业名 | 错误摘要 |
|---|---|---|---|---|
| B09 | extended/TAF-ME | 160 | b2x_bb_0_TAF-ME | D:\RCAIDE\research\fsaf_reproduction\env2\Lib\site-packages\gym\logger.py:30: UserWarning:[33mWARN: Box bound precision lowered by casting to float32[0m |
| B10 | extended/TAF-ME | 160 | b2x_bb_1_TAF-ME | D:\RCAIDE\research\fsaf_reproduction\env2\Lib\site-packages\gym\logger.py:30: UserWarning:[33mWARN: Box bound precision lowered by casting to float32[0m |
| B11 | extended/TAF-ME | 160 | b2x_bb_2_TAF-ME | D:\RCAIDE\research\fsaf_reproduction\env2\Lib\site-packages\gym\logger.py:30: UserWarning:[33mWARN: Box bound precision lowered by casting to float32[0m |
| B12 | extended/TAF-ME | 160 | b2x_bb_3_TAF-ME | numpy.core._exceptions._ArrayMemoryError: Unable to allocate 7.63 MiB for an array with shape (100, 10000) and data type float64 |
| B09 | equal_cost/iclr2020_MetaBO | 495 | b2e_bb_0_iclr2020_MetaBO | D:\RCAIDE\research\fsaf_reproduction\env2\Lib\site-packages\gym\logger.py:30: UserWarning:[33mWARN: Box bound precision lowered by casting to float32[0m |
| B09 | equal_cost/MES | 495 | b2e_bb_0_MES | numpy.core._exceptions._ArrayMemoryError: Unable to allocate 34.0 MiB for an array with shape (445, 10000) and data type float64 |
| B09 | equal_cost/TAF-ME | 495 | b2e_bb_0_TAF-ME | TypeError: _ArrayMemoryError.__init__() missing 1 required positional argument: 'dtype' |
| B10 | equal_cost/TAF-ME | 495 | b2e_bb_1_TAF-ME | numpy.core._exceptions._ArrayMemoryError: Unable to allocate 1.53 MiB for an array with shape (100, 2000) and data type float64 |
| B11 | equal_cost/iclr2020_MetaBO | 500 | b2e_bb_2_iclr2020_MetaBO | D:\RCAIDE\research\fsaf_reproduction\env2\Lib\site-packages\gym\logger.py:30: UserWarning:[33mWARN: Box bound precision lowered by casting to float32[0m |
| B11 | equal_cost/MES | 500 | b2e_bb_2_MES | D:\RCAIDE\research\fsaf_reproduction\env2\Lib\site-packages\gym\logger.py:30: UserWarning:[33mWARN: Box bound precision lowered by casting to float32[0m |
| B12 | equal_cost/iclr2020_MetaBO | 500 | b2e_bb_3_iclr2020_MetaBO | D:\RCAIDE\research\fsaf_reproduction\env2\Lib\site-packages\gym\logger.py:30: UserWarning:[33mWARN: Box bound precision lowered by casting to float32[0m |
| B12 | equal_cost/MES | 500 | b2e_bb_3_MES | numpy.core._exceptions._ArrayMemoryError: Unable to allocate 16.4 MiB for an array with shape (215, 10000) and data type float64 |
| B13 | equal_cost/iclr2020_MetaBO | 490 | b2e_bb_4_iclr2020_MetaBO | D:\RCAIDE\research\fsaf_reproduction\env2\Lib\site-packages\gym\logger.py:30: UserWarning:[33mWARN: Box bound precision lowered by casting to float32[0m |

## 3 未运行清单（无结果文件）

| 模式 | 未运行作业数 |
|---|---|
| equal_cost | 69 |
| extended | 6 |

逐项：B01 equal_cost/EI、B01 equal_cost/GP-UCB、B01 equal_cost/MES、B01 equal_cost/PI、B01 equal_cost/TAF-ME、B01 equal_cost/iclr2020_MetaBO、B02 equal_cost/EI、B02 equal_cost/GP-UCB、B02 equal_cost/MES、B02 equal_cost/PI、B02 equal_cost/TAF-ME、B02 equal_cost/iclr2020_MetaBO、B03 equal_cost/EI、B03 equal_cost/GP-UCB、B03 equal_cost/MES、B03 equal_cost/PI、B03 equal_cost/TAF-ME、B03 equal_cost/iclr2020_MetaBO、B04 equal_cost/EI、B04 equal_cost/GP-UCB、B04 equal_cost/MES、B04 equal_cost/PI、B04 equal_cost/TAF-ME、B04 equal_cost/iclr2020_MetaBO、B04 extended/TAF-ME、B05 equal_cost/EI、B05 equal_cost/GP-UCB、B05 equal_cost/MES、B05 equal_cost/PI、B05 equal_cost/TAF-ME、B05 equal_cost/iclr2020_MetaBO、B05 extended/TAF-ME、B06 equal_cost/EI、B06 equal_cost/GP-UCB、B06 equal_cost/MES、B06 equal_cost/PI、B06 equal_cost/TAF-ME、B06 equal_cost/iclr2020_MetaBO、B06 extended/TAF-ME、B07 equal_cost/EI、B07 equal_cost/GP-UCB、B07 equal_cost/MES、B07 equal_cost/PI、B07 equal_cost/TAF-ME、B07 equal_cost/iclr2020_MetaBO、B07 extended/TAF-ME、B08 equal_cost/EI、B08 equal_cost/GP-UCB、B08 equal_cost/MES、B08 equal_cost/PI、B08 equal_cost/TAF-ME、B08 equal_cost/iclr2020_MetaBO、B08 extended/TAF-ME、B09 equal_cost/EI、B09 equal_cost/GP-UCB、B09 equal_cost/PI、B10 equal_cost/EI、B10 equal_cost/GP-UCB、B10 equal_cost/MES、B10 equal_cost/PI、B10 equal_cost/iclr2020_MetaBO、B11 equal_cost/EI、B11 equal_cost/GP-UCB、B11 equal_cost/PI、B11 equal_cost/TAF-ME、B12 equal_cost/EI、B12 equal_cost/GP-UCB、B12 equal_cost/PI、B12 equal_cost/TAF-ME、B13 equal_cost/EI、B13 equal_cost/GP-UCB、B13 equal_cost/MES、B13 equal_cost/PI、B13 equal_cost/TAF-ME、B13 extended/TAF-ME

## 4 失败原因归类

- 内存不足（numpy/GPy 分配失败）：5 项，均为 b2e_bb_0_MES、b2e_bb_0_TAF-ME、b2e_bb_1_TAF-ME、b2e_bb_3_MES、b2x_bb_3_TAF-ME
- 其它：8 项

内存不足类已由 `b2_tafme_rescue.py` 守候补跑（等待 avail>=7GB 时以 concurrency=1 串行重跑），不改变协议参数。
