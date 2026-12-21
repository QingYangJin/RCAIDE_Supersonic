# Ma3.5 超声速飞机 MDO 与 CFD 分析资料包（供上游审阅）

本目录汇集了 **Ma25（设计巡航马赫数 Ma 3.5）** 超声速飞机项目的参数化建模、多学科优化（MDO：差分进化与 NSGA-II）、SU2/Gmsh/STAR-CCM+ CFD 分析与配平/稳操研究源码及核心结果报告，并与仓库内 [tutorials/Planes](../tutorials/Planes) 构成完整的基准与代码审阅包。

- 整理同步日期：2026-12-21
- 源码与报告来源：本地关联工程 `D:\25`（独立仓库 `QingYangJin/ma25`）及 `D:\25\Softwares\RCAIDE`
- 为保持 Git 仓库轻量，已剔除 `.venv`、求解器体网格/重启动文件（`.su2`/`.msh`/`.vtu`/`.vtk`）、本地二进制工具包（`tools/vorlax*.zip`、`pip-cache`）、大型第三方文献 PDF 及原始运行缓存。

---

## 1. 审阅导航：两大部分的对应关系

| 仓库路径 | 定位与核心内容 |
| --- | --- |
| [`tutorials/Planes/`](../tutorials/Planes) | **Ma 3.5 选定整机基准工作快照**（70 文件，约 60.7 MB）：含 CPACS 3.4 整机定义与 15 项气动/稳操/任务资源（`01_CPACS_Ma25/`）、选定整机 CFD 外表 STL/NPZ（`02_CFD_当前整机/`）、RCAIDE 原生布局（`03_RCAIDE_飞机布局/`）、v4 优化历史基线（`04_优化历史基线/`）、OpenVSP 源模型（`05_OpenVSP_源模型/`）、v3 CPACS 历史归档（`06_历史_Ma35v3_CPACS/`）、四视图与重放脚本 `重建参数化外形.py`。 |
| [`supersonic_mdo_cfd/ma25_mvp/`](ma25_mvp) | **核心参数化几何与气动求解包**：Taylor–Maccoll 锥流乘波体前体（`geometry.py`）、5 阶 CST 翼型与分段机翼（`wing_cst.py`、`wing.py`）、前体-机身 Hermite 过渡与翼身融合（`airframe.py`、`fairing_comparison.py`）、V 尾/双腹鳍与布尔接缝（`tail_surfaces.py`、`tail_attachment.py`、`tail_study.py`）、面积律（`area_rule.py`）与超声速工程气动（`aero.py`）。 |
| [`supersonic_mdo_cfd/Ma35_V4_CST_Optimization/`](Ma35_V4_CST_Optimization) | **差分进化（DE）单/约束减阻优化源码与结果**：4 设计变量（前体 `a0`/厚度、主翼 CST 弯度、外翼后掠角），含 `runs/20261124-de-full-r2/` 的 `实验结果.md`、862 评价记录、Pareto 参数与细网格复核。 |
| [`supersonic_mdo_cfd/Ma35_V4_CST_NSGA2/`](Ma35_V4_CST_NSGA2) | **多目标 NSGA-II（高速 Ma 3.5 + 低速 Ma 0.2）优化源码与验证**：8 设计变量、VORLAX + 激波膨胀 + 摩阻高超声速模型（`nsga2/high_speed.py`）、低速耦合 VLM（`nsga2/model.py`）、三校验门禁（`qualification/gate.json`），以及 `runs/ma35-v4-nsga2-20261126/` 和 `runs/compromise-7ef1d5b1-verification-20261127/`（Euler/RANS 验证报告）。 |
| [`supersonic_mdo_cfd/cfd_and_trim_studies/`](cfd_and_trim_studies) | **整机 CFD、配平减阻、翼角优化、稳操与任务燃油分析脚本及汇总数据**：包括第 5 章全套 CFD 算例与模态分析（`ma25-ch05-cfd-20261209/`）、选定外形生成链（`ma25-tail-trim-drag-20261207/run.py`、`ma25-fixed-tail-20261201/geometry_build.py`、`ma35-cst-exposed-wing-20261129/build_geometry.py`）、24.3 km 巡航翼角 NSGA-II（`ma25-cruise-nsga-wing-20261205/`）、RANS 网格诊断（`ma25-su2-cruise-check-20261207/`）与任务燃油初筛（`ma25-mission-fuel-screen-20261207/`）。 |
| [`supersonic_mdo_cfd/ma25_cpacs/`](ma25_cpacs)、[`cpacs_viewer/`](cpacs_viewer) 及根脚本 | **RCAIDE 整机装配与 CPACS 双向接口**：`ma25_vehicle.py`、`ma25_layout.py`、`ma25_tank_mission.py`、`ma25_planform_focus.py`、`show_ma25_geometry.py` 及 CPACS 模式校验/查看器。 |
| [`supersonic_mdo_cfd/docs/`](docs) | **工作流图、基准文档与手动 CFD 指南**：含 `ma35-v4-geometry/`（MDO/多保真/CFD 反馈 `.drawio` 流程图）、`ma25-analysis-baseline/`、STAR-CCM+ 2406 手动 CFD 教程及项目状态总览 `README_ma25_project_status.md`。 |
| [`tutorials/Optimization_Wing_Planform_Fuel_Burn/`](../tutorials/Optimization_Wing_Planform_Fuel_Burn) & [`tutorials/Simulation_Turbojet_Supersonic_Aircraft_4500nmi_Mission/`](../tutorials/Simulation_Turbojet_Supersonic_Aircraft_4500nmi_Mission) | 仓库原有 RCAIDE 并行差分进化模板与协和超声速任务算例（已在 `main` 分支中）。 |

