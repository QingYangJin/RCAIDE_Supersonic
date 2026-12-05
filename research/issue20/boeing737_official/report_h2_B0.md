# RCAIDE 波音 737-800 全任务剖面：官方教程核查（B0）报告

**Issue**：GitHub Issue #20 / ISSUE20-H2（B0 工作包）
**日期**：2026-12-05
**执行**：lead（单机复现，Windows 10.0.26300）
**结论一句话**：仓库版（ec65e5a9）与官网版（leadsgroup/RCAIDE_LEADS @ 5d80bd50 教程页）是**两份实质不同**的算例——质量输入、任务剖面、构型集合、油箱建模方式全部不同；两者都能跑完全部 11 段，但**两者都没有通过物理验收**：官网版自带的 Weights 输出就把燃油归零（Fuel −0.00），其 Landing 段同样病态（3108.66 s / 241.71 km 滑跑）。因此**不能以「官网图示通过」为由认定算例合格**。

---

## 1. 核查对象与文件指纹

| 项 | 仓库版（repo） | 官方版（offi） |
|---|---|---|
| 脚本 | `tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800.py` | `research/boeing737_official/Boeing_737_800_official.py` |
| 来源 | 本仓库 @ `ec65e5a9a723bc52df8075a395fcaf9e0fd0fc2b` | 官网教程 `https://www.docs.rcaide.leadsresearchgroup.com/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission/Boeing_737_800_Tutorial.html`（由 notebook 代码块 BLOCK 1/3/5/7/9/11/13/15/17/19 原文拼接） |
| 上游 | `leadsgroup/RCAIDE_LEADS @ 5d80bd5006828c967cc8d3425e29a9b3a3385608`（docs/UPSTREAM.md、tutorials/tutorial_index.json 均声明） | 同一 upstream 仓库的教程页快照 |
| 行数 / 字节 | 1211 行 / 63 509 B（LF 归一化）/ 64 720 B（磁盘 CRLF） | 1 138 行 / 54 880 chars |
| SHA-256 | `a2303b02ca406d1b73ab4841f7fb4bb693562bff002ca45b3500e1238fe5265b`（含 CRLF） | `8a0f9db8bd53b11078c72909079666995d5aa26c4bac85c2342a19487769bc26` |
| git blob | `04f0bb8817d5375efe647ddda5fb19800ad0c9f1`（与 `docs/upstream-manifest.json:437` 的 upstream_blob_sha1 一致） | —（非 git 对象） |
| 教程页 HTML | — | `_docs/737_tutorial.html` 249 698 B，SHA-256 `0df3251067e2965a57e3ef82499494d2a97073921e974ac02ed68785dadec869` |

**核验说明**：`tutorials/tutorial_index.json` 记该文件 63 509 B，是 **LF 归一化**后的字节数（`git hash-object` 与 manifest 的 local_sha256 均可对上），不是索引写错。

---

## 2. 两套运行环境（实际 import 路径、包版本与依赖）

两套环境都是 **RCAIDE-LEADS 1.5.0**，但安装形态与依赖集合不同。

### 2.1 仓库版环境（repo env）

- 解释器：`D:\\Anaconda\\envs\\RCAIDE\\python.exe`，Python 3.11.17
- `import RCAIDE` 实际路径：`D:\\Anaconda\\envs\\RCAIDE\\Lib\\site-packages\\RCAIDE\\__init__.py`
- 包元数据：`rcaide_leads-1.5.0.dist-info` 存在（`RCAIDE.__version__ == '1.5.0'`）
- 工作目录：`D:/RCAIDE/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission`（脚本用 `__file__` 定位相对路径）
- 该环境同时装有 `torch 2.8.0+cu128`、`rcaide-gui 1.2.0`、`rcaide-cpacs 0.1.0`、`maml-opt 0.1.0`、`openvsp 3.36.0`、`pyqt6` 等 89 个发行版（工作站快照）
- 关键版本：numpy 2.4.6 / scipy 1.17.1 / pandas 2.2.3 / matplotlib 3.11.2 / vtk 9.3.1 / pyvista 0.49.1

### 2.2 官方版环境（official env，独立目录，不污染其他项目）

