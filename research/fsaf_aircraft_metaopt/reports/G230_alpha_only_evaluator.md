# G2.3.0 alpha-only 评价器切换与 T01 x0 自检

依据：Issue #26 评论 https://github.com/QingYangJin/RCAIDE_Supersonic/issues/26#issuecomment-7734846583
（用户 2026-12-15 20:18 决定；旧 g2.2.0 评价器作废，T05 已停机）。

## 评价器变更

- `MODEL_VERSION = g2.3.0`，`MODEL_TAG = g230`。
- VLM 训练网格：Mach = `[0.1, 0.3, 0.5, 0.65, 0.85, 0.9]`（仅 6 个亚声速点）；
  angle_of_attack = `[-2, 0, 2, 5, 8]` deg（5 点）。
- 仅 alpha 扫掠：`_alpha_train_model` 只构造 alpha 条件，VLM 调用 = 6×5 = **30 次/几何**（旧 g2.2.0 为 275）。
- 删除 β/u/q/p/r 与 slat/flap/aileron/elevator 四个控制面导数扫掠；
  `evaluate_surrogate` 读取缺失导数场时按 0 处理（`compute_stability_derivative` shim）；
  保留的 alpha 目标量与 CM_0/4 个 alpha 导数照 g2.2.0 口径。
- 其余冻结项（六臂、B=256、seed=20261213、30×15 VLM、16 控制点/段、7 段 mission、任务参数、约束与算法超参）不变。
- 隔离：新 `evaluator_cache_v3.jsonl(.d)` / `evaluator_ledger_v3.jsonl(.d)`；
  新 arms 命名空间 `results/arms_fsaf_v4_g230/`；新报告/图文件名带 `_g230` 后缀。
  旧 g2.2.0 的 `results/arms_fsaf_v4`、`evaluator_*_v2.*` 等原样保留并标为 LEGACY（见 results/LEGACY_g220_INVALID.md）。

## T01 x0 自检（正式 g2.3.0 代码，非 monkeypatch 探针）

| 项 | 值 |
|---|---|
| model_version | **g2.3.0** |
| evaluator sha256 | `5f524e01f24907a2d93c55e4f4a8ddfd73d7a8fb04c0db329e453faa06f00fbd` |
| x0 objective_fuel_kg | **4161.444669708770** |
| feasible / failure_codes | true / [] |
| converged_all | true |
| n_mission_calls | 1 |
| vlm_calls（6×5） | 30 |
| cache_hit | false（新缓存首次真实求解） |
| wall_s | 28.8 s |
| request_id / key | 20261215T203743-30524-f9053807 / 1130bcaf57cb38cc |

旧 g2.2.0 x0@T01 = 4161.436065950838；新值 +0.008603757932 kg（+0.00021%），符合用户接受的差异。
原始自检记录：`results/g230_selfcheck_x0_T01.json`；新账本首行同 request_id。

## 下一步

按 #26 评论规定顺序：T01 → T05 → T02 → T03 → T04 → T06，每任务六臂 B=256，全部从 0 重跑。
未启动其他任务，未重跑 D01/D02。