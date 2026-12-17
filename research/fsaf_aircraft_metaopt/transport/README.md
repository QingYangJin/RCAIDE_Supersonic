# #27 可变尺度双发运输机与 TC-FSAF

开发版本 transport-tutorial-v0.1。保留 #26 原目录和数据。以仓库内 737-800 教程建立统一的常规翼身尾双发模型。仅输入任务四元组，不提供机型或任务 ID。大尺寸用于研究尺度变化，尚未校准为 777 或 747。

## 已完成的开发验证

详见 [逐次记录](validation/development.json) 与 [CPU 测试输出](validation/cpu-tests.txt)。代码提交 07880c9，基于 #26 的 86446e0。使用 Python 3.12.16、RCAIDE LEADS 1.5.0、PyTorch 2.8.0 CPU。环境可见 1 个 CPU、9.7 GiB 内存，启动前约 8.2 GiB 可用。每个命令一个进程，BLAS 单线程。两个开发探针有短暂重叠，未启动并行采样队列。耗时仅作参考。

|算例|Ma / km / kg / m|起飞质量 t|翼展 m|总空中 km|最大油门|结果|
|---|---|---:|---:|---:|---:|---|
|教程 T01，原 g2|0.755 / 550 / 17000 / 10668|73.41|34.32|未留存|1.0694|不可行，诊断耗油 5063.59 kg|
|首轮 1|0.755 / 550 / 17000 / 10668|58.98|30.64|1107.65|1.167|油门超限|
|首轮 2|0.78 / 3200 / 34000 / 10500|118.74|43.47|3749.26|1.119|油门超限|
|首轮 3|0.82 / 6500 / 55000 / 11000|222.34|59.48|7089.87|1.090|油门超限|
|demo|0.71 / 900 / 18000 / 8800|64.15|31.95|1340.89|0.976|耗油 5142.89 kg|
|large|0.78 / 6500 / 55000 / 9650|249.86|70.81|6994.72|0.899|耗油 71023.91 kg|

共 6 个开发请求，10 次真实七段 Mission、300 次 VLM、零缓存命中。教程基线 38.49 s，三个首轮仅检查几何及单次 Mission，未记录单独总耗时，无可用目标。demo 与 large 分别耗时 102.02 s 和 97.33 s，各迭代 3 次，各 90 次 VLM。末次储备余量为 2.00 和 1.86 kg，指超出已计入储备量的部分。两个任务分别选用了 0.39、0.40 推重比，后者面载荷为 460 kg/m²。任务和设计均有变化，无法由此判断优化收益。无正式航空训练、算法排名或封存测试。

## 复现

从仓库根目录进入 research/fsaf_aircraft_metaopt/transport。建议独立 Python 环境，依赖见 requirements-dev.txt。初次运行 design.py 将生成 4128 行的本地关联表 source_jobs.csv，同时重建三个已提交的基础表。verify_receipt.py 对照提交时的指纹复核。运行以下命令不会启动 Mission。

~~~bash
python design.py
python check_profiles.py
python test_transport.py
python verify_receipt.py
python regress.py
python collect.py --folder runs/source --job S4_01_X000
python meta.py --model tc
~~~

下列为单次真实开发验证。Linux 无头环境设置 MPLBACKEND=Agg。每个命令独立运行，避免 g2 进程级 VLM 钩子污染。结果目录按版本及环境签名隔离，已有同名输出拒绝覆盖。复测请改用新目录。首次结果中的 demo 与三次首轮通过直接调用 evaluate / solve 获取，下列入口使用相同参数。

~~~bash
python collect.py --folder runs/dev --baseline --execute
python collect.py --folder runs/dev --anchor 1 --first-only --execute
python collect.py --folder runs/dev --anchor 2 --first-only --execute
python collect.py --folder runs/dev --anchor 3 --first-only --execute
python collect.py --folder runs/dev --demo --execute
python collect.py --folder runs/dev --large --execute
~~~

工作机原环境用 python regress.py --execute 复核 T01，支持 --src 和 --airfoils 显式指定本地官方文件。输出独立写入 runs/official。验收条件为 g2 文件与翼型指纹一致、可行、七段、30 次 VLM、油耗 4161.444669708770 kg 误差小于 1e-5 kg。开发记录（validation/development.json）对应的离线环境缺少官方本地模型，教程回放未达到该值；2026-12-17 工作机复跑 `python regress.py --execute --folder runs/official` 通过（wing_tank 指纹、七段 tag、30 VLM、4161.444669708755 kg，偏差 <1e-5 kg），官方模型为 research/boeing737_official/Boeing_737_800_official.py，翼型取自同目录 run/VnV/Vehicles/Airfoils。

