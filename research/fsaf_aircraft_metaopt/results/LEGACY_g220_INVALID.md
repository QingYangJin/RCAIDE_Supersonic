# LEGACY: 旧 g2.2.0 评价器结果已作废（2026-12-15）

按 Issue #26 评论 7734846583（用户 2026-12-15 20:18 决定）：
- 旧 g2.2.0 评价器的 T01 B256（1536/1536）与 T05 B256（停机时 509/1536）**全部作废**。
  不得进入最终结论、排名或跨任务对照；原始文件保留作审计。
- 旧结果目录：`results/arms_fsaf_v4/`（T01/T05/D01/D02 等，均为 g2.2.0 或更早）。
- 旧账本/缓存：`results/evaluator_ledger_v2.jsonl(.d)`、`results/evaluator_cache_v2.jsonl(.d)`。
- 旧报告/图：`reports/arms_{D01,D02,T01}_*.md`、`reports/arms_T05_*.md`（无 g230 后缀）及对应 `figures/arms_*`。
- g2.3.0 新结果：`results/arms_fsaf_v4_g230/`；新账本/缓存：`evaluator_{ledger,cache}_v3.jsonl.d`；
  新报告/图文件名含 `_g230` 后缀。

旧 g2.2.0 T05 停机确认见 #26 评论 7735013621：
charged M01 86 / M02 76 / M03 75 / M04 91 / M05 91 / M06 90 = 509/1536；
最后写入 20:26:24；PIDs 20084/29028/29176/28368/19508/29532 均不存在。