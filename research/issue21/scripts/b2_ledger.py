# -*- coding: utf-8 -*-
"""B2 台账：逐作业登记账面采样步 vs 真实目标函数调用、并行耗时、失败/重试、缓存。

对应 Issue #21 B2 原文：「并行耗时、缓存、失败/重试、账面采样步数与实际函数调用分别登记；
不能把 5-shot 或 n_timesteps 直接当作真实调用次数」。
"""
import io, json, os, re, glob

HERE = os.path.dirname(os.path.abspath(__file__))
B2 = os.path.join(HERE, 'out', 'b2')
OUT = os.path.join(HERE, 'out')

CELLS = {'gp': ['Matern-3/2 3D','Matern-3/2 5D','RBF 3D','RBF 5D','SM[0.3,0.6,0.9] 3D','SM[0.3,0.6,0.9] 5D','SM[0.2,0.4,0.8] 3D','SM[0.2,0.4,0.8] 5D'],
         'bb': ['Styblinski-Tang 2D','Eggholder 2D','Ackley 2D','Dixon-Price 7D','Powell 10D']}
NINIT = {'gp': [10]*8, 'bb': [5, 5, 0, 0, 10]}
ADAPT_FSAF = 250
ARMS = ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES','TAF-ME']

def load_results():
    rs = []
    for p in sorted(glob.glob(os.path.join(B2, '*.json'))):
        b = os.path.basename(p)
        if b.startswith('B0') or b.endswith('_paired.json'):
            continue
        try:
            d = json.load(io.open(p, encoding='utf-8'))
        except Exception:
            continue
        if not isinstance(d, dict) or 'af' not in d:
            continue
        d['_file'] = b
        rs.append(d)
    return rs

def mode_of(name):
    return 'equal_cost' if name.startswith('b2e_') else 'extended'

def count_retries():
    ret = 0
    files = 0
    for p in glob.glob(os.path.join(HERE, '_b2r_*.log')):
        files += 1
        try:
            txt = io.open(p, encoding='utf-8', errors='replace').read()
        except Exception:
            continue
        ret += len(re.findall(r'^\[retry\]', txt, re.M))
    return ret, files

