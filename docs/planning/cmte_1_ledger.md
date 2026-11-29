# CMTE1 全局账本（`results/cmte1/ledger/`）

## 为什么仓库里没有 `ledger.jsonl`

原始哈希链账本是 194,560 行 / 196 MB，超出仓库该携带的量级。仓库里带的是**可完整复算的交付形式**：

| 文件 | 内容 |
| --- | --- |
| `results/cmte1/ledger/ledger_summary.json` | 行数、链头 SHA-256、逐阶段 charged、逐阶段行数、计数器、gzip 的 sha256 与字节数、389 个 sealed shard 锚点 |
| `results/cmte1/ledger/ledger_tail.jsonl.gz` | 完整哈希链的 gzip（字节级可复现），gunzip 后即为原始 `ledger.jsonl` |
| `results/cmte1/ledger/shards/*.json` | 每 500 行封一个不可变分片锚点（index / rows / bytes / sha256 / sealed_at） |

`.gitignore` 只忽略 `results/cmte1/ledger/ledger.jsonl`（原始未压缩文件），不忽略上面三个。

## 如何复算

```bash
cd results/cmte1/ledger
gunzip -c ledger_tail.jsonl.gz > ledger.jsonl      # 重建原始链
python research/concorde_metaopt/cmte1/scripts/export_ledger.py   # 重算 summary 并核对
```

`export_ledger.py` 逐行读回、累加 `_kind == "reserve"` 的 `n` 得到逐阶段 charged，
重新计算 gzip 的 sha256 与链头；与仓库中的 `ledger_summary.json` 应当逐字段相同。
若只想做完整性校验而不展开：`cmte1/scripts/run_review.py` 的 LEDGER 检查会重走整条 `_hash` 链
（`_hash` = 除自身外整行 JSON 的 sha256），本次实跑 `n_problems = 0`。

## 本次战役的最终读数

| 项 | 值 |
| --- | ---: |
| 行数 | 194,560 |
| 链头 SHA-256 | `b6434523d6eaf334081116659c97cba20e1a8bc9f85a8ae4669b93ab8133366a` |
| 已计费 | 97,280 / 100,000 |
| 逐阶段 | P0 32 / P1 10,240 / P2 3,072 / P3 3,584 / P4 53,760 / P5 9,216 / P6 13,824 / P7 1,536 / R 2,016 |
| 未使用余额 | 2,720（P0 992 + R 1,728） |
| 分片数 | 389 |
| gzip 大小 | 24.8 MB |

最后一行同时是 `ledger_consistency` 的输入：逐阶段求和 = 97,280 = `charged`，`problems` 为空。