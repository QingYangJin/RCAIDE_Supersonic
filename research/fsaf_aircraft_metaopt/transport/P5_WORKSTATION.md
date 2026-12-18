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

## 7. A 线（发动机与爬升剖面校核）

- 报告：`validation/p5_a_report.md`；逐点：`validation/p5_a_points_*.json`（112 点/例）；归因：`p5_a_attribution.json`；校准审计：`p5_a_calibration.json`；爬升规则：`p5_a_climb_rule.json`；审计：`p5_a_probe_audit.json`。
- 重跑 S4_07/X093、S4_07/X022、S4_06/X022（10 Mission / 300 VLM）；与 `p4_coverage_v03` 逐位一致、与 `p5_engine.json` 差 <1e-8。
- S4_07/X093 峰值油门 **1.0013718** @ climb_3 i=15（12,427.7 m，TAS 217.39，Mach 0.73674，质量 157,773.1 kg）；需求 118,786.4 N vs 同高度同 Mach 满油门 118,623.7 N，缺 162.7 N（0.137%）；满油门仅海平面静推 601.85 kN 的 19.71%。
- 需求分解：阻力 59.20% + 6 m/s 爬升势能 35.95% + TAS 加速 4.93% − 残差 0.08%。i=14→15 可用 −864.8 N、需求 +0.23 N 触发越线；质量闭合 3 次 0.99534→0.99988→1.00137。
- 敏感性：x15 0.39/0.40 → 0.96985/0.94542，门槛 ≈0.37835；TIT 1600 → 0.99438（但耗油 +18.9%）；短舱 2.05 → 1.00276；NCP 8/16/24 → 1.00127/1.00137/1.00137（非离散假象）。
- 公开校准审计：面积^1.25 结构限值在 777/747 尺度偏宽（MTOW +20.5%/+21.2%，MZFW +36.4%/+38.0%）；OEW/尾翼/推力与公开量级残差记录在案，未改任何模型常量。
- 固定剖面 vs `R-EXCESS-0.98` 规则：S4_07/X093 爬升 1752→1304 s，总航程 4467.21→4386.73 km（巡航 3791.57 不变），最低梯度 2.61%；三例均通过但未重闭合，**不是可行标签**。

## 8. B 线（补充设计覆盖）

- 报告：`validation/p5_b_report.md`；记录：`p5_b_records.json`（408 行）；边界：`p5_b_boundary1.json`；审计：`p5_b_audit.json`；资源：`p5_b_resources.json`；事前计划：`p5_b_plan.md`。
- B1→B2→B3 = 51 设计 × 8 源任务 = 408（401 新跑 + 7 条上游同指纹 cited），401/401 SOLVED，0 ERROR / 0 缺失，审计 passed。
- 每任务 LHS48 可行：S4_01 34、S4_02 28、S4_03 28、S4_04 22、S4_05 34、S4_06 6、S4_07 2、S4_08 30 → 6/8 达 ≥10；S4_06、S4_07 未达（保留证据，不扩无效全量）。
- 全 8 任务共同可行：all51=2（D093、H002），LHS48=1（H002）。分层：focused 69.5%、global 4.7%、paired 91.7%（定向与全域分开）。
- 失败码：throttle_margin 197、MTOW 56、MZFW 52、tank_margin 37。新跑 1259 Mission / 37,770 VLM，8 worker，总墙钟 1h58m48s，最低可用内存 10.69 GB。

## 9. 当前未完成 / 限制

- 8 任务共同可行 ≥10 未达到（全 8 共同仅 2 all51 / 1 LHS48）；S4_06、S4_07 仍小于每任务 10 可行。
- 16/24/32 源任务：尚无真实 source 标签（`runs/source` 只覆盖 8 任务×96），且校准未冻结为新版本，未推进。
- 未做封存测试或正式排名；未使用 holdout；旧 #26–28 账本未改。

## 10. B 线 R2：定向二轮补样（已达 ≥10 目标）

- 预注册：`validation/p5_b_r2_plan.md`、`validation/p5_designs_r2.csv`（K001–K032：model-guided 16 + local-perturb 16，自适应自 B1–B3 边界；定向，不作无偏可行率）。
- 32 K 设计 × 8 源任务 = 256 新 job：256/256 SOLVED，审计 0 errors，可行 254/256（99.2%）。
- S4_06 31/32、S4_07 32/32 → LHS48+R2 可行 37 / 34，均 ≥10（此前 6 / 2）→ 目标达成。
- **全 8 任务共同可行 33 个**：K 设计 31 个（K027 在 S4_06/S4_08 不可行）+ 原 D093、H002。
- 资源：866 Mission / 25,980 VLM，wall 79.5 min（8 worker）；失败仅 throttle_margin ×2。
- 证据：`validation/p5_b_r2_audit.json`、`p5_b_r2_report.md`、`p5_b_r2_stage1_audit.json`。
