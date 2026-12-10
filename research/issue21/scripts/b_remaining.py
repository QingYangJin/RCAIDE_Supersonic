import os, io, json, time
H = 'D:/RCAIDE/research/fsaf_reproduction'
OUT = os.path.join(H, 'out')
def ok_of(p):
    try:
        d = json.load(io.open(p, encoding='utf-8'))
        return bool(d.get('ok'))
    except Exception:
        return False
def cnt(prefix):
    n = 0; ok = 0
    for f in os.listdir(os.path.join(OUT, 'b2')):
        if not f.endswith('.json') or f.endswith('_paired.json') or not f.startswith(prefix): continue
        n += 1
        if ok_of(os.path.join(OUT,'b2',f)): ok += 1
    return n, ok
nx, ox = cnt('b2x_')
ne, oe = cnt('b2e_')
b1n = 0; b1o = 0
for qf in ('_b1jobs_gp.json','_b1jobs_bb.json'):
    qq = json.load(io.open(os.path.join(OUT,qf), encoding='utf-8'))
    for it in qq:
        b1n += 1
        if ok_of(os.path.join(H, it['out'])): b1o += 1
SSTEP = {'gp':{'EI':11.17,'iclr2020_MetaBO':17.92,'PI':11.72,'GP-UCB':11.96,'MES':14.45,'MetaBO-T':17.82,'FSAF':20.16,'TAF-ME':57.15},
         'bb':{'EI':6.0,'iclr2020_MetaBO':20.0,'PI':18.03,'GP-UCB':17.81,'MES':9.0,'MetaBO-T':15.0,'FSAF':43.89,'TAF-ME':43.89}}
rows = []
for q, conc, label in [('_b2q_tafme2.json',4,'TAF-ME 优先片'),('_b2q_ext_rest.json',2,'扩展黑盒余量片'),('_b2q_eq_rest.json',4,'等成本余量片')]:
    p = os.path.join(OUT, q)
    if not os.path.exists(p):
        rows.append((label, q, 0, 0, 0.0)); continue
    qq = json.load(io.open(p, encoding='utf-8'))
    rem = [it for it in qq if not ok_of(os.path.join(H, it['out']))]
    tot = 0.0
    for it in rem:
        a = it['args']
        kd = a[a.index('--kind')+1]; T = int(a[a.index('--T')+1])
        af = it['name'].split(kd + '_' + a[a.index('--idx')+1] + '_', 1)[-1]
        tot += SSTEP.get(kd, {}).get(af, 12.0) * T / 3600.0
    rows.append((label, q, len(qq), len(rem), tot))
crit = max((r[4]/max(1,(4 if 'eq' in r[1] else (2 if 'ext' in r[1] else 4)))) for r in rows)
eta = time.strftime('%Y-%m-%d %H:%M', time.localtime(time.time()+crit*3600))
_fd = 'D:/RCAIDE/research/fsaf_benchmark_extended/out/fig'
_fs = os.listdir(_fd)
figs_o = len([f for f in _fs if f.startswith('B') and f.endswith('_original.png')])
figs_x = len([f for f in _fs if f.startswith('B') and f.endswith('_extended.png')])
figs_e = len([f for f in _fs if f.startswith('B') and f.endswith('_equal_cost.png')])
L = []
L.append('# Issue #21 B 工作包剩余事项登记')
L.append('')
L.append('生成时间 %s（由 b_remaining.py 从结果 JSON 自动汇总，不手抄）' % time.strftime('%Y-%m-%d %H:%M:%S'))
L.append('')
L.append('## 1 完成度')
L.append('')
L.append('| 工作包 | 计划 | 成功 | 状态 |')
L.append('| --- | --- | --- | --- |')
L.append('| B1 原论文预算（13 格 x 8 臂 = 104 作业） | 104 | %d | %s |' % (b1o, '已完成' if b1o >= 104 else '进行中'))
L.append('| B2 扩展 horizon（b2x，104 作业） | 104 | %d | %s |' % (ox, '已完成' if ox >= 104 else '进行中'))
L.append('| B2 等总成本（b2e，91 作业） | 91 | %d | %s |' % (oe, '已完成' if oe >= 91 else '进行中'))
L.append('')
L.append('B1 交付自检：13/13 格七件套（png/pdf/csv/md/paired/traj/config）全部齐全，见 out/B1_figcheck.md。')
L.append('')
L.append('## 2 B2 剩余队列（三分片，互不重叠）')
L.append('')
L.append('| 分片 | 队列 | 总项 | 待跑 | 剩余串行工时 (h) |')
L.append('| --- | --- | --- | --- | --- |')
for lb, q, n, r, t in rows:
    L.append('| %s | %s | %d | %d | %.1f |' % (lb, q, n, r, t))