---

## 2. 当前 Ma 3.5 基准关键指标速览

- **项目代号与设计点**：代号 `Ma25`，**设计巡航马赫数为 Ma 3.5**（高度 `24.3 km`，巡航速度 `1042.94 m/s`，动压 `23.99 kPa`）。
- **选定外形**：算例 `tail-plus-1deg-outer-washout`，几何哈希 `5fcb30d47e2988d60578886580f9be8e35afcbda2d3362bf802ce8f141d974e2`。
- **整机尺度**：机长 `90.02 m`、总展宽 `53.96 m`、机身宽 `8.36 m` / 高 `6.50 m`、参考面积 `S_ref = 1200.0 m²`、参考弦长 `34.85 m`（CFD）/ `34.80 m`（CPACS）、全机湿面积 `4729.45 m²`；货舱硬包络 `26.0 × 5.2 × 4.4 m`。
- **构型组成**：Taylor–Maccoll 乘波前体（`M_design=3.5`、激波角 `20°`、安装角 `-0.5°`）+ 前体-机身过渡 + 机身 + 翼身融合 + 4 站位主翼（局部安装角 `[2.4741°, 2.224075°, 1.8241°, 2.944958°]`，5 阶 CST `t/c ≈ 4%`）+ 44° 外倾 V 尾（安装角 `-16.332°`、反弯 `0.014`）+ 固定双腹鳍；推进安装状态为 `unmodeled`。
- **质量与燃油**：`MTOM = 410.0 t`、`OEM = 195.24 t`、商载 `45.0 t`；4 油箱 95% 充装可用油量 `275.54 t`（RCAIDE 参考状态起飞重 `354.14 t` / 油量 `113.9 t` / `X_cg = 53.38 m`；7400 km 任务筛选态起飞重 `402.99 t` / 油量 `162.74 t`）。
- **SU2 8.5.0 Euler 巡航气动基线（Ma 3.5, `H = 24.3 km`, `α = 4.302°`, `X_ref = 44.816 m`）**：
  - 粗网格：`CL = 0.1207`、`CD_p = 0.02388`（任务筛选基准压阻 `L/D = 5.16`，加估算摩阻 `CD_f = 0.00453` 后 `L/D = 4.32`）、`CMy = -0.03030`
  - 加密网格：`CL = 0.1206`、`CD_p = 0.02597`（`L/D ≈ 4.64`）、`CMy = -0.02823`
  - 静稳定导数：`dCL/dα = 1.455 /rad`、`dCMy/dα = -0.586 /rad`（纵向静稳定）

---

## 3. 审阅时重点关注的已知约束与待解问题

1. **航程与燃油缺口**：计入估算摩阻（`L/D = 4.32`）并在参考 `TSFC = 1.12` 下，7400 km 航程存在约 `26.8 ~ 45.9 t` 燃油缺口（见 `cfd_and_trim_studies/ma25-mission-fuel-screen-20261207/任务燃油初步分析.md`）。
2. **网格敏感性与黏性计算**：加密网格压差阻力上升（`0.02388 → 0.02597`）；低速（`Ma 0.288/0.319`）与跨声速（`Ma 0.85/1.2`）无黏/黏性算例仍有收敛与边界层网格问题（见 `cfd_and_trim_studies/ma25-ch05-cfd-20261209/第五章CFD数据交接.md`）。
3. **推进与多表示同步**：推进安装及力矩耦合尚未建模；CPACS 截面、RCAIDE 布局和 CFD 外表为三套独立表示，参数优化后需同步更新。
4. **重放路径说明**：`tutorials/Planes/重建参数化外形.py` 与部分历史分析脚本仍包含原工程绝对路径（`D:\25\Softwares\RCAIDE`）；开展新一轮自动化优化前建议将路径参数化并接入当前仓库的 `supersonic_mdo_cfd/ma25_mvp/`。
