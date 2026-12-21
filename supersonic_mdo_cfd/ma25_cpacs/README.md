# Ma25 CPACS 四学科接口

飞机交换格式使用 CPACS 3.4。项目扩展 2.0 使用命名空间 `urn:ma25:toolspecific:2.0`，位于 `toolspecific/tool` 的 `Ma25 Project` 条目中。CPACS 标准树描述可交换的飞机几何，项目树通过 `modelUID` 指向对应的标准飞机对象。

```text
cpacs
├─ header
├─ vehicles
│  ├─ aircraft/model[@uID="Ma25"]
│  │  ├─ reference
│  │  ├─ fuselages
│  │  └─ wings
│  └─ profiles
└─ toolspecific
   ├─ tool "CPACS Exchange"
   └─ tool "Ma25 Project"
      └─ ma25:ma25Project[@schemaVersion="2.0"]
         ├─ configuration
         ├─ geometry
         │  ├─ representations/cpacsSections, taggedExterior
         │  ├─ reference
         │  ├─ parametricModel
         │  ├─ arrangement/cargoBay, fuelTankGeometry, landingGear
         │  └─ inputs
         ├─ aerodynamics
         │  ├─ reference
         │  ├─ representativeCases
         │  ├─ eulerDragScope
         │  ├─ analysisResources
         │  └─ stabilityAndControl
         ├─ mass
         │  ├─ designMasses
         │  ├─ tankCapacities
         │  ├─ loadCases
         │  └─ inputs
         ├─ propulsion
         │  ├─ installation
         │  └─ missionScreening
         └─ resources
```

| 接口 | 字段和关联 |
| --- | --- |
| 几何 | 源外形网格和 CPACS 截面是两种几何表示。CST、翼面站位、翼身融合参数属于 `parametricModel`。货舱、油箱几何和起落架位置属于 `arrangement`。油箱的 `hostUID` 指向标准 CPACS 部件。 |
| 气动 | `geometryRef` 指向几何接口。气动参考量采用源算例的归一化和力矩原点。定常导数、强迫运动和模态资料由资源引用连接。旧模态记录指向 `legacy-t1-t4` 工况。 |
| 质量 | `designMasses` 存放已知的设计质量。`tankCapacities` 和 `loadCase/tankLoad` 用 `tankRef` 指向同一个油箱定义。`referenceLoadCaseRef` 指向当前的机翼主储油装载，惯量缺项有状态字段。 |
| 推进 | `installation` 表示装机推进模型状态。当前 XML 记录为 `unmodeled`。已有耗油初筛保存在 `missionScreening`，并记录其假设和资源引用。 |

`configuration` 记录布局和源日期。`resources` 记录文件角色、相对路径与 SHA-256。XSD 约束四个接口和关键跨节点引用。CST 等项目内部参数沿用现有数据形状。

CPACS 3.4 的标准 `designMasses` 要求四个设计质量一起给出。当前 Ma25 定义把已知设计量和装载量放在项目扩展 `mass` 中。几何交换版保留标准几何和 CPACS Exchange 扩展。项目版保存四学科接口和配套资料。

飞机 XML 统一存放在 `D:\25\Softwares\XMLfiles`。后续 Ma25 飞机定义修改以该目录中的 `Ma25.xml` 为基准。旧版已移至 `D:\25\Archive\software-cleanup-20261215`。请在 PowerShell 中执行以下命令。

```powershell
Set-Location 'D:\25\Softwares\RCAIDE'
$v2 = 'D:\25\Softwares\XMLfiles\Ma25.xml'
.\run.ps1 -m ma25_cpacs inspect $v2
.\run.ps1 -m ma25_cpacs import-aircraft $v2 '.\outputs\ma25-cpacs-import\Ma25.json'
```

`import-aircraft` 调用现有 RCAIDE 适配器生成 JSON，并从项目扩展应用参考工况的整机质量、燃油、商载及重心定义。逐箱分配、气动表和推进假设保存在项目版 XML 及其配套资料中。保留 `schemas` 和 `resources` 以便移动项目版。

从一份已有的 Ma25 1.0 项目 XML 生成新版时，输出目录取一个新名字。

```powershell
.\run.ps1 -m ma25_cpacs upgrade '..\..\Archive\software-cleanup-20261215\ma25-cpacs-20261210\Ma25.xml' '.\outputs\ma25-cpacs-new'
```