- 位置：`D:/RCAIDE/research/boeing737_official/env_off`（Python 3.11.15 venv，仅装 RCAIDE-LEADS wheel 及其依赖）
- wheel：`_wheel/rcaide_leads-1.5.0-py3-none-any.whl`，1 740 555 B，SHA-256 `817732f16279357693635851a69fe6472df3e26396c58dba44a1a5aa9aea6ff3`（与 PyPI digest 一致，PyPI JSON API 直连下载）
- `import RCAIDE` 实际路径：`D:/RCAIDE/research/boeing737_official/env_off/Lib/site-packages/RCAIDE/__init__.py`，版本 1.5.0
- 62 个发行版；numpy 2.4.6 / scipy 1.17.1 / **pandas 3.1.2** / matplotlib 3.11.2 / vtk 9.7.2 / pyvista 0.49.3 / shapely 2.2.0 / trimesh 5.2.2 / **lazy-importer 0.1.0（repo 侧没有）**
- 与 repo env 的差异 57 项（完整快照：`env_repo.json` 89 dists / `env_official.json` 62 dists，脚本 `_env_snapshot.py`）

### 2.3 运行前置条件（官方版）

官方脚本用 `os.path.join('Notebook')` 反推相对路径（:98-100），因此**必须**在 `run/VnV/Vehicles` 下运行，并把 4 个翼型文件 `transonic_wing_{root,inboard,outboard,tip}_section_airfoil.txt`（各 1 161 B，取自 `digital_hangar/Airfoils_and_Polars/`）放到 `run/VnV/Vehicles/Airfoils/`。否则 `import_airfoil_geometry.py:52` 抛 `FileNotFoundError: Airfoil file not in correct directory.`。仓库版则用 `__file__` 定位同级 `../Airfoils_and_Polars/`，无需挪动。

---

## 3. 两版脚本差异表

### 3.1 函数集合

| 函数 | repo 行号 | offi 行号 |
|---|---|---|
| main | 28 | —（无 main，脚本末尾直跑） |
| vehicle_setup | 52 | 23 |
| configs_setup | 734 | 657 |
| base_analysis | 877 | 753 |
| analyses_setup | 861 | 799 |
| mission_setup | 922 | 814 |
| missions_setup | 1175 | 1076 |
| plot_mission | 1186 | 1087 |

`vehicle_setup` 对比：**277 个键、111 处差异**（逐项见 `_b0diff.log`）。

### 3.2 顶层质量输入（`vehicle.mass_properties.*`）

| 键 | 仓库版 | 官方版 |
|---|---|---|
| max_takeoff | 79 000 kg | 79 015.8 kg |
| takeoff | 79 000 kg | 79 015.8 kg |
| operating_empty | 41 412 **lbs**（=18 784.17 kg） | 62 746.4 **kg** |
| max_fuel | 70 000 **lbs**（=31 751.47 kg） | 20 897.0 kg |
| max_zero_fuel | 62 732 kg | 62 732.0 kg |
| max_payload | 21 000 kg | **未设**（默认 0） |
| payload | 0.5·max_payload = 10 500 kg | **未设**（默认 0） |
| fuel | 0.5·max_fuel | **未设** |
| cargo | 无此键（前后货舱对象承载） | 10 000 kg |
| number_of_passengers | 166 | 170 |
| design_range | 3 500 nmi | 3 500 nmi |
| reference_area | 124.862 m² | 124.862 m² |
| CG | [[21.0, 0, 0]] | [[21, 0, 0]] |

**官方版输入自洽性硬伤**：OEW 62 746.4 + max_fuel 20 897.0 = **83 643.4 kg > MTOW 79 015.8 kg**，即满油必然超 MTOW，给定值本身不可能同时满足。

### 3.3 油箱 / 货舱建模（两版机制完全不同）

| 项 | 仓库版 | 官方版 |
|---|---|---|
| 燃油对象 | 3 个 `Integral_Tank`：inboard_tank（`segments_bounding_tank=['root','yehudi']`）、outboard_tank（`['yehudi','section_2']`），Jet_A | 1 个 `Fuel_Tank`（Jet_A1），无货舱对象 |
| 油箱几何 | 由所在翼段积分体积 | **从未设置 lengths/widths/heights**，且用扁平键 `internal_volume`（RCAIDE 1.5.0 不读该键）⇒ `volume_properties.net_volume = 0` |
| 货舱 | `aft_cargo_bay` 1 440 kg、`forward_cargo_bay` 1 850 kg | 无对象，载荷走 `mass_properties.cargo = 10 000 kg` |
| 官方版燃油设定 | — | :633 `fuel_tank.fuel.mass_properties.mass = max_takeoff − max_fuel = 58 118.8 kg`；:636 `fuel_tank.internal_volume = mass/density` |

⇒ 官方脚本的 58 118.8 kg 燃油在预处理阶段被 `compute_fuel_mass` 按 `net_volume(0) × density` 覆盖为 **0**。这是「Fuel Weight −0.00」的直接原因（详见 B1 报告）。

