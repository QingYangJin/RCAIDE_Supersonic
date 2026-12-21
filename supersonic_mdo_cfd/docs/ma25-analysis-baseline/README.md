# Ma25 后续分析基准

2026 年 11 月 30 日更新主翼扭转。翼根至内外翼交界（kink）的相对扭转设为 **0°**，这段主翼的剖面安装角全为 **+2°**。前体安装角为 −0.5°。外翼末站及翼尖端站的安装角为 −1°，相对翼根为 −3°。构型带一对外倾垂尾。

| 主翼剖面站 | 半翼展向坐标 y（m） | 参考弦长（m） | 安装角 |
| --- | ---: | ---: | ---: |
| 外露翼根 | 4.650 | 59.369 | +2° |
| kink | 10.500 | 34.444 | +2° |
| 外翼末站 | 24.980 | 9.250 | −1° |
| 翼尖端站 | 26.980 | 0 | −1° |

| 几何量 | 数值 |
| --- | ---: |
| 外形长 × 总展宽 × 高 | 90.018 × 53.960 × 10.867 m |
| 主翼参考几何展长 | 48.960 m |
| 主翼外露投影面积 | 1,199.500 m² |
| 翼身整流区投影面积（单列） | 105.103 m² |
| 外形总湿面积 | 4,525.109 m² |

新版外形已生成并通过闭合及非流形边检查。基准清单记录当前外形文件和 SHA-256，并为后续气动对比保留 1,200 m² 的参考面积与原力矩参考量。[基准清单](baseline.json) · [新版外形 STL](../../Softwares/RCAIDE/outputs/ma35-m02-incidence-limited-20261130/cases/fore-0.5_wing+2.0_twist+0.0_-3.0/with-v-tail.stl)

[四视图及展向安装角](../../Softwares/RCAIDE/outputs/current-analysis-baseline-20261130-twist-0-minus3/geometry.png) · [几何 PDF](../../Softwares/RCAIDE/outputs/current-analysis-baseline-20261130-twist-0-minus3/geometry.pdf) · [可旋转三维模型](../../Softwares/RCAIDE/outputs/current-analysis-baseline-20261130-twist-0-minus3/geometry-3d.html)

Ma 3.5 巡航已用同一套一阶 Euler 粗网格计算 3.5°–6.0° 的六个迎角。4.5° 直算给出 C_L = 0.12992，较名义和重载等升力目标低 16.43% 和 19.86%。按 5.5° 与 6.0° 直算点线性插值，等升力迎角分别为 5.58° 和 5.85°。

按 4°–5° 的机体法向力和俯仰力矩变化求得巡航纵向气动中心 x = 58.486 m，位于 z = 0 参考平面，距机鼻最前点约 58.50 m。六点拟合给出 x = 58.505 m。计算保持操纵面位置固定和侧滑角为 0°。六点均通过积分量波动筛选，250 步结束时的 log10 RMS 在 −4.96 与 −4.86 之间。Ma 0.2 当前待重算。

[巡航逐点气动数据](aero-vs-alpha.csv) · [升力与气动中心计算记录](cruise-lift-and-ac.json) · [上一版几何与气动数据](history/twist-plus3-minus3/README.md)

在仓库根目录运行以下命令可复核源文件哈希并重绘几何图。

```powershell
& ./Softwares/RCAIDE/.venv/python.exe -B ./docs/ma25-analysis-baseline/export_baseline.py
```

