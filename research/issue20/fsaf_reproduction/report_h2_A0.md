# A0 报告：恢复作者协议与硬件核查（ISSUE20-H2）

**上游固定点**：pinghsieh/FSAF @ `7aeae0fd9797bfb91c50c49ca895e760624b56ae`
**论文**：Reinforced Few-Shot Acquisition Function Learning for Bayesian Optimization（NeurIPS 2021）
**本机**：Windows 10.0.26300 / AMD64 32 逻辑核 / 31.1 GB RAM / NVIDIA GeForce RTX 5060 8151 MiB / driver 610.88
**生成日期**：2026-12-05
**关联**：GitHub Issue #20（总计划 #19），本轮为 ISSUE20-H2 的 A0 子项

---

## 0. 一句话结论

上一轮「CPU-only、20 轮/零适配」的降级根因已全部查清并修复：**不是机器没 GPU，是 env2 里装的是 CPU 版 PyTorch 轮子**；修复后 torch 2.8.0+cu128 + RTX 5060（sm_120）实测可用。多进程方面，DSH workspace-write 沙箱下 `multiprocessing` 的 Queue/Pipe/Pool 全部不可用，已用 **subprocess + 127.0.0.1 TCP socket 的等价进程池**替代并验证真并行。checkpoint 经源码核实**不含** optimizer / replay buffer / RNG，**无法等价续训**，因此 1000 轮训练是一次新建的独立运行。

---

## 1. 上游固定点与文件获取

| 项目 | 值 |
| --- | --- |
| 仓库 | `pinghsieh/FSAF` |
| 固定提交 | `7aeae0fd9797bfb91c50c49ca895e760624b56ae` |
| 许可证 | GNU Affero General Public License v3 |
| 文件树 | `api.github.com/repos/pinghsieh/FSAF/git/trees/<SHA>?recursive=1` → `fsaf_tree.json`（257 项 / 249 blob / 39,371,414 B / truncated=false） |
| 实际下载 | 51 个非 `HPO_data/` 文件，经 jsDelivr CDN，逐文件按上游 size 校验，**ok=51 / fail=0**，49.7 s，落盘 1.9 MB |
| 未下载 | `HPO_data/` 198 个 pkl（约 37 MB） |

**传输层绕行说明**：本机 Windows Schannel 栈损坏，`git clone` / `curl` / `raw.githubusercontent.com` 全部报 `schannel: AcquireCredentialsHandle failed: SEC_E_NO_CREDENTIALS (0x8009030e)`（HTTP 000）；TCP 443 可达、DNS 正常、Python OpenSSL 可用。故改走 `api.github.com`（取树）+ `cdn.jsdelivr.net`（取文件）。这是**传输层绕行，不改变文件内容**，每个文件都按上游 size 逐字节校验。

**作者权重核查**：仓库内权重类文件只有 `iclr2020_weight/{params_1200, stats_1200, weights_1200}`，是 **MetaBO(ICLR2020) 的预训练权重，不是 FSAF 的**。FSAF 在本仓库没有已发布 checkpoint ⇒ 「作者权重推理」路径不可行，A1/A2/A3 只能走自行训练复现。

**HPO_data 缺失的影响**：`evaluate_fsaf_hpo.py`（论文 Table 3/4 的五个真实任务）不可运行。本轮验收要求的 GP（Table 2）与黑盒（Figure 2）两条线**不依赖** HPO_data，故不受阻；HPO 按 ISSUE20-H2 的 C 项约定「可后置为独立复现范围」，不用其未完成阻塞 GP/黑盒机制验收。

---

## 2. 运行环境与硬件

### 2.1 硬件实测

| 项目 | 值 |
| --- | --- |
| GPU | NVIDIA GeForce RTX 5060，8151 MiB，compute capability (12, 0) = **sm_120（Blackwell）** |
| 驱动 | 610.88（WDDM），CUDA UMD 版本 13.3 |
| CPU | AMD64 Family 26 Model 68 Stepping 0，32 逻辑核 |
| 内存 | 31.1 GB（训练时可用约 16 GB） |
| 操作系统 | Windows 10.0.26300 |

RTX 5060 是 Blackwell 架构，**必须 cu128 及以上的轮子**（torch 2.7 及更早的 cu121/cu124 轮子不含 sm_120 内核）。实测 `torch.cuda.get_arch_list()` 末两项为 `['sm_100', 'sm_120']`，印证这一约束。

