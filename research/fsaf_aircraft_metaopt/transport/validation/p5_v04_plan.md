# P5 v0.4 校准候选：独立结构质量限值（仅面积指数）

## 1. 依据
`validation/p5_a_calibration.json`（A 线公开资料校准审计）：v0.3 对 MTOW/MZFW 共用一个面积指数 1.25，在 777-200ER（427.8 m²）预测 MTOW +20.5%、MZFW +36.4%；在 747-400（541.2 m²）预测 +21.2%/+38.0%。因此 v0.4 只改结构限值面积指数。

## 2. 改动（唯一改动）
- v0.3: `MTOW = 79,016·(S/127.561969)^1.25`、`MZFW = 62,731·(S/127.561969)^1.25`。
- v0.4: `MTOW = 79,016·(S/127.561969)^1.0957630363486348`、`MZFW = 62,731·(S/127.561969)^0.9931891718273884`。
  - 指数用 737-800 锚点 + 777-200ER 公开值（面积 427.8 m²、MTOW 297,550 kg、MZFW 208,652 kg）双对数两点拟合（截距固定为 737-800 锚点）。
  - 747-400（396,890 kg / 276,691 kg / 541.2 m²）只作尺度参考，不进拟合：v0.4 预测 385.0 t（−3.0%）/ 263.5 t（−4.7%）。
- 版本：`calibration.VERSION='transport-v0.4'`，`sizing.MODEL='transport-tutorial-v0.4'`。
- **未改**：OEW 7 项幂律、尾翼容积（x17 默认 0.90、V_V=0.083）、发动机循环（TIT 1500 K、教程 1.6 m 短舱）、4D 任务域、17D 边界（x15≤0.40）、7 段剖面。

## 3. 校核
### 3.1 三尺度锚点（x15=0.40，v0.4 重跑；见 validation/p5_v04_anchors.json）
| 锚点 | x1 | 可行 | 耗油 kg | throttle_max | MTOW 限 kg (v0.3→v0.4) | MTOW margin | MZFW 限 kg (v0.3→v0.4) | MZFW margin |
|---|---:|---|---:|---:|---|---:|---|---:|
| A1 | 500 | true | 3470.27 | 0.83180 | 74732.79→75248.48 | 14248.7 | 59330.55→60013.79 | 3986.3 |
| A2 | 580 | true | 17142.49 | 0.84530 | 139235.36→129834.90 | 13428.5 | 110539.30→98394.15 | 632.1 |
| A3 | 460 | true | 56537.39 | 0.83263 | 428362.13→347721.29 | 120862.4 | 340077.77→240303.00 | 72810.3 |
三例均 SOLVED / CONVERGED / feasible（burn 与 v0.3 逐位相同；只变限值）。A2 的 MZFW 余量只有 632 kg，是 v0.4 下的紧约束。

### 3.2 对已有 B 线 v0.3 记录的影响（离线约束复算，不重跑仿真）
`validation/p5_v04_impact.json`：657 条 v0.3 B 线 summary，按每个 record 的 `history[-1].design.area_m2` 重算限值：True→True 455、False→False 202；**无可行→不可行、无不可行→可行**（0 翻转）。旧可行集合的最小新 MTOW/MZFW 余量 7,081 / 3,110 kg。

## 4. 证据 / 复现
- `validation/p5_v04_calibration.json`：拟合、残差（v0.3 vs v0.4）、锚点限值对照、未改清单。
- `validation/p5_v04_anchors.json`：v0.4 三个锚点结果（request_ids / 3–4 次 Mission / 90–120 VLM，共 10 Mission / 300 VLM / 214 s）。
- `validation/p5_v04_impact.json`：657 条 B 线记录的离线 what-if。
- `validation/p5_v04_changes.diff`：`calibration.py`、`sizing.py` 的完整 diff；v0.4 工作副本在本地 `research/fsaf_aircraft_metaopt/transport_v04`（未入 git，runs 独立）。

## 5. 限制
- 这是一份**候选**校准（仅结构限值指数）；未冻结为默认。是否接受为 v0.4 并据此扩到 16/24/32 源任务需上游确认。
- 结构限值只影响约束判定，不影响燃油/质量/油门仿真；所以离线 what-if 与重跑等价（锚点重跑已确认 burn 相同）。
- OEW/尾翼容积/推进模型未重新标定（无可靠公开拟合；见 p5_a_calibration.json 的残差与限制）。
- 未实施 R-EXCESS-0.98 爬升规则（仍是提案），也未重算 16/24/32 源任务。