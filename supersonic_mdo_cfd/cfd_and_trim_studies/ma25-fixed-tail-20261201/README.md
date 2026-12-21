# 复算说明

在本目录使用项目的 .venv\python.exe。初算和整理流程如下。

    ..\..\.venv\python.exe geometry_build.py without-tail
    ..\..\.venv\python.exe pressure_check.py without-tail 3.5 4 4.5
    ..\..\.venv\python.exe screen.py
    ..\..\.venv\python.exe geometry_build.py candidate
    ..\..\.venv\python.exe geometry_build.py alternative
    ..\..\.venv\python.exe geometry_build.py tail-up
    ..\..\.venv\python.exe geometry_build.py incidence-adjusted
    ..\..\.venv\python.exe pressure_check.py candidate 3.5 4.5 5.5 6.5
    ..\..\.venv\python.exe pressure_check.py tail-up 3.5 5.5
    ..\..\.venv\python.exe pressure_check.py without-tail 3.5 5.5
    ..\..\.venv\python.exe pressure_check.py incidence-adjusted 3.5 5 6.25
    ..\..\.venv\python.exe yaw_pressure.py
    ..\..\.venv\python.exe validate.py
    ..\..\.venv\python.exe pressure_components.py
    ..\..\.venv\python.exe report.py
    ..\..\.venv\python.exe build_recommended.py
    ..\..\.venv\python.exe plot.py

- screen.json 与 design-trade.csv 保留几何和方案评分。results.json 汇总校正的外露面积、净空、质量、静力配平和装机压力结果。
- cases.csv 保留各工况重心端点和混控舵角。余量为正时表示该行程仍可用。尾舵和主翼分别采用初算行程，巡航主翼按 3° 限制。
- cruise-sensitivity.csv 与 low-speed-sensitivity.csv 列出质量、尾部效率、焦点及低速压力假设的敏感性。
- pressure-components.csv 包含巡航压力的表面积分。正纵向力矩为抬头。侧滑行的 beta 原始列记录 SU2 的输入符号，航向导数计算已换算为机体惯用符号。
- 外形目录中的 airframe.stl 和 geometry.json 记录封闭外形和装机面积。压力求解位于对应外形的 airframe/coarse 子目录。
- 低速采用光洁外形的压力斜率。实际起落架、地面效应和分析所需的动力、动态导数尚未具备。