## 任务和设计

- [任务表](tables/tasks.csv) 的输入顺序为巡航 Ma、巡航距离 km、商载 kg、巡航高度 m。主域为 [0.60,0.85] × [350,6500] × [7000,55000] × [8000,13000]。外域下探 Ma 0.50、上探 16500 m。
- 32 源任务、8 开发、8 域内测试、8 域外测试（4 低速、4 高空）。64 个全域分层 LHS 探针和 10 个边界探针独立于上述划分。七段运动学积分覆盖 130 条剖面，最大距离差小于 0.001 m。样本总空中航程为 687.51–7502.77 km，起点 0 m，终点 1500 m，不含滑行、起降和备降。三爬升、定高定马赫巡航、三下降各 16 个控制点。第二高度取 min(8000,0.8H)，避免 H=8000 m 时零时长。运动学检查不证明动力可行。
- [设计变量](tables/variables.csv) 经 sizing.decode 从单位立方体线性映射。[共享设计](tables/wings.csv) 使用相同分位，96 fit、32 holdout，另加 X000。共 3072 个源训练坐标、1024 个留出坐标、32 个基准坐标。仅有坐标，无燃油标签。
- 主翼面积为起飞质量除以质量面载荷，翼展为面积与展弦比乘积的平方根。半翼站位 0、x8、0.963、1，三个相邻弦长比累乘。按分段梯形面积反解根弦，积分弦长平方得到 MAC。总静推力为 x15 × 起飞质量 × 9.80665 N，单发取半。发动机按相同循环重新设计并核对静推力，短舱线尺寸随静推力比平方根变化。
- 装载容积先验为 70 + 商载/100 m³，按 56% 可用圆柱体积和 x16 长细比确定直径与长度。平尾容积系数为 x17，力臂暂取 0.46 倍机长。垂尾容积系数 0.083，力臂取 0.41 倍机长。空重由机翼、机身、尾翼、动力、起落架、系统及内饰七项经验幂律构成。系数见 sizing.components，尚未用真实机队标定。
- 内层求起飞质量等于空重、商载及起始燃油之和。初值估算仅用于启动。外层最多 7 次，按真实七段质量差、max(1500 kg, 5% 航段耗油) 研究储备和割线法更新燃油。仅接受非负且不超过 max(5 kg, 0.1% 耗油) 的储备余量。检查油箱、油门、推力、失速比 1.30、航程、质量及段收敛。未闭合或数值错误为 ERROR。物理不可行无目标值。每次迭代单独计费。
- 大尺度方案的平尾和垂尾分别为 187.88 和 148.61 m²，单发静推力 490.06 kN。油箱富余约 86.44 t。优先检查力臂、舱容、结构尺度及翼内油箱折减。当前使用装载容积近似，未做客舱布置、独立 MTOW/MZFW 结构限值、原生重心与配平、起降场长、单发失效和发动机可获得性校核。质量字段仅用于传递迭代状态。当前可行性限于已实现的约束。

## 学习链路与后续执行

policy.py 保留无任务编码的 Aero-FSAF 分支。TC 将四维任务按主域归一化，不截断外推值，4→32→32→8 的 SiLU 编码器为五个粒子共享。优势分支输入四个 GP 状态与八个潜变量，价值分支取 incumbent、预算进度及八个潜变量。每个粒子分别打分，平均 Q 选点。使用 Double DQN 目标、RBF 核 TD-SVGD 和 Chaser 元目标。实现为开发版本，尚未核对上游训练的数值等价性。

meta.py 只读匹配版本和指纹的 source/fit 完整批次。每次按同一随机种子配对，32 初始、16 支持、16 查询，候选无放回。GP 基于已观测可行点，初始可行点不足两个时显式报错。不可行仍计费，奖励 −0.1。episode 的 adapted=False 可在同一前缀下冻结参数，训练查询默认使用适应后的粒子。五粒子基础权重向 TC 扩展时补零以保持初始 Q 值。工作机已验证真实 theta_710 载入：文件 `research/fsaf_reproduction/checkpoints/iter_0710/theta_710`，sha256 `2179ae9337fefb6ad620287f95c4ed61f135f00ac7f6998e7779d57c0cafebf0`，float32 形状 (5, 243202)，`initialize_710` 要求完整 sha256/dtype/shape；`Ensemble(0)` 展开到 243202 参数后与原始权重逐位相等，`Ensemble(8)` 展开后与 base 前向差 0.0，外推任务输入保持有限不截断。所有合成测试仍使用临时数据；真实权重只读。