### 3.4 任务剖面（各 11 个飞行段，但定义完全不同）

**仓库版（11 段）**：Takeoff_Ground_Run（0→167 kt）→ Takeoff_Climb（0→35 ft，167→175 kt，250 fpm）→ Inital_Climb（→1 000 ft，200 kt，1 800 fpm）→ Climb_to_Cruise_1（→8 000 ft，300 kt，1 700 fpm）→ Climb_to_Cruise_4（→36 000 ft，450 kt，280 fpm）→ cruise（36 000 ft，450 kt，**distance 7 370 km**）→ descent_1（→10 000 ft，350 kt，1 850 fpm）→ approach（→2 000 ft，200 kt，650 fpm）→ final_approach（→50 ft，150 kt，600 fpm）→ level_off_touchdown（→0 ft，150 kt，300 fpm）→ Landing（160→10 kt，μ=0.4，elapsed_time 初值 30 s）

**官方版（11 段）**：Takeoff（10 kt→125 m/s，μ=0.04）→ climb_1（0→3 km，125 m/s，6 m/s）→ climb_2（→8 km，190 m/s，6 m/s）→ climb_3（→10.5 km，226 m/s，3 m/s）→ cruise（10.668 km，230.412 m/s，**distance 1 000 nmi = 1 852 km**）→ descent_1..5（→8/6/4/2/0 km，220/195/170/150/145 m/s，4.5/5/5/5/3 m/s）→ Landing（145 m/s→10 kt，μ=0.4，elapsed_time 初值 30 s）

⇒ 巡航距离相差 **3.98 倍**（7 370 km vs 1 852 km），高度定义（英尺 vs 米）、速度定义（kt 恒定 vs m/s 恒定）、爬降速率单位（fpm vs m/s）都不同。**两版结果不可直接互相验证**，只能各自做内部一致性校核。

### 3.5 构型（configs）

- repo：9 个 —— `base, idle, cruise, descent, takeoff, cutback, landing, short_field_takeoff, reverse_thrust`
- offi：7 个 —— `base, cruise, takeoff, cutback, landing, short_field_takeoff, reverse_thrust`
- 操纵面偏角（rad，实测）：base/cruise slat 0 flap 0；takeoff slat 0.4363(25°) flap 0.3491(20°)；cutback 0.3491/0.3491；landing 0.4363/0.5236(30°)；short_field_takeoff 0.4363/0.3491；reverse_thrust 0.4363/0.5236
- ★ **两版的 `reverse_thrust` 构型都只设襟翼/起落架，从未把 `networks.fuel.reverse_thrust` 置 True**（7 个 config 与 `vehicle.networks.fuel` 实测全为 False）⇒ Landing 段发动机全程正推力。

### 3.6 base_analysis（唯一代码级分析设置差异）

- repo（:877-917）：裸 `Geometry.Geometry()` + `Weights.Conventional_Transport()` + `Aerodynamics.Vortex_Lattice_Method()` + `Energy.Energy()` + `Planets.Earth()` + `Atmospheric.US_Standard_1976()`
- offi（:753-798）：geometry 多 `overwrite_reference = True`、`update_wing_properties = True`；weights 多 `aircraft_type = "Transport"`
- **两版都没有显式设置** `overwrite_operating_empty_weight` / `update_fuel_mass` / `update_takeoff_weight`，全部走 RCAIDE 1.5.0 默认值（True / True / 无此开关）

### 3.7 其它 vehicle_setup 差异（择要）

- repo 独有：`combustor.fuel_data`/`air_data`/`air_mass_flow_rate_take_off=40`/`fuel_to_air_ratio_take_off=0.025`/`turbine_inlet_temperature=1600`；独立 `rudder` 对象；`cabin.origin`；前后货舱；进出油箱
- offi 独有：`fuel_tank` 全套；`main_gear.tire_diameter=1.12 m / units=2`、`nose_gear.strut_length=1.3 m / tire_diameter=0.6858 m / units=1`（repo 用英制 rim/tire 尺寸）；`nacelle.diameter=2.05 / tag=nacelle_1`；`fuselage.areas.front_projected=12.57`
- 发动机设计点两版相同：length 2.71 m / bypass_ratio 5.4 / design_altitude 35 000 ft / design_mach 0.78 / design_thrust 35 000 N
- **极曲线文件两版都不读**：repo 的 `polar_file_path` 定义在 :60 但全文件仅出现 1 次（定义后未使用）；offi 连定义都没有

---