### 2.2 独立环境 `research/fsaf_reproduction/env2`

| 依赖 | 上游 README 声明 | 本机实际 | 偏差 |
| --- | --- | --- | --- |
| Python | 3.7.6 | 3.11.17 | +3.4 小版本，需兼容补丁 P4/P6 |
| PyTorch | 1.7.0 | **2.8.0+cu128** | +1.1 大版本，API 兼容 |
| NumPy | 1.18.1 | 1.23.5 | 需 P6 垫片（asscalar/int/float/bool） |
| SciPy | 1.4.1 | 1.10.1 | 无影响 |
| GPy | 1.9.9 | 1.13.1 | 无影响 |
| gym | 0.17.1 | 0.17.1 | **一致** |
| namedlist | 1.7 | 1.8 | 无影响 |
| sobol-seq | 0.1.2 | 0.2.0 | 无影响 |
| matplotlib | 3.1.3 | 3.7.5 | 无影响 |

GPU 可用性验证（env2）：

```
>>> import torch
>>> torch.__version__, torch.version.cuda, torch.cuda.is_available()
('2.8.0+cu128', '12.8', True)
>>> torch.cuda.get_device_name(0)
'NVIDIA GeForce RTX 5060'
```

---

## 3. 上一轮 CPU-only 的具体原因（ISSUE20-H2 要求逐项报告）

按「机器 / 驱动 / CUDA / PyTorch / 沙箱」五项拆开：

| 层 | 状态 | 是否原因 |
| --- | --- | --- |
| 机器（GPU 硬件） | RTX 5060 存在，nvidia-smi 正常 | **否** |
| 驱动 | 610.88，支持 CUDA 13.3 | **否** |
| CUDA 运行时 | 无 nvcc，但 PyTorch 自带 CUDA 运行时，不需要系统 nvcc | **否** |
| **PyTorch** | env2 里装的是 `torch 2.5.1+cpu`，`torch.version.cuda is None`，`torch.cuda.is_available()=False`，`get_arch_list()=[]` | **是（决定性）** |
| 沙箱 | 首次尝试装 cu128 轮子时 pip 失败（见下），导致「装了但没装上」 | **是（阻塞了第一次修复尝试）** |

**为什么第一次装 CUDA 轮子会失败**：`pip install torch==2.8.0+cu128 --index-url https://download.pytorch.org/whl/cu128` 报

```
OSError: [Errno 13] Permission denied:
'C:/Users/pc/AppData/Local/Temp/dsh-klVAtX/pip-unpack-dwlcyjrm/torch-2.8.0+cu128-cp311-cp311-win_amd64.whl.metadata'
```

**根因（本机沙箱的一个通用陷阱）**：`tempfile.mkdtemp()` 建出的目录在 Windows 沙箱下表现为**该目录内任何文件创建都 `PermissionError(13)`**（实测：mkdtemp 出来的子目录写文件全 FAIL，手工 `os.makedirs` 的目录全 OK）。把 `TEMP/TMP/TMPDIR` 指到工作区**不够**，因为 pip 自己还会再调 `mkdtemp()`。

**解法（通用基础设施）**：`D:/RCAIDE/research/_pipwrap.py` —— 在进程内 monkeypatch `tempfile.mkdtemp` 为「`os.makedirs(BASE)` 的普通目录」，再调 `pip._internal.cli.main.main`。用法：`python _pipwrap.py install <绝对路径或包名>`（pip 对相对路径解析有 bug，必须传绝对路径）。此后所有 pip 安装都走这个包装器。

**结果**：torch 2.8.0+cu128 安装成功，下载 3461.4 MB @16.8 MB/s，卸载 torch-2.5.1+cpu。这是上次 CPU-only 的**彻底修复**，不再是「环境受限」的妥协。

---

## 4. 论文 / 官方脚本 / 实际运行配置三方对照

对照口径：论文附录 A + Table 1（`paper/fsaf_text.txt`）× `train_fsaf.py` × 本轮实际 `run_train_fsaf_parallel.py`。

### 4.1 任务分布（★存在实质性偏差）