后续优先完成工作机基线复核与尺度标定。小批探针可用 collect.py --folder runs/probe --probe W01 --execute。工作机先记录单进程 RSS、CPU 和吞吐，保留 max(4 GiB, 20% 内存) 后再决定并发。正式源数据采集时每条使用独立 job_id，失败单独追溯。用 diagnose.py 统计共有可行点、秩相关和前 10% 重合度，检查目标退化。待形成可靠源数据，再使用 meta.py 的 --source、--batches、--model、--theta710 或 --scratch、--output 和 --execute。离线有限池结论与连续优化实测分开报告。

## 第二轮工作机复核与诊断（2026-12-17）

以下记录不改变上方首轮快照 `validation/development.json`（它用于复现 d845725 当时的环境）。所有运行使用 `/D:/Anaconda/envs/RCAIDE/python.exe`（Python 3.11.17、RCAIDE LEADS 1.5.0、torch 2.8.0+cpu、numpy 2.4.6、scipy 1.17.1），每个进程 BLAS 单线程，未并行采样；输入表未变。

- **#26 基线复核 PASS**：`python regress.py --execute --folder runs/official2` → 官方 737-800 模型、g2.3.0 + wing_tank 指纹一致、七段 tag 齐全、VLM 30、`4161.444669708755 kg`（与 4161.444669708770 差 2e-11 kg），1 次 Mission。位于 `runs/official2/replay.json`、`validation/p3_official_replay.json`。
- **离线验证**：`python test_transport.py` → 13 项全部通过（新增真实 theta_710 载入、动作一致性/扰动/外推连续性测试）；`python contracts.py` → 56 任务/64 探针/10 边界、130 剖面最大误差 1.4e-11 km、最小时长远大于 0；`python verify_receipt.py` → 首轮 10 Mission/300 VLM 账目复核通过。日志 `validation/cpu-tests-p3.txt`、`validation/dataset_contract.json`。
- **三尺度真实七段开发校核（当前模型，x15=0.40，x1 翼载）**：`validation/p3_anchors.json`，三例均七段收敛并燃油闭合（每例 3 次 Mission / 90 VLM / 约 61–64 s）：

|锚点|Ma / km / kg / m|x1 kg/m²|x15|起飞 kg|翼展 m|面积 m²|OEW kg|单发静推力 kN|平尾 m²|垂尾 m²|耗油 kg|峰值油门|失速比|油箱容量 kg|油箱裕量 kg|
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|A1 窄体量级|0.755/550/17000/10668|500|0.40|62145.6|33.87|124.29|39441.1|121.89|28.22|22.32|4202.52|0.9810|2.54|17624.9|11920.4|
|A2 中间量级|0.78/3200/34000/10500|580|0.40|120908.2|43.86|208.46|65213.9|237.14|51.27|40.56|20192.36|0.9778|2.26|38283.1|16588.8|
|A3 宽体量级|0.82/6500/55000/11000|460|0.40|245357.7|70.17|533.39|118758.4|481.23|182.82|144.61|68187.93|0.9150|2.99|156685.4|85086.1|

- 规律与偏差：随任务尺度增大，起飞质量、翼展、面积、OEW、单发静推力、尾翼面积、耗油、油箱容量均单调上升；推重比统一取 0.40 时三例均在油门与失速约束内闭合。OEW 中翼重扣掉机身/尾翼/推进/系统/内饰分项之和为 39441、65214、118758 kg；A3 的平尾/垂尾面积与单发推力落在宽体量级附近但本模型是同一经验律外推，不是 777/747 校正式复现，不能宣称与真机偏差已标定。
- 首轮失败保留（不删）：`runs/p3_anchors40/anchors40.json` 中 anchor 1 使用 x15=0.41 被 `validate()` 拒绝（17D 上界 0.40，属契约拒绝而非求解失败）；`runs/p3_anchors40c/anchors_c.json` 中 x1=580、x15=0.40 时 A1 油门 1.0174 超限；`runs/p3_probe_hi/` 中 x1=580 时 A1 油门 1.0190。三例均为 `outcome=SOLVED` 但 `feasible=false` 的明确约束失败，证明油门约束按设计生效。A1 合法可达配置改为 x1=500 kg/m²（结果见上表）。
- 迭代记账：`evaluate.py` 现在写每请求账本 `baseline.jsonl.transport.jsonl`（request_id、model_version、charge/billable、outcome、termination、failure_codes、逐迭代 Mission/VLM/wall_s/裕度），每迭代 `mission_calls=1`、`vlm_calls=30`；`tank_margin_kg` 纳入不可行判定，`tank_ok` 与 VLM 异常给出明确 code。`runs/` 为本地证据（被 .gitignore 忽略），摘录见 `validation/p3_*.json`。
- 限制（未做）：未标定 777/747 实机重量与阻力；无独立 MTOW/MZFW 适航限值（当前按 design mass 闭环自检）；未做原生重心/配平、起降场长、单发失效、发动机可获得性；装载容积为先验经验律而非客舱布置；LHS 只生成设计坐标，无源域真值标签，未做航空元训练；无全量生产训练、无封存测试、无算法排名。

