# Ma25 项目专用 RCAIDE

本目录保存 Ma25 项目的独立 RCAIDE 运行环境和脚本。`.venv` 与其他
RCAIDE 工作区分离，不使用其他工作区的解释器或 site-packages。

在 PowerShell 中进入项目的 `Softwares/RCAIDE` 目录运行环境检查：

```powershell
Set-Location 'D:\25\Softwares\RCAIDE'
.\run.ps1
```

运行自己的脚本：

```powershell
.\run.ps1 .\my_script.py
```

检查入口会输出 Python 路径、RCAIDE 版本、模块路径并创建一个空
`RCAIDE.Vehicle`。这只验证基础导入和对象创建，不代表飞机建模、
任务计算、数值结果或工程有效性已通过验证。

## CPACS XML 页签

双击桌面的 `RCAIDE GUI - CPACS XML` 图标，或双击本目录中的
`Start-RCAIDE-GUI.cmd`，启动带 CPACS 页签的 RCAIDE-GUI。默认打开
Ma35v3 的 CPACS XML；也可以将其他 XML 文件拖到 `.cmd` 图标上。
这个启动方式不需要修改 PowerShell 执行策略。

需要在 PowerShell 中启动时，运行：

```powershell
.\Start-RCAIDE-GUI.cmd 'C:\Models\Ma35v3_cpacs_strict.xml'
```

将示例 XML 路径换成要打开的文件。

也可以从 GUI 的 `File > Open CPACS XML`
打开文件。双击属性表的 `Value` 列编辑数值或属性。通过工具栏执行撤销、
重做、另存为和在 TiGLCreator 中打开。页内几何由 TiGL 生成，经 VTK 显示。

默认 TiGL 环境为 `D:\CPACS-Exchange\.runtime\tigl350`，可通过
`MA25_TIGL_ROOT` 指定其他兼容环境。当前页签校验 CPACS 3.5，默认复用
Ma35v3 严格版随附的 XSD。`MA25_CPACS_XSD` 可指定该版本模式的其他本地路径。
几何预览支持文件中直接定义的机身、翼面和发动机安装。货舱仍可在 XML 树中
查看。另存到其他目录时，XML 中的相对模式路径保持原值。

`requirements.txt` 固定 RCAIDE 顶层版本；`requirements-installed.txt`
记录安装时的 Python 包版本。2026-11-16 的检查通过了导入、空飞机
对象创建与 `pip check`。安装不包含对 OpenVSP、GUI、CFD 或其他
可选工具的验证。