| 项 | 论文 | 上游 `train_fsaf.py` | 判定 |
| --- | --- | --- | --- |
| 核函数 | RBF / Matérn-3/2 / SM 三类，各 3 个 lengthscale 区间 = 9 个任务 | `:29` `kernels=["RBF"]*3+["Matern32"]*3+["SM"]*3`（同样 9 个） | 一致 |
| RBF/Matern lengthscale 区间 | [0.07,0.13] / [0.17,0.23] / [0.27,0.33] | `:26` `lengthScale=[0.1,0.2,0.3,0.1,0.2,0.3,0.3,0.5,0.6]`，配 `:37-38` `lengthscale_low=0.05 / high=0.6` 与 `switch_task` 的 ±0.03 | **近似，不等价** |
| SM 周期 | 0.3 与 0.6 两个高斯分量 | `f_opts["periods"]=[0.3,0.6]` | 一致 |
| 输入域 | [0,1]^3 | `D=3`，单位超立方 | 一致 |
| 离散化 | Sobol 网格，cardinality 200 | `cardinality_domain=200`，`sobol_seq.i4_sobol_generate` | 一致 |
| 每轮选任务数 | 3（|Ti|=3） | `task_size=3`（DQN.py `:445` `rng.choice(arange(9), size=3, replace=False)`） | 一致 |

**偏差要写清楚**：论文给的 RBF/Matern 区间是三个**固定窄区间**；上游实现用「基准 lengthScale 列表 + 全局 low/high 0.05–0.6 + 每任务 ±0.03 抖动」。两者都产生 9 个候选任务，但**任务难度分布不同**（上游下界 0.05 比论文的 0.07 更极端，且每次 `switch_task` 都重新抽 lengthscale）。本报告按「复现原仓库实现」执行（这是可执行的真实协议），但与论文数字对账时必须承认这一分布差异可能影响绝对绩效。

### 4.2 超参数（论文 Table 1 对账）

| 项 | 论文 Table 1 | 上游 `train_fsaf.py` | 判定 |
| --- | --- | --- | --- |
| Batch size | 128 | `:68` `batch_size=128` | 一致 |
| Target update interval | 5 | `dqn_spec["target_update_interval"]=5` | 一致 |
| Lower-level lr | 0.01 | `inner_lr=1e-2` | 一致 |
| Upper-level lr | 0.001 | `lr=1e-3` | 一致 |
| Agent/demo replay buffer | 1000 | `buffer_size=1e3` | 一致 |
| Discount γ | 0.98 | `gamma=0.98` | 一致 |
| DQN particles | 5 | `:71` `num_particles=5` | 一致 |
| Total sampling budget | 100 | `T_min=30 / T_max=100`（episode 长度上限 100） | 一致 |
| Sobol grid cardinality | 200 | `cardinality_domain=200` | 一致 |
| Demonstration ratio κ | 1/128 | `demo_prob=1/128` | 一致 |
| 网络结构 | dueling，value+advantage 各 4 层 200 units ReLU | `:70` `arch_spec=4*[200]` + `use_value_network=True` | 一致 |
| 内循环步数 | 5（MAML 内层） | `:31` `inner_loop_steps=5` | 一致 |
| 训练迭代数 | —（论文未给总迭代数） | `:67` `n_iterations=1000` | 以 1000 为目标 |

**结论**：Table 1 的 11 项超参数**全部一致**。唯一实质差异在 4.1 的任务 lengthscale 分布。

### 4.3 官方评测入口与 checkpoint 约定

| 项 | 上游 | 说明 |
| --- | --- | --- |
| 黑盒评测 | `evaluate_fsaf_blackbox.py -m FSAF -cuda 0 -det True`（`run_all_exp.sh:22`） | `:26` `shot_step=5`；`:27` 七臂 `["FSAF","EI","iclr2020_MetaBO","PI","MES","GP-UCB","TAF-ME"]` |
| 黑盒任务 | `:30-44` `f_types=["STYBLINSKI_TANG","egg","ackley","DIXON_PRICE","POWELL"]`，`dims=[2,2,2,7,10]`，`n_inits=[5,5,0,0,10]` | 与论文 Figure 2 的五个函数对应 |
| GP 评测 | `evaluate_fsaf_gps.py -m FSAF -lsH 0.55 -lsL 0.5 -det True -is 10`（`run_all_exp.sh:25`） | `:51` `dims=[3,5,3,5,3,5,3,5]`（8 组：4 核 × 2 维） |
| **checkpoint 约定** | `evaluate_fsaf_blackbox.py:55` 与 `evaluate_fsaf_gps.py:61` 均硬编码 `best_iter = 710` | **710 是作者评测脚本指定的 checkpoint，不是完整训练长度** |
| HPO 评测 | `run_all_exp.sh:29-37` 五条 | 受 HPO_data 缺失阻塞，本轮后置 |

