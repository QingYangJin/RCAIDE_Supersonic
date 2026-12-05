## ISSUE20-H2 第六轮增量回执：3-seed 短程复验闭环（D2 关闭）

> 承接 [#issuecomment-7444449959](https://github.com/QingYangJin/RCAIDE_Supersonic/issues/20#issuecomment-7444449959)。本条只报一处状态变化：**D2（跨 seed 方差）已从「2/3 个 seed」补到 3/3，闭环**。其余结论不变，不重复贴第五轮全文。

---

### 一、3-seed 短程复验最终结果

协议：`a1_seed_sweep.py --iters 100 --seeds 1,2,3`（P8 补丁让 `FSAF_SEED` 同时改写 `"seed": 0,` 与 `"env_seeds"`，三个 seed 的任务分布与采样流互不相同）。每个 seed 保留 `weights/theta/stats/params_99` 四件套快照（训练 `n_iters` 0..99，末轮编号 99，与主训练 0..999 同语义）。

| seed | 训练目录 | ckpt 数 | 覆盖迭代 | 末段 avg_ep_reward (mean ± sd) | avg_step_reward | avg_ep_len | 墙钟 (s) |
|---|---|---|---|---|---|---|---|
| 1 | `2026-12-06-01-21-03` | 11 | 0–99 | 277.31 ± 315.10 | 3.576 | 91.1 | 3667 |
| 2 | `2026-12-06-02-22-10` | 11 | 0–99 | 373.97 ± 266.39 | 6.045 | 76.4 | 3785 |
| 3 | `2026-12-06-03-25-15` | 11 | 0–99 | 315.58 ± 243.09 | 3.533 | 103.0 | 3419 |

**跨 seed 一致性**：末段 `avg_ep_reward` mean=**322.29**、sd=**48.68**、**CV=15.1%**、range=[277.31, 373.97]（n=3）。

读法：n=2 时 CV 为 21.0%，补到 n=3 后降到 15.1%——三个 seed 的末段水平落在 277–374 区间内，量级一致但分散度不小；配合训练曲线本身的强震荡（A1 报告 3.1）说明**单 seed 的单点数值没有意义**。该短程只给量级，不能替代 300 轮的跨 seed 结论（D2 仍标注为「短程」）。

### 二、这一条改变了什么 / 没改变什么

**改变**：
- A3 报告偏差表 D2 行、7.3 节「尚不能回答」条目、A1 报告第 6 节验收表「再复验 ≥3 独立 seed」行（→ **通过（短程）**）全部由 `refresh_all.py` 自动刷新为 n=3 的最终数值。
- `out/a1_seed_summary.json` / `out/a1_seed_summary.md` 为 n=3 的最终版。

**没改变**：
- GP Table 2 的 8 格 ρ（2 格 1.000 / 1 格 ∈[0.8,1.0) / 5 格 <0.8）、黑盒五函数排名与 C1–C5 判定——这些只与 710/1000 轮档评测有关，3-seed 短程不参与。
- 训练量敏感性（A3 报告 3.4 节）的 300 / 710 / 1000 三档数字。

### 三、任务板状态

- **task-4（A1）**：1000 次迭代完整跑完（末轮 `n_iters`=999、`n_timesteps`=128000=max_steps、101 个 checkpoint、NaN/Inf 0、n_bad 恒 0）+ 短程 3 seed 复验 n=3 → **结项**。
- **task-6（A3）**：官方协议七臂 × 两族 178 个成功作业（0 失败）+ 710 轮档全量 Table 2 对账 + 黑盒五函数 + 1000 轮档训练量敏感性 → **结项**。
- 剩余为设计取舍而非 checklist 缺口：D5/D6（严格等预算未做）、D9（li 只扫 0 与 5）、D11（MetaBO-T 未纳入），均已在报告里列明原因与代价。

### 四、本轮新增/更新产物

| 类别 | 路径 | 说明 |
|---|---|---|
| 报告（更新） | `research/fsaf_reproduction/report_h2_A1.md` | 第 5 节 3-seed 表（n=3）、第 6 节验收表 |
| 报告（更新） | `research/fsaf_reproduction/report_h2_A3.md` | D2 行、7.3 节 |
| 数据 | `out/a1_seed_sweep.json` / `out/a1_seed_summary.json` / `out/a1_seed_summary.md` | 3 seed 登记 + 快照 manifest（含 sha256）+ 汇总 |
| 脚本 | `a1_seed_sweep.py`（LOGPAT 与末轮编号两处修复）/ `a1_seed_summary.py`（batch_stats 键名单复数兼容）/ `_repair_seed.py` | 3-seed 链路 |

*本条由 `write_h2_report3.py` 同一产物源生成，数字与 `refresh_all.py` 刷新后的报告一致。*