## 4. 两套运行结果

### 4.1 总量

| 指标 | 仓库版 | 官方版 |
|---|---|---|
| evaluate wall | 146.07 s（另一次 303.35 s） | 678.955 s（另一次 238.59 s） |
| 段数 | 11/11 | 11/11 |
| 起始质量 | 79 000.00 kg | 79 015.80 kg |
| 落地质量 | 47 706.11 kg | 65 882.40 kg |
| 总耗油 | **31 293.89 kg** | **13 133.40 kg** |
| 总航程 | **9 088.35 km**（含地面滑跑） | **2 931.49 km** |
| 总时长 | 40 752.66 s | 15 791.59 s |
| 质量链闭合 | 0.0 kg | 0.0 kg |
| 收敛警告 | **Landing 段报 did not converge** | **无任何警告** |

### 4.2 逐段（dt / 距离 / 耗油 / 段末质量）

**仓库版**

| 段 | dt (s) | dist (km) | fuel (kg) | mass_end (kg) |
|---|---|---|---|---|
| Takeoff_Ground_Run | 35.2 | 1.65 | 116.3 | 78 883.67 |
| Takeoff_Climb | 8.4 | 0.74 | 14.5 | 78 869.16 |
| Inital_Climb | 33.3 | 3.42 | 76.1 | 78 793.10 |
| Climb_to_Cruise_1 | 247.1 | 31.70 | 826.4 | 77 966.68 |
| Climb_to_Cruise_4 | **6 000.0** | 1 388.97 | 7 234.1 | 70 732.58 |
| cruise | 31 835.9 | 7 370.00 | 21 315.5 | 49 417.07 |
| descent_1 | 843.2 | 151.62 | 71.0 | 49 346.11 |
| approach | 738.5 | 75.94 | 760.1 | 48 586.03 |
| final_approach | 195.0 | 15.04 | 78.4 | 48 507.63 |
| level_off_touchdown | 10.0 | 0.77 | 5.9 | 48 501.75 |
| Landing | **806.1** | **48.50** | 795.6 | 47 706.11 |

**官方版**

| 段 | dt (s) | dist (km) | fuel (kg) | mass_end (kg) |
|---|---|---|---|---|
| Takeoff | 56.27 | 4.03 | 162.54 | 78 853.26 |
| climb_1 | 500.00 | 62.43 | 888.87 | 77 964.39 |
| climb_2 | 833.33 | 158.25 | 999.58 | 76 964.81 |
| climb_3 | 833.33 | 188.32 | 742.27 | 76 222.54 |
| cruise | 8 037.78 | 1 852.00 | 5 569.44 | 70 653.10 |
| descent_1 | 555.56 | 122.20 | 227.44 | 70 425.66 |
| descent_2 | 400.00 | 77.97 | 133.94 | 70 291.72 |
| descent_3 | 400.00 | 67.97 | 124.16 | 70 167.57 |
| descent_4 | 400.00 | 59.97 | 127.74 | 70 039.83 |
| descent_5 | 666.67 | 96.65 | 1 476.05 | 68 563.78 |
| Landing | **3 108.66** | **241.71** | **2 681.38** | 65 882.40 |

注：仓库版 `Climb_to_Cruise_4` 的 dt 恰为 6 000.0 s、官方版各爬升/下降段 dt 恰为整数（500/833.33/400/666.67 s），说明这些段由**给定的高度差 ÷ 恒定爬降率**直接定死时长，不是求解出来的。

### 4.3 官方版 Weights 报告（与 notebook 自带输出逐字一致）

```
结构 16982.66（Wings 4716.85 / Empennage 1505.78 / Fuselage 7304.87 / Landing Gear 2898.92 / Nacelle 556.24）
推进 6457.68（Engines 4985.40 / Thrust Reversers 932.27 / Misc 235.52 / Fuel System 304.50）
系统 11904.90（Furnishings 7366.42 / Electrical 914.28 / Avionics 818.84 / Control 818.10 / Air Conditioner 791.88 / Hydraulics 480.05 / Apu 470.21 / Instruments 245.11）
载荷 17349.91（Passengers 15036.59 / Baggage 2313.32 / Cargo 0）
运营项 2492.80
OEW 37838.04 / Payload 17349.91 / Fuel −0.00 / Takeoff 79015.80 / ZFW 55187.95 / MTOW 79015.80
```
输出前一行打印 `Warning: Computed payload weight is greater than maximum payload weight`。

### 4.4 仓库版 Weights 报告

