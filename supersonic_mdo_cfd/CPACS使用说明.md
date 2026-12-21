# Ma25 的 CPACS ↔ RCAIDE 转换包使用说明

Ma25 四学科项目 XML 采用扩展 2.0，使用 [项目转换入口](ma25_cpacs/README.md)。下文命令用于通用 CPACS 3.4 交换。

在 Windows PowerShell 或 PowerShell 7 中运行。项目的 `run.ps1` 会调用已安装转换包的 `D:\25\Softwares\RCAIDE\.venv`，无需激活 Anaconda。

```powershell
Set-Location 'D:\25\Softwares\RCAIDE'
.\run.ps1 -m cpacs_exchange --help
```

## 1. CPACS XML 转成 RCAIDE JSON

把 `$xml` 改成你的 **CPACS 3.4 XML** 的完整路径。每架飞机可以使用一个独立的输出目录。

```powershell
$xml = 'D:\你的模型目录\aircraft.xml'
$out = 'D:\25\Softwares\RCAIDE\outputs\cpacs-aircraft'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$json = Join-Path $out 'aircraft.json'

.\run.ps1 -m cpacs_exchange validate $xml
.\run.ps1 -m cpacs_exchange import-aircraft $xml $json --platform rcaide
```

`validate` 输出中应有 `"valid": true`。如果校验失败，先查看输出中的 `errors`。转换成功后，终端会列出 `output_path`、`sidecar_path` 和 `warnings`。

如果 XML 里有多个飞机模型，加上 `--model-uid`。取值是 XML 中目标 `<model uID="...">` 的 `uID`，例如 `AircraftA`。

```powershell
.\run.ps1 -m cpacs_exchange import-aircraft $xml $json --platform rcaide --model-uid 'AircraftA'
```

**保存或移动时带上整个输出目录。** `aircraft.json.cpacs-exchange.json` 配套文件保存原始 CPACS 上下文。若生成了 `aircraft.json.resources-*` 目录，也一并保留，里面可能有翼型坐标等资源。

## 2. RCAIDE JSON 导出成 CPACS XML

接着运行上一节的命令，沿用 `$json` 和 `$out`。根据输入来源选择一个模式。

```powershell
# 从 CPACS 导入生成的 JSON，使用配套文件中的源 XML 结构回写
$returned = Join-Path $out 'roundtrip.xml'
.\run.ps1 -m cpacs_exchange export-aircraft $json $returned --platform rcaide --mode roundtrip
.\run.ps1 -m cpacs_exchange validate $returned

# 从 RCAIDE 对象重建 CPACS 3.4 XML，适合没有源 CPACS 的模型
$rebuilt = Join-Path $out 'reconstructed.xml'
.\run.ps1 -m cpacs_exchange export-aircraft $json $rebuilt --platform rcaide --mode reconstructed
.\run.ps1 -m cpacs_exchange validate $rebuilt
```

只想检查 XML 能否经过 RCAIDE 往返时，可以直接指定两个 XML 路径。

```powershell
$direct = Join-Path $out 'direct-roundtrip.xml'
.\run.ps1 -m cpacs_exchange roundtrip $xml $direct --platform rcaide
```

## 3. 用本机 B737 示例走一遍

在项目目录运行下面的命令。它从本机的 RCAIDE 示例脚本生成一份可导入的 CPACS 3.4 XML，再写出 RCAIDE JSON 和回写的 XML。

```powershell
Set-Location 'D:\25\Softwares\RCAIDE'
$sample = 'D:\CPACS-Exchange\tests\fixtures\rcaide\VnV\Vehicles\Boeing_737.py'
$out = 'D:\25\Softwares\RCAIDE\outputs\cpacs-b737-example'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$xml = Join-Path $out 'boeing737.xml'
$json = Join-Path $out 'aircraft.json'
$returned = Join-Path $out 'roundtrip.xml'

.\run.ps1 -m cpacs_exchange export --vehicle-module $sample --trusted-python --factory vehicle_setup --output $xml --deterministic
.\run.ps1 -m cpacs_exchange validate $xml
.\run.ps1 -m cpacs_exchange import-aircraft $xml $json --platform rcaide
.\run.ps1 -m cpacs_exchange export-aircraft $json $returned --platform rcaide --mode roundtrip
.\run.ps1 -m cpacs_exchange validate $returned
```

自己的 RCAIDE Python 飞机模型也可以用 `export`。将 `$sample` 换成脚本路径，将 `--factory` 后面的名称换成返回 `RCAIDE.Vehicle` 的无参函数。`--trusted-python` 会执行该脚本，只用于你信任的代码。

## 4. 在 RCAIDE 脚本中读取

把下列代码放进自己的脚本，用 `.\run.ps1 .\my_script.py` 执行。修改路径后，`vehicle` 就是可以在当前脚本中使用的 RCAIDE 对象。

```python
from cpacs_exchange import load_aircraft, load_vehicle

# 读取已保存的 RCAIDE JSON
result = load_aircraft(r"D:\25\Softwares\RCAIDE\outputs\cpacs-b737-example\aircraft.json", "rcaide")

# 直接从 XML 读入时，可将上一行替换成下面这行。
# result = load_vehicle(r"D:\models\aircraft.xml", "rcaide")

vehicle = result.vehicle
print("固定翼分析输入齐全", result.analysis_inputs["ready"])
print("缺失字段", result.analysis_inputs["missing_fields"])
```

XSD 校验检查 XML 的结构。准备运行 RCAIDE 气动分析时，另查 `ready` 和 `missing_fields`。完整推进系统和任务设置需要在 RCAIDE 中单独配置与验证。

## 5. 常见问题

| 现象 | 处理 |
| --- | --- |
| 找不到 `cpacs_exchange` | 进入 `D:\25\Softwares\RCAIDE`，用 `.\run.ps1 -m cpacs_exchange --help` 检查项目解释器。 |
| `unsupported CPACS version`，或 3.5 文件提示 `versionInfos` 不符合预期 | 独立包使用 CPACS 3.4。向来源软件导出 3.4，或用 CPACS 查看器打开 3.5 做查看。只改 XML 里的版本号不会转换文件结构。 |
| Ma35v3 的现有 3.4 文件校验通过，转换却报 `UnboundLocalError`，提到 `length` | 这是当前独立包在该文件上触发的翼面解析错误。用第 3 节的 B737 检查安装，Ma35v3 需要修复解析后再转换。 |
| `pip check` 提示 NumPy、SciPy 或 pandas 超过版本上限 | 当前项目保留了既有依赖版本。B737、E190、Concorde 的往返样例已在这组版本上通过，日常转换直接用 `run.ps1`。 |

查看某条命令的参数，可以在命令后加 `--help`。例如 `.\run.ps1 -m cpacs_exchange export-aircraft --help`。
