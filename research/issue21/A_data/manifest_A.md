# A 系列图数据清单（Issue #21 A3 逐图交付）

| 图号 | 名称 | PNG | PDF | CSV | 原始 JSON | 字节 |
|---|---|---|---|---|---|---|
| A2-1 | 高度-航程 | OK | OK | OK | `a2_results.json` | 62907 |
| A2-2 | TAS/CAS/Mach-航程 | OK | OK | OK | `a2_results.json` | 85175 |
| A2-3 | 质量-航程 | OK | OK | OK | `a2_results.json` | 62000 |
| A2-4 | 累计油耗-航程 | OK | OK | OK | `a2_results.json` | 54860 |
| A2-5 | 各段耗油柱状 | OK | OK | OK | `a2_results.json` | 55226 |
| A2-6 | 推力/阻力/油门/残差 | OK | OK | OK | `a2_results.json` | 188007 |
| A3-1 | 扰动矩阵六组敏感性 | OK | OK | OK | `a3/*.json` | 359474 |
| A3-2 | 油门/推力包线越界 | OK | OK | OK | `a3/*.json + a3_check.json` | 168619 |

每张图的 PNG/PDF 与 CSV 均按图号独立可查；CSV 为逐点/逐段/逐算例原始数值，JSON 为求解器直接输出（不经手抄）。
