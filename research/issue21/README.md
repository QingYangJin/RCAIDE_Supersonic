# Issue #21 交付索引



分支 `research/airborne-mission-fsaf-benchmark` ｜ 更新 2026-12-10 15:20



两个工作包：**A**（RCAIDE 737-800 空中多段任务评价器）与 **B**（FSAF 高预算复现，逐图交付 B01–B13）。



## A 工作包：737-800 空中多段任务评价器



| 阶段 | 报告 | 状态 |

|---|---|---|

| A0 契约冻结 | [A0_contract.md](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/A_reports/A0_contract.md) | 已交付 |

| A1 质量与推力链打通 | [A1_input_chain.md](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/A_reports/A1_input_chain.md) | 已交付 |

| A2 基准算例（7 段 / 926 km） | [A2_mission.md](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/A_reports/A2_mission.md) | 已交付 |

| A3 扰动矩阵（18 算例） | [A3_regression.md](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/A_reports/A3_regression.md) | 已交付 |



图 A2-1..A2-6（6 张）与 A3-1/A3-2（2 张），均含 PNG+PDF，见 `issue21/A_figures/`；表与数据见 `issue21/A_tables/`、`issue21/A_data/`。



**可调用接口**：`issue21/A_scripts/a_eval.py`，返回 `valid/feasible/objective_fuel_kg/failure_codes/constraint_margins`，每次调用追加台账 `a_eval_ledger.jsonl`。



## B 工作包：FSAF 高预算复现（B01–B13 逐图）



| 类型 | 完成度 | 臂覆盖 |

|---|---|---|

| 原论文预算图（T=100 GP / T=80 黑盒，n=100/200 独立配对实例） | **13/13** | 7（GP）/ 8（BB），齐全 |

| 扩展 horizon 图（GP T=200 / 黑盒 T=160） | **13/13** | GP 7/7；B09–B13 为 7/8（缺 TAF-ME） |

| 等总预算图（B=500 次真实调用/任务/臂） | **13/13**（仅 FSAF 臂） | **1/7**，其余 6 臂待跑 |



进度快报（实时汇总，供审阅）：[B2_progress_report.md](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/B_reports/B2_progress_report.md)。

**B2 作业总账**：计划 195，成功 112，失败 13，未运行 70（其中 10 项已判物理不可行）。已耗算力 146.9 CPU-hours。

**剩余关键路径**：48 项等成本 GP（T=490）为 equal_cost 图补臂的主力，估算 26–42 小时墙钟（并发 5–8）。

逐图链接见 [B_delivery_index.md](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/tables/B_delivery_index.md)。



**B 报告**：[report_h2_B3_full.md](https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21/B_reports/report_h2_B3_full.md)（含论文 Table 2 逐格对账、paired Wilcoxon、扩展/等成本口径）。



## 复现环境



| 项 | 值 |

|---|---|

| 上游 FSAF | `pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae` |

| 主权重 | 自训 1000 轮，`weights_999` sha256 `4b07c85eb8ff5a6d73fdc1bc981b63a7d7491310608a17ef130c4e6d49bcc50a` |

| 评测权重 | `weights_710`（论文协议 checkpoint），5-shot 适配 |

| Python | 3.11.17 / torch 2.8.0+cu128 / GPy 1.13.1 / gym 0.17.1 |

| GPU | RTX 5060 8 GB（sm_120） |



## 口径说明



1. **三口径并存**：`raw`（上游原指标，可为负）/ `audit`（离散参考最优，保证 ≥0）/ `author`（作者 R\_best 修正，即论文 Table 2 口径）。

2. **负 simple regret 不是 bug**：上游 `function_gym.get_reward` 的 `y_max` 只在离散候选集上取，连续域可更高。

3. **等预算计费**：`B = n_init + 适配开销 + T`；FSAF 5-shot 适配按 250 次调用计入；MetaBO-T 的 100 轮 PPO 微调（30,000 采样）超出 500 预算，标「该预算不可执行」并另列真实成本。

4. **配对性**：同一 `env_seed` 下所有臂任务序列与初始点完全相同，故用配对 Wilcoxon。`d = FSAF − 对手`，`d>0` 表示 FSAF 更差。

