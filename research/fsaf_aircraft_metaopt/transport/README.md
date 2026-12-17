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