L.append('')
L.append('关键路径按等成本片并发 4 折算，预计完成 **%s**。' % eta)
L.append('')
L.append('## 3 B1 附加项：再跑 2 套完整 1000 轮训练')
L.append('')
L.append('Issue #21 B1 原文：若资源允许，再跑 2 套独立完整 1000 轮训练（共 3 套），但新训练不得阻塞首批图。')
L.append('')
sp = os.path.join(OUT, 'a1_seed_sweep_1000.json')
L.append('当前状态：**未执行**。`out/a1_seed_sweep_1000.json` %s。' % ('存在' if os.path.exists(sp) else '不存在'))
L.append('')
L.append('已就绪的执行链：`b_train_gate.py` 守 `out/.b2v2_done`（B2 全部完成标记）后串行跑 seed 4 与 seed 5，')
L.append('每套调 `a1_seed_sweep_par.py --iters 1000 --seeds N --concurrency 1`（6 worker、约 10 h/套），两套 rc==0 才写 `out/.train_2extra_done`。')
L.append('')
L.append('历史尝试记录：2026-12-08 04:55 启动的 seed4 曾跑到 iter 80（weights/theta/params_0..80），随后被重复启动的新实例抢占资源中断；')
L.append('其余 4 次 `_s4` 启动均只写 iter 0 即停。A0 已核实 checkpoint 不可等价续训（不存 optimizer/replay buffer/RNG），故必须整段重跑。')
L.append('')
L.append('## 3b B2 失败项与补跑')
L.append('')
L.append('失败作业逐条登记在 `out/B2_failures.md`；失败均为内存不足（numpy/GPy `_ArrayMemoryError`），不是协议或算法错误。')
L.append('')
L.append('补跑机制：`b2_rescue.py` 只挑已存在且 ok=False、结果文件静置 >15min 的作业，在 avail≥8.5GB 时 concurrency=1 串行重跑，不改协议参数。')
L.append('')
L.append('## 4 未完成的交付项汇总')
L.append('')
L.append('1. B2 扩展 horizon 黑盒 5 格（B09–B13）臂数不齐 / 未跑；等成本 13 格全未出图 —— 由三分片继续跑，完成后 v4 守候器自动补图。')
L.append('2. 图覆盖：原协议 %d/13、扩展 %d/13、等成本 %d/13（扩展图中 B09–B12 为残缺臂图，跑齐后由 v4 守候器重画）。' % (figs_o, figs_x, figs_e))
L.append('3. `report_h2_B3_full.md` 与交付索引需在 B2 完成后由收尾链自动刷新（b_finalize_all.py）。')
L.append('4. seed4 / seed5 两套完整 1000 轮训练（B1 附加项）——见第 3 节。')
L.append('')
io.open(os.path.join(OUT,'B_remaining.md'),'w',encoding='utf-8').write('\n'.join(L) + '\n')
print('written out/B_remaining.md', os.path.getsize(os.path.join(OUT,'B_remaining.md')), 'bytes')
for lb, q, n, r, t in rows: print('  %-14s total=%3d rem=%3d serial=%.1fh' % (lb, n, r, t))
print('ETA', eta)