## P4（#28）阶段记录：v0.2 校准与 4a 探针（2026-12-17）

**模型升级 `transport-tutorial-v0.2`**（`sizing.MODEL`；新增 `calibration.py`，`collect.metadata` 哈希纳入 `calibration.py`）：
- 校准依据：同条件（T01 固定质量 73.413 t/几何/推力 35 kN）对比官方与教程模型，官方峰值油门 0.8955、油耗 4161.44 kg；教程基线峰值油门 1.0694（climb_2）、诊断耗油 5063.59 kg，失效来自发动机循环：教程 TIT=1600 K、短舱直径 1.6 m；官方 TIT=1500 K、短舱直径 2.05 m、设计静推力 134.45 kN（教程 133.85 kN）。
- 在 A1 锚点（x1=580、x15=0.40）单独改 TIT 1500 K：峰值油门 1.0174→0.8691，可行；只改短舱 2.05 m 仍 1.0189 超限；TIT1500+短舱205 为 0.8707 可行。故 v0.2 采用官方循环参数 TIT=1500 K、短舱直径 2.05 m（同步按直径线性缩放湿面积），先后经 `design_turbofan` 刷新静推力再做推力缩放，闭合容差 0.1%。
- 独立结构限值（`calibration.structural_limits`）：以 737-800 公开值 MTOW 79,016 kg、MZFW 62,731 kg @ 127.56 m² 为锚点，按翼面积^1.25 缩放（研究假设，非适航取证）；`backend.solve` 用它设置 FROZEN，`evaluate` 将 `MTOW_EXCEEDED`/`MZFW_EXCEEDED` 纳入不可行判定，不再把设计质量自身当作限值。
- `backend.solve` 新增：机身实际长度回读并与设计值比对（容差 0.05 m）；`actual_geometry` 记录实际 fuselage/span/MAC/面积/AR/平尾/垂尾；`calibration` 独立文件承载常量。
- 失败差异核实：工作区记录中不存在 x15=0.418 的运行；实际为 `x15=0.41` 被 17D 上界 0.40 拒绝（`runs/p3_anchors40/anchors40.json`，0 次 Mission，契约拒绝）与 `x15=0.40` 时油门 1.0174（`runs/p3_anchors40c/anchors_c.json`，3 次 Mission、SOLVED 但 feasible=false）。P3 进度回执的“0.418”系笔误，此处更正。
- 17 维边界与 4 维任务范围未改，未提高推重比上限 0.40；4a 的预测下 X007 只有 6/8 可行，S4_06/S4_07 全不可行，说明当前经验律的可行域窄，需继续校准（未擅自删任务）。

**4a 探针（`p4_probe.py --fit 8`，72 唯一请求，S4_01..08 × X000..X008）**，结果见 `validation/p4_probe_audit_v02.json`：
- 72/72 记录完整、0 missing、0 invalid/数值错误；72 唯一请求；225 次 Mission、6750 次 VLM（30/几何）。
- 8/72 可行（11.1%）：S4_01-X000、S4_05-X000、S4_01/02/03/04/05/08-X007；其余 64 不可行。失败码计数（可重叠）：throttle_margin 63、MTOW_EXCEEDED 28、MZFW_EXCEEDED 26、tank_margin_kg 16。
- 按任务：S4_06 0/9、S4_07 0/9 全不可行；按设计：X001–X006、X008 均 0/8，X007 6/8，X000 2/8。共同可行 fit 设计 = 0 → 按 p4_probe 的规则不输出秩相关/top-10% 重合度；28 个任务对的 common_feasible 为 0 或 1。
- 结论：4a 未通过；未启动 8×96 正式采集、未启动航空 TC 训练（无真实源域数据，p4_train aircraft 模式会拒绝）。
- 吞吐测量（工作机 32 逻辑核/31 GiB，可用 ≈19 GiB；单进程 BLAS=1）：workers=1 单作业 63.6 s；workers=4 完成 4 作业用 113.0 s（≈28.3 s/作业）；workers=8 完成 8 作业用 181.7 s（≈22.7 s/作业）；workers=8 后续 59 作业 1043 s（≈17.7 s/作业）。workers=8 时 Python 进程总 WS 中位数 5.2 GiB、峰值 6.4 GiB、单进程峰值 0.96 GiB，最低可用内存 12.69 GiB（> max(4 GiB, 20% RAM)=6.2 GiB），满足保留要求。

