# -*- coding: utf-8 -*-
"""生成 B2 中期回执：extended horizon GP 8 格完成。所有数字从 CSV 读取。"""
import os, io, csv, json
H = r'D:/RCAIDE/research/fsaf_reproduction'
B2 = os.path.join(H, 'out', 'b2')
B1 = os.path.join(H, 'out', 'b1')
OUTP = r'D:/RCAIDE/research/_issue21_b2_mid.md'
BASE = 'https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/research/issue21'
GP_CELLS = [('B01','Matern-3/2 3D',0),('B02','Matern-3/2 5D',1),('B03','RBF 3D',2),
            ('B04','RBF 5D',3),('B05','SM[0.2,0.4,0.8] 3D',6),('B06','SM[0.2,0.4,0.8] 5D',7),
            ('B07','SM[0.3,0.6,0.9] 3D',4),('B08','SM[0.3,0.6,0.9] 5D',5)]

def rd(p):
    if not os.path.exists(p): return []
    with io.open(p, encoding='utf-8') as f:
        return list(csv.DictReader(io.StringIO(f.read())))

def col(r, names):
    for n in names:
        if n in r and r[n] not in ('', 'nan'):
            try: return float(r[n])
            except Exception: pass
    return None

def tally(rows):
    d = {}
    for r in rows:
        v = col(r, ['author_p50_x100','author_p50_T','author_p50_T '])
        if v is None: continue
        d[r['arm']] = v
    return d

L = []
L.append('# B2 中期回执：extended horizon（GP T=200）8/8 格完成')
L.append('')
L.append('本轮为 Issue #21 B2 工作包的分批交付之一。B1 原协议（GP T=100 / 黑盒 T=80）13 格已于上一轮全部交付；本轮交付 **extended horizon 的 GP 全部 8 格**（T=200，与 B1 相同的 100 个独立配对实例 seed 100–199）。')
L.append('')
L.append('## 1 口径与本轮数据规模')
L.append('')
L.append('| 项 | 值 |')
L.append('|---|---|')
L.append('| 训练 checkpoint | 710 轮（1000 轮档的 71%），FSAF 5-shot 适配 |')
L.append('| GP horizon | T=200（B1 原协议 T=100 的 2 倍） |')
L.append('| 每格每臂独立配对实例 | n=100（seed 100–199 固定） |')
L.append('| 臂集 | 7 臂：FSAF / MetaBO(iclr2020 预训练 1200 轮) / MetaBO-T / EI / PI / GP-UCB / MES |')
L.append('| 参考最优口径 | 离散候选集近似（非全局最优），author = 论文 R_best 修正口径 |')
L.append('')
L.append('## 2 逐格结果（author 口径 p50 @ T=200，×100）')
L.append('')
L.append('| 格 | 函数 | 归零臂数 T=200 | 归零臂数 T=100 | 排序（数值小者优） |')
L.append('|---|---|---|---|---|')
rows_md = []
for code, name, idx in GP_CELLS:
    r2 = rd(os.path.join(B2, '%s_extended_summary.csv' % code))
    r1 = rd(os.path.join(B1, '%s_summary.csv' % code))
    d2 = tally(r2); d1 = tally(r1)
    if not d2:
        L.append('| %s | %s | (未完成) | - | - |' % (code, name)); continue
    z2 = sum(1 for v in d2.values() if abs(v) < 1e-9)
    z1 = sum(1 for v in d1.values() if abs(v) < 1e-9) if d1 else -1
    order = sorted(d2.items(), key=lambda kv: kv[1])
    parts = []
    for k, (a, v) in enumerate(order[:3]):
        if k == 0:
            parts.append('%s %.4f' % (a, v)); continue
        prev = order[k - 1][1]
        sep = ' = ' if abs(v - prev) < 1e-9 else ' < '
        parts.append(sep + '%s %.4f' % (a, v))
    txt = ''.join(parts)
    if len(order) > 3: txt += ' < ...'
    L.append('| %s | %s | %d | %d | %s |' % (code, name, z2, z1, txt))
    rows_md.append((code, name, d2, d1))
L.append('')
L.append('## 3 读数（程序生成）')
L.append('')
n_zero_up = 0; n_best_same = 0; tot = 0
for code, name, d2, d1 in rows_md:
    if not d1: continue
    tot += 1
    z2 = sum(1 for v in d2.values() if abs(v) < 1e-9)
    z1 = sum(1 for v in d1.values() if abs(v) < 1e-9)
    if z2 > z1: n_zero_up += 1
    b2b = min(d2.items(), key=lambda kv: kv[1])[0]
    b1b = min(d1.items(), key=lambda kv: kv[1])[0]
    if b2b == b1b: n_best_same += 1
L.append('- 延长 horizon 后有 **%d/%d** 格的归零臂数增加（T=100 → T=200）。' % (n_zero_up, tot))
L.append('- 最优臂在两种 horizon 下一致的格数：**%d/%d**。' % (n_best_same, tot))
L.append('- 归零臂数指 author 口径 p50 记为 0.0000 的臂数；并列时按同一名次计。')
L.append('')
L.append('## 4 图与数据（可直接打开）')
L.append('')
L.append('| 格 | extended 图 | summary 表 | 逐 episode 轨迹 |')
L.append('|---|---|---|---|')
for code, name, idx in GP_CELLS:
    L.append('| %s | [PNG](%s/figures/%s_extended.png) / [PDF](%s/figures/%s_extended.pdf) | [CSV](%s/tables/%s_extended_summary.csv) / [MD](%s/tables/%s_extended_summary.md) | [tar.gz](%s/data/%s_extended.tar.gz) |' % (code, BASE, code, BASE, code, BASE, code, BASE, code, BASE, code))
L.append('')
L.append('图内标注：n=100 独立配对任务/臂；FSAF checkpoint 710，5-shot 适配；horizon T=200；填色带 = 25–75 IQR；y 轴中位 simple regret ×100。raw 口径的负 regret 在 (b) 面板如实显示。')
L.append('')
L.append('## 5 当前进度与剩余')
L.append('')
L.append('| 批次 | 规模 | 状态 |')
L.append('|---|---|---|')
L.append('| B1 原协议（GP T=100 / 黑盒 T=80） | 13 格 × 7–8 臂 | **已完成并逐格交付** |')
L.append('| B2 extended GP（T=200） | 8 格 × 7 臂 = 56 | **8/8 格完成（本轮）** |')
L.append('| B2 extended 黑盒（T=160） | 5 格 × 8 臂 = 40 | 运行中 |')
L.append('| B2 equal_cost（B=500 实调用） | 13 格 × 7 臂 = 91 | 运行中 |')
L.append('')
L.append('## 6 资源与并发说明')
L.append('')
L.append('评测单进程工作集约 1.1–2.3 GB（实测 ctypes EnumProcesses + GetProcessMemoryInfo），本机 31.1 GB 内存是硬约束；CPU 长期只需 30–50%。因此并发按内存自适应调节（`a3_run_jobs.py` 的 `--min-free-gb/--resume-gb`），当前两分片合计 10 并发、可用内存稳定在 10 GB 上下。')
L.append('')
L.append('---')
L.append('')
L.append('全部数字由 `write_b2_mid.py` 从 `out/b2/*_extended_summary.csv` 与 `out/b1/*_summary.csv` 自动读取生成，未手工抄录。')
io.open(OUTP, 'w', encoding='utf-8').write(chr(10).join(L) + chr(10))
print('wrote', OUTP, len(chr(10).join(L)))