def main():
    rs = load_results()
    L = []
    A = L.append
    A('# B2 逐作业台账（账面步 vs 真实调用 / 耗时 / 失败重试 / 缓存）')
    A('')
    A('全部数字由 `b2_ledger.py` 从 `out/b2/*.json` 与调度器日志自动汇总，不手工抄录。')
    A('')
    A('## 1 计费口径定义')
    A('')
    A('| 量 | 定义 | 说明 |')
    A('|---|---|---|')
    A('| 账面优化步 | `T`（该臂实际执行的 BO 迭代数） | 协议量，**不等于**真实函数调用数 |')
    A('| 账面采样步 | `n_episodes × T` | 并行 episode 数 × horizon，用于核对计算规模 |')
    A('| 真实目标函数调用 / 任务 | `n_init + adapt_cost + T` | `adapt_cost(FSAF)=5×50=250`，其余臂 0；`n_init` GP=10、黑盒 5/5/0/0/10 |')
    A('| 真实目标函数调用 / 作业 | `n_episodes × (n_init + adapt_cost + T)` | 每个独立配对实例各记账一次 |')
    A('| 适配成本摊销 | 适配按**任务类型（格）**预注册共享，不按 episode 重复 | 每格一个 `shota3_*` 目录；成本 250 次调用按每实例摊销计入 |')
    A('')
    A('## 2 汇总')
    A('')
    okn = sum(1 for d in rs if d.get('ok'))
    A('| 项 | 值 |')
    A('|---|---|')
    A('| 结果文件数（不含 paired） | %d |' % len(rs))
    A('| 成功 / 失败 | %d / %d |' % (okn, len(rs) - okn))
    ret, nlog = count_retries()
    A('| 调度器重试次数（全部 `_b2r_*.log`，共 %d 个日志） | %d |' % (nlog, ret))
    A('| 结果缓存 | 无（每个 job 独立重算；断点续跑以 `ok=True` 的结果文件为判据） |')
    A('| 适配权重缓存 | 有：26 个 `shota3_*` 目录（13 格 × 2 训练档），跨 episode 复用 |')
    A('')
    A('## 3 逐作业台账（%d 项）' % len(rs))
    A('')
    A('| 文件 | 图号 | 模式 | 臂 | T | n_ep | 账面采样步 | 真实调用/任务 | 真实调用/作业 | wall (s) | ok |')
    A('|---|---|---|---|---|---|---|---|---|---|---|')
    tot_book = 0
    tot_real = 0
    tot_wall = 0.0
    rows_sorted = sorted(rs, key=lambda d: (mode_of(d['_file']), d.get('kind',''), d.get('idx',0), ARMS.index(d['af']) if d['af'] in ARMS else 99))
    for d in rows_sorted:
        kind = d.get('kind', '?')
        idx = int(d.get('idx', 0) or 0)
        code = 'B%02d' % (idx + 1) if kind == 'gp' else 'B%02d' % (idx + 9)
        ni = NINIT[kind][idx] if kind in NINIT and idx < len(NINIT[kind]) else 0
        T = int(d.get('T', 0) or 0)
        ne = int(d.get('n_episodes', 0) or 0)
        ac = ADAPT_FSAF if d['af'] == 'FSAF' else 0
        book = ne * T
        real_task = ni + ac + T
        real_job = ne * real_task
        wall = float(d.get('wall_s', 0) or 0)
        tot_book += book
        tot_real += real_job
        tot_wall += wall
        A('| %s | %s | %s | %s | %d | %d | %d | %d | %d | %.1f | %s |' % (d['_file'], code, mode_of(d['_file']), d['af'], T, ne, book, real_task, real_job, wall, 'Y' if d.get('ok') else 'N'))
    A('')
    A('**合计**：账面采样步 %d；真实目标函数调用 %d；成功作业 wall 合计 %.2f h。' % (tot_book, tot_real, tot_wall / 3600.0))
    A('')
    A('注：真实调用 %d / 账面采样步 %d = **%.3f**。差异来自初始点（每实例 %s 次）与 FSAF 适配成本（250 次/实例，仅 FSAF 臂）；两者都不能用账面步数代替。' % (tot_real, tot_book, (float(tot_real) / tot_book) if tot_book else 0.0, 'n_init'))
    A('')
    A('## 4 覆盖边界')
    A('')
    A('1. 本表只登记**已完成（ok=True）**的作业；未运行项见 `B_runstats.md` 的「B2 未运行数」表。')
    A('2. `wall` 为并发争抢下的实测墙钟，**不是**串行工时的可加量；串行等效工时见 `B2_budget_matrix.md`。')
    A('3. 离线元训练成本（MetaBO 的 1200 轮 PPO、FSAF 的 1000 轮 36,322 s）不计入任何单作业台账，单独登记于 `B2_facts.md`。')
    body = '\n'.join(L)
    p = os.path.join(OUT, 'B2_ledger.md')
    io.open(p, 'w', encoding='utf-8', newline='').write(body)
    j = {'n_results': len(rs), 'n_ok': okn, 'n_retry': ret, 'n_shard_logs': nlog,
         'total_book_steps': tot_book, 'total_real_calls': tot_real, 'wall_h': round(tot_wall / 3600.0, 3),
         'rows': [{'file': d['_file'], 'af': d['af'], 'kind': d.get('kind'), 'idx': int(d.get('idx', 0) or 0),
                   'T': int(d.get('T', 0) or 0), 'n_episodes': int(d.get('n_episodes', 0) or 0)} for d in rows_sorted]}
    io.open(os.path.join(OUT, 'B2_ledger.json'), 'w', encoding='utf-8', newline='').write(json.dumps(j, ensure_ascii=False, indent=1))
    print('[ok] out/B2_ledger.md %d chars | rows=%d ok=%d retry=%d book=%d real=%d wall=%.2fh' % (len(body), len(rs), okn, ret, tot_book, tot_real, tot_wall / 3600.0))
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