```
结构 16484.81（Wings 4872.39 / Empennage 1321.71 / Fuselage 7354.91 / Landing Gear 2502.35 / Nacelle 433.44）
推进 6451.31（Engines 4963.31 / Thrust Reversers 928.14 / Misc 171.75 / Fuel System 388.12）
系统 11197.34（Furnishings 6681.52 / …）
载荷 10500.00（Passengers 14682.79 / Baggage 2258.89 / Cargo 0）
OEW 36385.55 / Payload 10500.00 / Fuel 17646.08 / Takeoff 79000.00 / ZFW 46885.55 / MTOW 79000.00
```
运行结束打印 `Segment did not converge. Segment Tag: Landing / The iteration is not making good progress…`，`evaluated 303.3`。

---

## 5. B0 的关键结论（官方版也没有通过物理验收）

1. **官网版自带输出就承认质量不闭合**：Fuel −0.00（燃油被清零）、Payload 17 349.91 超过 max_payload（默认 0）并触发警告、ZFW 55 187.95 与给定 max_zero_fuel 62 732 不一致。所以「官方 notebook 输出」本身不能当作合格基准。
2. **官网版 Landing 同样病态**：3 108.66 s、241.71 km 滑跑，速度 145→5.14 m/s 中间在 78–84 m/s 反复震荡（12 次变号）；理论减速时间（μ=0.4，仅摩擦）16.5 s、理论滑跑 536 m ⇒ 实际是理论的 **188 倍时间、450 倍距离**。而它**没有任何不收敛警告**，因为所有写进方程的残差都满足到机器精度（11 段 `max|res_force_x| ≤ 6.9e−7`，Landing `res_final_velocity_error = 0.0`）。**不报不收敛 ≠ 物理验收通过**。
3. **官网 notebook 的 `11/11 segs [00:04]` 不可复现**：本机同一脚本独立整跑两次，evaluate 分别 **238.59 s** 与 **678.955 s**（分段计时：vehicle_setup 0.009 / configs_setup 0.167 / analyses_setup 0.002 / mission_setup 0.009 / missions_setup 0.0 / evaluate 238.59 s）。notebook 的 4 s 是作者机器缓存输出，不能作为性能基准，也不能据此推断模型轻量。
4. **两版不能互相验证**：巡航距离 7 370 km vs 1 852 km（3.98×）、高度单位 ft vs m、速度 kt vs m/s、质量输入体系不同、油箱建模机制不同。任何「仓库版与官网版数字不一致」都不构成 bug 证据，只能各自做内部一致性校核。
5. **两版共同的可疑点**：`reverse_thrust` 构型从不启用反推；Landing 的 `elapsed_time` 是自由未知量（初值 30 s）；15 个内部速度点仅受首末两点约束。这些是 B2 深挖的对象。

---

## 6. 产物清单

| 文件 | 说明 |
|---|---|
| `Boeing_737_800_official.py` | 从官网教程页抽取的官方脚本（54 880 chars） |
| `_docs/737_tutorial.html` | 官网教程页原文（249 698 B） |
| `_docs/737_tutorial_code.txt` | 12 个 notebook 代码块（BLOCK 1..19） |
| `official_results.pkl` | 官方版第一次整跑结果（4 936 243 B） |
| `official_segments.json` | 官方版 11 段逐点数据 + totals（50 613 B） |
| `b0_timing.json` | 官方版分段计时（evaluate 238.59 s） |
| `b0_diff.py` / `_b0diff.log` | vehicle_setup 111 处差异 |
| `b0_focus.py` / `_b0focus.log` | 顶层质量输入 / 任务段参数 / base_analysis 逐项对照 |
| `b0_funcmap.json` | 两版函数行号映射 |
| `env_repo.json` / `env_official.json` | 两套环境依赖快照（89 / 62 dists） |
| `_run_official.log` | 官方版完整运行日志（93 行） |
| `run/VnV/Vehicles/` | 官方版运行目录（含 Airfoils/） |

## 7. 复跑命令

仓库版：
```bash
cd D:/RCAIDE/tutorials/Simulation_Turbofan_Transonic_Aircraft_5000nmi_Mission
MPLBACKEND=Agg D:/Anaconda/envs/RCAIDE/python.exe Boeing_737_800.py
```

官方版：
```bash
cd /d/RCAIDE/research/boeing737_official/run/VnV/Vehicles
MPLBACKEND=Agg MPLCONFIGDIR="D:/RCAIDE/research/fsaf_reproduction/_mplcfg" PYTHONIOENCODING=utf-8 \
  ../../../env_off/Scripts/python.exe ../../../Boeing_737_800_official.py
```