### 补充：4a 全不可行任务边界诊断（v0.2，2026-12-17 17:05–17:10）

`validation/p4_boundary_diag_v02.json`（10 例，每例均独立 `evaluate` 请求，2–4 次 Mission）：
- **S4_06**（Ma 0.845/4536 km/41.95 t/12250 m）：`x1=500, x15=0.40` 可行，耗油 29299.06 kg，峰值油门 0.9862，4 Mission/120 VLM/145.6 s，MTOW 裕量 83,956 kg、MZFW 裕量 65,685 kg、油箱裕量 38,049 kg；`x1=460, x15=0.40` 可行，耗油 30010.92 kg，油门 0.9842；`x1=580, x15=0.40` 不可行，油门 1.0290（throttle_margin）。
- **S4_07**（Ma 0.737/3792 km/44.88 t/12428 m）：只有 `x1=400, x15=0.40` 可行，耗油 27697.66 kg，油门 0.9851（120 VLM）；`x1=420/430/440/460/500/580, x15=0.40` 均不可行（throttle_margin，1.03–1.12）。
- 结论：S4_06/S4_07 并非绝对不可行，而是 4a 的 8 个共享设计未覆盖“高推重比+低翼载”的可行角；按规则不删除任务、不改 17D 边界/上限，需在下一版设计覆盖或模型标定中解决。

### 补充：设计覆盖扩展记录（runs/source，非正式训练数据）

- 4a 后为诊断设计覆盖，在 `runs/source` 追加测了 X009–X018（73 条，与 4a 的 72 条同指纹共 145 条记录）；其中 X012 在 S4_05 可行（耗油 40927.8 kg，油门 0.988）。该批在完成到 145 条时主动停止（未到 768，未作为训练数据提交；runs/ 不纳入 git 与正式报告）。
- 当前仅 4a 探针记录 (`runs/p4_probe`) 与边界诊断作为验证证据提交；8×96 正式采集与航空 TC 训练仍未启动，等待模型/覆盖修正达到 4a 门禁。

### 补充：v0.2 三尺度锚点复核（x15=0.40，`validation/p4_anchors_v02.json`）

|锚点|x1|x15|结果|耗油 kg|峰值油门|距 MTOW/限值|距 MZFW/限值|墙钟 s|Mission/VLM|
|---|---:|---:|---|---:|---:|---|---|---:|---|
|A1（T01）|500|0.40|可行|3481.71|0.8334|—|—|64.9|3 / 90|
|A2（0.78/3200/34000/10500）|580|0.40|可行|17210.63|0.8460|—|—|63.5|3 / 90|
|A3（0.82/6500/55000/11000）|460|0.40|可行|56789.66|0.8340|—|—|82.6|4 / 120|

v0.2 校准后三尺度在 x15=0.40 下均可行，峰值油门 0.83–0.85，较 v0.1 的 0.915–0.981 有更好裕度；但 4a 中 LHS 抽到的 x15 多数偏低（中位 0.28–0.34），因此仍多数超油门。

### 补充：设计覆盖扩展诊断（v0.2，`validation/p4_coverage_diag_v02.json` / `p4_coverage_pairs_v02.json`）