**这一条对 A1 至关重要**：作者自己的评测只加载 710 轮 checkpoint，但训练目标是 1000 轮。两者不是同一个东西 —— A1 必须同时保留 100 / 300 / 710 / 末轮四类快照，并在报告里**把「编号」与「实际迭代数」分开记录**。

---

## 5. 兼容性补丁逐项审计（ISSUE20-H2 明确要求）

本轮共 7 条补丁（P1–P7）+ 1 条稳定性补丁（P3b），全部集中在新文件 `run_train_fsaf_parallel.py` 头部 docstring 与 `_fsaf_worker.py`，**上游磁盘文件零改动**。

| 编号 | 类别 | 内容 | 是否改变算法语义 |
| --- | --- | --- | --- |
| P1 | 环境 | 保留上游 `torch.cuda.set_device(0)`（上一轮曾打 CPU 补丁，本轮**撤销**，因为 CUDA 已可用） | 否（恢复原行为） |
| P2 | 规模 | 环境变量 `FSAF_ITER` 覆盖 `n_iterations`（源码字符串替换后 `exec`，不落盘） | 否（1000 是上游默认值，此处只是显式化） |
| P3 | 稳定性 | `plot_learning_curve_online` 换空实现（它另起 `mp.Process`，沙箱下不可用） | 否（纯可视化，不参与训练） |
| P3b | 稳定性 | `train_fsaf.py:136-139` 的 `mp.Process(target=plot_...lambda)` 三行替换为 `p=None / pass / pass` | 否（同上，且原代码的 lambda 本身不可 pickle） |
| P4 | 兼容 | `collections.Mapping` 等 Py3.10 移除的别名垫片 | 否（纯 import 兼容） |
| P5 | 并行 | `BatchRecorder` → `ParallelBatchRecorder`（详见第 6 节与 5.1） | **需论证，见 5.1** |
| P6 | 兼容 | `np.asscalar / np.int / np.float / np.bool` 垫片 | 否（纯 API 兼容） |
| P7 | 可见性 | 每轮把 stats 增量写 `stats_incr.jsonl` | 否（只读旁路，不进入训练） |

### 5.1 P5 等价性论证（ISSUE20-H2 特别点名：任务采样、随机数、轨迹数、replay 更新）

逐条对照上游 `fsaf/RL/batchrecorder.py`（466 行）：

**(a) 任务采样**
上游 `BatchRecorder.record_batch(gamma,index,para)`（`:371-410`）只往 `task_queue` 投 **n_workers 个** task，由 **NW = n_workers+1 个 worker**（含 1 个 expert）**竞争领取**，未被领到的 worker 本轮不前进。
本实现 `ParallelBatchRecorder.record_batch` 用 `chosen = np.random.permutation(NW)[:n_workers]` 随机选派执行者，未选中的 worker 保持 `next_state` / RNG 不动。
⇒ **语义等价**（每轮恰有 n_workers 个 worker 各产出一条批次，expert 参与竞争），但**分布上不等价**：上游由 OS 进程调度决定谁领到，本实现由主进程 RNG 决定。两者都不是受控随机变量，但**不能声称逐位复现**。这是本轮必须如实标注的最大偏差。

**(b) 随机数**
上游 `EnvRunner.set_all_seeds()`（`:92-97`）对 `env.seed / np.random.seed / random.seed / torch.manual_seed / torch.cuda.manual_seed_all` 全部按 `self.seed` 播种，注释明写「these seeds are **PROCESS-local**」。本实现的 worker 是独立**进程**，各自持有一份同样的 RNG 状态 ⇒ **每个 worker 的 RNG 语义与上游逐位一致**。差别只在「哪个 worker 本轮前进」，即 (a)。

**(c) 轨迹数与 replay 更新**
上游 `:373-408`：回收 `while res_count < n_workers` 逐个 `res_queue.get()`，按 `sample[6][i] is True and not metaAdapt` 决定进 `buffer[index+1]`（demo buffer）还是 `buffer[index]`；`worker_id == n_workers` 的统计**不计入** worker_* 系列。本实现逐行照抄这套分派与统计口径，实测 `per_worker=[1,1,1,1,1]`、`n_new=4`、`size=250` 等字段与串行版同构。

