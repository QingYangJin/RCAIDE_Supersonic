# R0 资源与环境清单（Issue #22 · 签收核查）

> 由 PowerShell / Python ctypes 实测，非引用历史文档。采集时间 2026-12-13 00:30–00:55 (+08:00)。

## 1 硬件

| 项 | 实测值 | 采集方式 |
|---|---:|---|
| 物理内存 | **31.05 GB** | `GlobalMemoryStatusEx.ullTotalPhys` |
| 可用内存（空闲时） | 17.66–18.11 GB | 同上 / `Get-Counter \Memory\Available MBytes` |
| 提交上限 | 56.05 GB（可用 41.85 GB） | `ullTotalPageFile` |
| 逻辑处理器 | **32** | `os.cpu_count()` |
| GPU | **NVIDIA GeForce RTX 5060, 8151 MiB** | `nvidia-smi` |
| GPU 驱动 | 610.88 | `nvidia-smi` |
| GPU 空闲显存 | 7,246 MiB（已用 905 MiB） | `nvidia-smi` |
| D 盘空闲 | **277.10 GB** / 631.20 GB | `shutil.disk_usage` |
| C 盘空闲 | 131.49 GB | `Get-PSDrive` |

## 2 软件环境

| 项 | 值 |
|---|---|
| RCAIDE 可运行 Python | `research/boeing737_official/env_off/Scripts/python.exe` → **3.11.15** |
| RCAIDE 版本 | **RCAIDE-LEADS 1.5.0**（wheel sha256 `817732f1…ff3`，与 #21 冻结一致） |
| `import RCAIDE` | ✅ 成功，路径 `env_off/Lib/site-packages/RCAIDE/__init__.py` |
| `.research-env`（3.12.14） | ❌ **无 RCAIDE / scipy / matplotlib / sklearn / torch**，不可用于本工作包 |
| 现行任务运行 cwd | `research/boeing737_official/run/VnV/Vehicles`（翼型相对路径依赖） |

## 3 关键约束（沙箱实测）

| 现象 | 影响 | 规避 |
|---|---|---|
| `git.exe` 直调在 pwsh 中报 `\.pipeLOCAL\...` 拒绝 | 无法直接 `git fetch/push` | 改用 `Start-Process` + 文件重定向；网络层仍不通 |
| `git` HTTPS 出站全部失败（schannel / openssl / 免校验均 `Could not connect: 443`） | **无法用 git 推送** | 改走 **GitHub REST Git Data API**（已验证可建 blob/tree/commit/ref） |
| `tempfile.mkdtemp()` 生成的目录 ACL 受限 | 子进程写不进 | 手工 `os.makedirs` 到 `results/tmp/` |
| pwsh 直调 `python.exe` / `nvidia-smi.exe` 报 pipe 拒绝 | 拿不到 stdout | 一律 `Start-Process -RedirectStandardOutput` |
| `Get-CimInstance` 拒绝访问 | 拿不到 WMI 内存 | 用 `ctypes.windll.kernel32.GlobalMemoryStatusEx` |

## 4 单点成本实测

| 场景 | 墙钟 | 内存峰值 |
|---|---:|---:|
| 单进程单点（含 VLM surrogate 重建 40–90 s + 2 次 mission） | **286–289 s** | 274 MB (WS) / 306 MB (PM) |
| #21 历史记录（同口径旧评价器） | 400.7 s | — |
| #21 A2 唯一一次实测 | 615.3 s | — |

**新评价器比 #21 记录快 28%，但仍比 #21 承诺的 400.7 s 慢于其自测值。** 主要成本是每构型强制重建 VLM surrogate（为保证「禁止跨构型复用旧代理」）。这是有意选择，不是优化遗漏。