- 4a 门禁未过后的诊断，不替代 4a。规则（预注册、只用设计变量，不看结果）：在 96 个 fit 设计中取 `x1<=520 kg/m²` 并选 `x15` 最高的 8 个：X068、X022、X036、X093、X018、X007、X051、X048。与 8 个源任务做全交叉（64 作业，独立目录 `runs/p4_coverage`）。
- 运行：`p4_probe_runner.py --folder runs/p4_coverage --jobs-file ... --workers 8`。首批 64 作业中 2 个（S4_04_X007、S4_08_X007）因多个 worker 并发首次创建 `run.json` 的竞争在 0.7 s 退出（rc=1，无记录）；已修复 `p4_probe_runner.py`（启动前用 `collect.metadata()` 预写一次 run.json）并重跑 2 作业成功。最终 64/64 记录完整，无 duplicate/missing。
- 真实计数：64 请求（均为 v0.2，新目录，无缓存命中），207 次 Mission，6210 次 VLM（30/几何），账本 64 行 request_id 唯一。
- 结果：**39/64 可行（60.9%）**，25 条失败全部为 `throttle_margin`（不再出现结构/油箱失败）。按任务可行数：S4_01 7、S4_02 7、S4_03 6、S4_04 4、S4_05 8、S4_06 1、S4_07 **0**、S4_08 6。按设计：X022 7/8、X007 6、X068 6、X093 6、X036 5、X051 5、X048 3、X018 1、X018 仅 S4_05 可行。
- 与 4a 对照：同一 v0.2 模型指纹下，可行率从 8/72（11.1%）升至 39/64（60.9%），说明 4a 主要卡在“8 个固定 fit 设计未覆盖高 x15+低 x1 区域”，不是物理上多数设计不可行。
- 共同可行：8 个任务共同可行设计为 X022 1 个（<10），任务对 common_feasible 0–7，均不足 10 → 按规则仍不报告秩相关/top-10% 重合度；覆盖矩阵只作诊断，不是 4a 的替代或正式源域。
- 全不可行的 S4_07：唯一可行边界在 `x1=400, x15=0.40`（边界值，不在 fit 设计里）；在 96 fit 中 x1 最低的 X065（x15=0.238）未测但按 v0.2 规律预计动力不足；说明 S4_07 当前需要更高推重比/更低翼载（超出现有 fit 设计覆盖），在不提高 x15 上限、不改边界的约束下，需靠 v0.3 模型标定或在设计覆盖设计上进一步研究，不能删任务。
- 结论：v0.2 + 覆盖诊断显示“模型可行域在 x15 高、x1 低一侧”，当前 4a 门禁仍未通过；未启动 8×96 正式采集与航空 TC 训练。

### 补充：首批 8×96 源域真实采集与训练阻塞（v0.2，2026-12-17 18:00–20:45）

- 4a 门禁（固定 X001–X008）8/72 未过；设计覆盖诊断显示同一 v0.2 下换覆盖设计 39/64 可行、且无结构/油箱失败 → 判为覆盖问题，继续按 #28 完成首批源域：`p4_probe_runner.py --folder runs/source --jobs-file ... --workers 8`，同指纹记录（4a 与覆盖）去重复用，其余 648 新采（总 776 = 768 fit + 8 参考；576 作业 9631.1 s，≈16.7 s/作业，w8）。
- 完整审计：**776/776 记录、missing 0、invalid 0**；2405 次真实 Mission、72150 次 VLM（30/几何）、0 缓存命中；全 776 请求 v0.2；账本 785 行与记录 request_id 一一对应、全局唯一。
- 可行率：全局 71/776（9.15%）；fit 69/768（8.98%）；失败码：throttle_margin 684、MTOW 336、MZFW 297、tank 229（可重叠）。逐任务 fit 可行：S4_01 19、S4_02 11、S4_03 7、S4_04 4、S4_05 21、S4_06 **1**、S4_07 **0**、S4_08 6；参考点 X000 仅 S4_01/S4_05 可行。共同可行设计仅 X022；28 任务对中仅 3 对 common≥10（ρ 0.773/−0.059/−0.648）。
- 尝试 `p4_train.py --mode aircraft ... --model tc --steps 1 --output runs/air_tc_b1_check1`：数据/模型/计数校验通过，但第一步抽到 S4_06 时 `episode()` 抛 `Too few feasible initial points`（仅 1 个可行点），**未完成任何训练步、无 checkpoint**。按 #28 不删任务、不改种子挑任务、不填假目标。
- 审计 JSON：`validation/p4_source_b1_audit.json`；阻塞日志：`validation/p4_train_blocked_aircraft.log`；运行日志：`validation/p4_source_b1_runner.txt`。`runs/source` 本地保留、未入 git。
- 结论：v0.2 下真实数据完整性通过，但统计可行性不足；下一步 v0.3 模型标定（分离 OEW/尾翼/油箱/推力偏差，公开机队依据；不提高 x15 上限）→ 重跑 4a → 源域 → 航空训练。