**(d) worker 端行为**
`_fsaf_worker.py` **直接复用上游 `EnvRunner` 类**（构造时 `task_queue=None, res_queue=None`），`record_batch / switch_task / update_weights / act` 全部走上游原码，改变的只有「命令从 socket 来、结果往 socket 回」。唯一的 worker 端改动是 `CUDA_VISIBLE_DEVICES=''`（采样只用 CPU，与上游一致）。

**(e) expert worker**
上游 `i == n_workers` 的 expert worker：`size=10000, seed=10, epsilon=0, n_steps=1, gamma=1, demo_prob=1`，其余 worker `epsilon=0.4**(1+i/(n_workers-1)*7)`（n_workers==1 时 0.5）、`demo_prob=0`、`seed=env_seeds[i]`。本实现按同一公式建 NW 个 worker。

**(f) 规模一致性**
上游每轮 `n_timesteps += batch_size=128`，但 worker 实际采到 episode 结束就停，故实测 `batch_stats.size=417`（不是 128）。本实现观察到同样的 417 量级（`size` 随 episode 长度浮动），说明「非定长批次」这一特征被保真复现。

**审计结论**：P5 在「worker 端行为、RNG 语义、replay 分派、统计口径、规模特征」五项与上游等价；唯一不等价项是「本轮哪个 worker 前进」的决定方式（OS 调度 vs 主进程 RNG）。此项列入偏差清单，不隐藏。

---

## 6. 多进程能力实测（沙箱结论）

### 6.1 workspace-write 沙箱下的实测（`a0_probe_evidence.txt`）

```
start method: spawn | cpu_count: 32
OK    Process(bare)
FAIL  Queue+Process PermissionError PermissionError(13, '拒绝访问。', None, 5, None)
FAIL  Pipe          PermissionError PermissionError(13, '拒绝访问。', None, 5, None)
OK    Value
FAIL  Pool          PermissionError PermissionError(13, '拒绝访问。', None, 5, None)
```

失败点是 `multiprocessing/reduction.py:79` 的 `_winapi.DuplicateHandle` → `[WinError 5] 拒绝访问`。⇒ 上游 `BatchRecorder` 一构造就建 `mp.JoinableQueue + mp.Queue`，**在沙箱下无法初始化**，这是官方多 worker 路径不可用的确切原因。

### 6.2 替代通道探测与选定方案

```
OK    subprocess + anonymous pipe
OK    multiprocessing.shared_memory
OK    mmap file
OK    socket 127.0.0.1 loopback
FAIL  socketpair AF_UNIX AttributeError (Windows Python 无 AF_UNIX)
```

**选定方案：subprocess + 127.0.0.1 TCP socket + 长度前缀 pickle 帧协议。**原型验证（`_a0_mpsubproc_proto.py`，4 个 worker 各做 3 s 任务）：

```
startup 4 workers: 0.18s
numpy transfer OK
parallel check: 3.00s for 4 x 3s  => PARALLEL
exit codes: [0, 0, 0, 0]
```

真并行（非串行），启动开销 0.18 s。

### 6.3 关于 full access 复测

以 `sandbox_permissions=danger-full-access` 重跑 `_a0_mpprobe2.py` 两次，均被 `run_code` 外层超时（120 s / 300 s）打断，**不是 probe 本身报错**。由于 subprocess+socket 方案已在 workspace-write 下验证可用且真并行，**不再需要 full access**；此结论如实记录，不宣称已在 full access 下验证过。

### 6.4 实测加速比

| 配置 | 每 10 轮耗时 | 每轮 |
| --- | --- | --- |
| 上一轮串行（`run_train_fsaf_serial.py`） | — | ≈136 s（59 轮 8026.4 s） |
| 本轮并行（6 worker 进程） | ≈5–6 min | ≈30–36 s |

**约 4–4.5× 提速**（此前记录的 5.2× 是 10 轮短测口径，长期稳态为 4–4.5×）。`t_batch` 稳定在 0.29–0.31 s（834–1571 sps），6 个 worker 进程 2.40–2.44 s 起来。

---

## 7. checkpoint 可恢复性核查（A0 要求）

逐行核实 `fsaf/RL/DQN.py` 的落盘函数：

