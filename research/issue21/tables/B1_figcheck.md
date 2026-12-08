# B1 逐图交付自检（13 格 x 原协议）

要求（Issue #21 B3）：每图号 `Bxx_original.png/pdf` + `summary.csv/md` + 逐 episode 轨迹 + 配置 + 生成脚本。

| 图号 | 函数 | 族 | 臂数(需求) | png | pdf | csv | md | paired | traj | config | 五件套+ | 缺列 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| B01 | Matern-3/2 3D | GP | 7(7) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B02 | Matern-3/2 5D | GP | 7(7) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B03 | RBF 3D | GP | 7(7) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B04 | RBF 5D | GP | 7(7) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B05 | SM[0.2,0.4,0.8] 3D | GP | 7(7) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B06 | SM[0.2,0.4,0.8] 5D | GP | 7(7) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B07 | SM[0.3,0.6,0.9] 3D | GP | 7(7) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B08 | SM[0.3,0.6,0.9] 5D | GP | 7(7) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B09 | Styblinski-Tang 2D | BB | 8(8) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B10 | Eggholder 2D | BB | 8(8) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B11 | Ackley 2D | BB | 8(8) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B12 | Dixon-Price 7D | BB | 8(8) | OK | OK | OK | OK | OK | OK | OK | OK | - |
| B13 | Powell 10D | BB | 8(8) | OK | OK | OK | OK | OK | OK | OK | OK | - |

汇总：png 13/13, pdf 13/13, traj 13/13, config 13/13, 完整 13/13