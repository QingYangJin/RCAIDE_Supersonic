# P5 工作机 C 线：theta_710 + v0.2 完整池的真实航空 TC-FSAF 训练

本文件记录工作机在 `research/p5-workstation` 上的 C 线结果。上游 `research/p5-tc-feasibility` 的 v0.3 小池先导（P5.md）与本结果分开报告：本结果来自匹配 `runs/source/run.json` 指纹的 v0.2 完整 8×96 fit 池，不含合成权重，不使用 X000 参考与 holdout。

## 1. v0.2 快照核对

- 候选提交：`416ddc33b2720b4d0de420858adfbf024ddefacb`。
- 独立目录 `research/fsaf_aircraft_metaopt/transport_v02`（本地工作副本，未入 git）：以 `8c0598a3` transport 为底，恢复 416ddc33 的 `calibration.py`、`sizing.py`、`README.md`，只从 9368 引入训练三文件 `policy.py`、`p4_train.py`、`p5_train.py`。
- `runs/source/run.json` 的 10 个文件 SHA256 与 4 张表 SHA256 逐项相等；重跑 `design.py` 后 `collect.metadata() == run.json` 为 True；包版本：rcaide-leads 1.5.0、numpy 2.4.6、scipy 1.17.1、trimesh 5.1.1、shapely 2.0.7。
- 详见 `validation/p5_workstation_v02_snapshot.json`。

## 2. 数据核对

- `runs/source` 776 条记录、776 个唯一 request_id、model_version 全为 `transport-tutorial-v0.2`。
- 768 条 8×96 fit 入训练（69 可行，8.98%），8 条 X000 参考隔离。`load_sources` digest = `0447f6da88458259a74201ace865a4f3ba9dc1b654feb30256284b25599dd4a3`。
- 逐任务 fit 可行：S4_01 19、S4_02 11、S4_03 7、S4_04 4、S4_05 21、S4_06 1、S4_07 0、S4_08 6。

## 3. 训练命令与 100 步检查点

```
# cwd = research/fsaf_aircraft_metaopt/transport_v02
python p5_train.py --source .../transport_v02/runs/source \
  --theta710 .../iter_0710/theta_710 --batches 1 --model tc   --steps 100 --output runs/p5_air_tc_b1
python p5_train.py --source .../transport_v02/runs/source \
  --theta710 .../iter_0710/theta_710 --batches 1 --model fsaf --steps 100 --output runs/p5_air_base_b1
```

| 组 | checkpoint SHA256 | 步数/回合 | 总步时 | max grad | 末步 grad | encoder Δ | 训练期可行 | 首可行命中 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| TC `runs/p5_air_tc_b1` | `5f31859cf8cb0aaf1100d6ca76aec8c0f0a6bc07417dffde585c028411fe5355` | 100 / 300 | 114.70 s | 10.3947 | 6.1143 | 1.2994 | 1746/19200 (9.09%) | 260/300 |
| 无条件 `runs/p5_air_base_b1` | `8f78bf66dd9d331de356f17cf9b35f780c5375e01058ee47177c031d86984582` | 100 / 300 | 111.44 s | 0.3431 | 0.0729 | 0 | 1731/19200 (9.02%) | 260/300 |

- step 1→2→100 同一配置续跑成功（无配置漂移）；target_version 网格 0,5,…,95 共 20 次同步；grad 全程有限。
- checkpoint 含 config、model、target、optimizer、100 条 history；receipt.json SHA256：TC `bd8294e0…`、fsaf `3c8d42e5…`。
- 无新仿真请求（0 Mission / 0 VLM / 0 缓存），仅复用原 776 条真实 v0.2 记录。

## 4. 同初始观察、同预算的配对回放

8 任务×3 种子=24 回合，Frozen/Adapted 同前缀（seed 113–115，32 初始 + 32 查询=64）。

| 组 | Frozen 命中 | Adapted 命中 | 可行率 | 首次可行均值(中位) | 均值最小违反 | 均值最优耗油 kg | 首查询换条件动作变化 |
|---|---:|---:|---:|---:|---:|---:|---:|
| TC | 21/24 | 21/24 | 0.1100 | 18.38 (14) | 0.000345 | 18888.75 | 0/24 |
| 无条件 fsaf | 21/24 | 21/24 | 0.1009 | 18.38 (14) | 0.000345 | 18889.31 | 0/24 |

- S4_07 仍 0 可行（最小违反 0.002761）；S4_06 仅 1 可行；未删任务。
- Frozen 与 Adapted 的 24 回合动作完全一致（Adapted theta 最大改动 0.0197，未翻转任何 argmax），未观察到适应性收益。
- 未看到独立迁移优势结论：TC 与无条件基线首次可行指标相同，可行数量略多（训练 1746 vs 1731；回放可行率 0.1100 vs 0.1009）。

## 5. 正确性检查

- `python -m unittest -v test_p5 test_p4 test_transport`：25 项 OK（`validation/p5_workstation_tests.txt`，含真实 theta_710 加载）。
- 未来标签不变性（`validation/p5_workstation_future_labels.json`）：把前 48 个已观察点以外的 48 个标签全部置 NaN/0.5 后，S4_05、S4_07 在 seed 113/114 上 `seq[:49]` 与首个 query state/action 完全一致。

## 6. 证据与复跑

- `validation/p5_workstation_v02_snapshot.json`：v0.2 快照与指纹。
- `validation/p5_workstation_100steps_v02.json`：100 步配置、逐回合 details 与汇总。
- `validation/p5_workstation_future_labels.json`：未来标签不变性。
- `p5_report_full.py`：配对回放报告脚本（在 v0.2 快照 cwd 下运行）。

限制：v0.2 的 768 条 source 中 S4_07 无可行点；池内回放为开发期回顾，不构成独立迁移或正式测试结论。