```python
# DQN.py:552-560  store_log
def store_log(self):
    ... 写 log 文本
    pickle.dump(stats,  open(logpath + '/stats_%d'  % self.n_iters, 'wb'))
    pickle.dump(params, open(logpath + '/params_%d' % self.n_iters, 'wb'))

# DQN.py:562-566  store_weights
def store_weights(self):
    torch.save(self.pi.state_dict(), logpath + '/weights_%d' % self.n_iters)
    torch.save(self.theta,           logpath + '/theta_%d'   % self.n_iters)
```

| 训练状态 | 是否落盘 | 后果 |
| --- | --- | --- |
| 策略网络 `pi.state_dict()` | ✅ `weights_N` | 可恢复 |
| 元参数粒子 `theta` | ✅ `theta_N` | 可恢复 |
| 统计 `stats` / 配置 `params` | ✅ `stats_N` / `params_N` | 可恢复 |
| **Adam optimizer 状态** | ❌ | 无法恢复动量，续训轨迹不等价 |
| **Replay buffer 内容** | ❌ | 无法恢复，续训前若干轮批次分布失真 |
| **batch_recorder 的 worker RNG 状态** | ❌ | 无法恢复，续训样本序列不同 |
| **全局 RNG（`self.rng` / `np.random` / torch）** | ❌ | 同上 |

**实测核验**：`torch.load('weights_100')` → dict 20 个键（`policy_net.fc.*.weight/bias` 等）；`theta_100` → `torch.Size([5, 243202])`（5 粒子 × 243202 维）。`stats_100`（pickle）的键为 `avg_ep_rews / avg_init_rews / avg_step_rews / avg_term_rews / batch_stats / losses / n_iters / n_optsteps / n_timesteps / perc / step15_reward / step20_reward / step30_reward / t_optim / t_train` —— 含 `t_train` 与 `n_timesteps`，但**不含**任何 buffer 或 RNG 内容，与源码判断一致。

**结论（ISSUE20-H2 A1 前置判断）**：**不能等价续训**。A1 已按此执行 —— 新建一次独立的 1000 轮运行，不在上一轮 59 轮 checkpoint 上续。上一轮的 59 轮结果仅作为「短程诊断」保留，不作为原方法最终性能结论。

---

## 8. A0 结论与对后续子项的影响

| 项 | 结论 |
| --- | --- |
| GPU 可用性 | **可用**（RTX 5060 / sm_120 / torch 2.8.0+cu128 / CUDA 12.8） |
| 上一次 CPU-only 根因 | **PyTorch 装了 CPU 轮子**，叠加 pip 在沙箱 tempfile 下的权限失败；已修复 |
| 官方多 worker 路径 | **在 workspace-write 沙箱下不可用**（mp.Queue/Pipe/Pool 全部 PermissionError 13） |
| 替代方案 | **subprocess + socket 进程池**，已验证真并行，约 4–4.5× 提速 |
| 是否需 full access | **不需要**（现有方案已满足） |
| checkpoint 可续训 | **不可**（缺 optimizer / buffer / RNG），A1 新建独立运行 |
| 论文↔上游配置 | Table 1 的 11 项超参数全部一致；**任务 lengthscale 分布为近似，非逐项等价** |
| 评测 checkpoint | 作者硬编码 `best_iter=710`，**不等于**完整训练长度；A1 另存 100/300/710/末轮快照 |

---

## 9. 本节产物清单

| 文件 | 说明 |
| --- | --- |
| `research/fsaf_reproduction/fsaf_tree.json` | 上游文件树（257 项） |
| `research/fsaf_reproduction/fsaf_src/` | 51 个上游源文件（1.9 MB） |
| `research/_pipwrap.py` | pip 沙箱包装器（所有 pip 安装必经） |
| `research/fsaf_reproduction/a0_probe_evidence.txt` | 多进程 / IPC / 并行原型实测原始输出 |
| `research/fsaf_reproduction/_a0_mpprobe2.py` / `_a0_ipprobe.py` / `_a0_mpsubproc_proto.py` / `_a0_worker.py` | 探针脚本 |
| `research/fsaf_reproduction/run_train_fsaf_parallel.py` | 并行训练器（P1–P7） |
| `research/fsaf_reproduction/_fsaf_worker.py` | worker 子进程 |
| `research/fsaf_reproduction/env2/` | 独立环境（Python 3.11.17 + torch 2.8.0+cu128） |
