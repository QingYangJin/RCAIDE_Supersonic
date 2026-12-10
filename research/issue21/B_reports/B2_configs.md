# B2 逐格配置（扩展 horizon / 等总预算）

本表由 b2_config_export.py 从结果 JSON 自动生成，登记每格每臂实际生效的 T、初始点、适配计费、总真实调用数、seed 数、checkpoint 与适配档。

等总预算口径：total_calls = n_init + adapt_cost + T = 500（FSAF 的 adapt_cost = 5 x 50 = 250）。

| 格 | 模式 | 已到臂 | 应有臂 |
|---|---|---|---|
| B01 | extended | 7 | 7 |
| B01 | equal_cost | 0 | 7 |
| B02 | extended | 7 | 7 |
| B02 | equal_cost | 0 | 7 |
| B03 | extended | 7 | 7 |
| B03 | equal_cost | 0 | 7 |
| B04 | extended | 7 | 7 |
| B04 | equal_cost | 0 | 7 |
| B05 | extended | 7 | 7 |
| B05 | equal_cost | 0 | 7 |
| B06 | extended | 7 | 7 |
| B06 | equal_cost | 0 | 7 |
| B07 | extended | 7 | 7 |
| B07 | equal_cost | 0 | 7 |
| B08 | extended | 7 | 7 |
| B08 | equal_cost | 0 | 7 |
| B09 | extended | 3 | 8 |
| B09 | equal_cost | 0 | 7 |
| B10 | extended | 3 | 8 |
| B10 | equal_cost | 0 | 7 |
| B11 | extended | 1 | 8 |
| B11 | equal_cost | 0 | 7 |
| B12 | extended | 1 | 8 |
| B12 | equal_cost | 0 | 7 |
| B13 | extended | 0 | 8 |
| B13 | equal_cost | 0 | 7 |

臂齐的格：扩展 horizon 8/13，等总预算 0/13。