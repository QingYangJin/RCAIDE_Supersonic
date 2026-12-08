# B2 运行事实与开销（Issue #21 C 节）

生成 2026-12-08 15:38。

## 1 代码与权重

| 项 | 值 |
|---|---|
| 上游 FSAF | `pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae` |
| 交付分支 head | `(见 _push_issue21.py verify)` |
| weights_710 | sha256 `29559a8077fde8d394cdd7a8cd68abf0a32f36366a8ab37e3ddee3531f81572b`（979623 B）|
| weights_999 | sha256 `4b07c85eb8ff5a6d73fdc1bc981b63a7d7491310608a17ef130c4e6d49bcc50a`（979623 B）|

## 2 成功 / 失败 / 未运行

| 队列 | 条目 | 已 ok | 未运行 |
|---|---|---|---|
| _b2r_x_gp.json | 64 | 57 | 7 |
| _b2r_x_bb.json | 40 | 6 | 34 |
| _b2r_e_gp.json | 56 | 0 | 56 |
| _b2r_e_bb.json | 35 | 0 | 35 |

## 3 图/表完成度

| 模式 | PNG | summary CSV | 目标 |
|---|---|---|---|
| extended | 12 | 12 | 13 |
| equal_cost | 0 | 0 | 13 |

## 4 运行环境

| 项 | 值 |
|---|---|
| python | 3.11.17 |
| torch | 2.8.0+cu128 |
| gpy | 1.13.1 |
| gym | 0.17.1 |
| gpu | RTX 5060 8GB (sm_120) |
| upstream | pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae |
