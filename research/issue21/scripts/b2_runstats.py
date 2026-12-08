# -*- coding: utf-8 -*-
"""统计 B1/B2 全量运行开销（Issue #21 C 节要求：成功/失败/未运行数与开销）。
读 out/b1/*.json 与 out/b2/*.json，按 (kind,af) 汇总 ok/fail、wall_s、episode-step 数。
同时读四份 B2 队列清单给出未运行数。输出 out/B_runstats.md + .json。"""
import io, json, os, glob, collections, re

HERE = r'D:/RCAIDE/research/fsaf_reproduction'
OUTD = os.path.join(HERE, 'out')


def scan(dirp, pref):
    recs = []
    for p in sorted(glob.glob(os.path.join(dirp, pref + '_*.json'))):
        b = os.path.basename(p)
        if b.endswith('_paired.json'):
            continue
        if pref == 'b1' and not (b.startswith('b1_gp_') or b.startswith('b1_bb_')):
            continue
        try:
            d = json.load(io.open(p, encoding='utf-8'))
        except Exception:
            continue
        recs.append(d)
    return recs


def agg(recs):
    g = collections.defaultdict(lambda: {'n': 0, 'ok': 0, 'fail': 0, 'wall': 0.0, 'eps': 0})
    for d in recs:
        k = (d.get('kind'), d.get('af'))
        s = g[k]
        s['n'] += 1
        if d.get('ok'):
            s['ok'] += 1
            s['wall'] += float(d.get('wall_s') or 0)
            s['eps'] += int(d.get('T') or 0) * int(d.get('n_episodes') or 0)
        else:
            s['fail'] += 1
    return g


def loadq(nm):
    p = os.path.join(OUTD, nm)
    if not os.path.exists(p):
        return []
    return json.load(io.open(p, encoding='utf-8'))


def main():
    b1 = scan(os.path.join(OUTD, 'b1'), 'b1')
    b2 = scan(os.path.join(OUTD, 'b2'), 'b2x') + scan(os.path.join(OUTD, 'b2'), 'b2e')
    L = []
    A = L.append
    A('# B1 / B2 运行开销统计')
    A('')
    A('全部数字由 `b2_runstats.py` 从结果 JSON 自动汇总。`wall` 为单作业实测墙钟（含并发争抢），非串行工时。')
    A('')
    for nm, recs in (('B1（原论文预算）', b1), ('B2（extended + equal_cost）', b2)):
        A('## %s' % nm)
        A('')
        A('| 任务类型 | 臂 | 运行数 | 成功 | 失败 | 成功作业 wall 合计 (h) | episode-step |')
        A('|---|---|---|---|---|---|---|')
        g = agg(recs)
        tot = {'n': 0, 'ok': 0, 'fail': 0, 'wall': 0.0, 'eps': 0}
        for k in sorted(g, key=lambda x: (str(x[0]), str(x[1]))):
            s = g[k]
            A('| %s | %s | %d | %d | %d | %.2f | %d |' % (k[0], k[1], s['n'], s['ok'], s['fail'], s['wall'] / 3600.0, s['eps']))
            for q in tot:
                tot[q] += s[q]
        A('| **合计** | - | **%d** | **%d** | **%d** | **%.2f** | **%d** |' % (
            tot['n'], tot['ok'], tot['fail'], tot['wall'] / 3600.0, tot['eps']))
        A('')
    A('## B2 未运行数')
    A('')
    A('| 队列 | 条目 | 已 ok | 未运行 |')
    A('|---|---|---|---|')
    for nm in ('_b2r_x_gp.json', '_b2r_x_bb.json', '_b2r_e_gp.json', '_b2r_e_bb.json'):
        qs = loadq(nm)
        if not qs:
            continue
        nok = 0
        for j in qs:
            p = os.path.join(HERE, j['out'])
            if os.path.exists(p):
                try:
                    if json.load(io.open(p, encoding='utf-8')).get('ok'):
                        nok += 1
                except Exception:
                    pass
        A('| %s | %d | %d | %d |' % (nm, len(qs), nok, len(qs) - nok))
    A('')
    txt = chr(10).join(L)
    io.open(os.path.join(OUTD, 'B_runstats.md'), 'w', encoding='utf-8').write(txt)
    json.dump({'b1': len(b1), 'b2': len(b2)}, io.open(os.path.join(OUTD, 'B_runstats.json'), 'w'))
    print('[ok] out/B_runstats.md %d chars | b1=%d b2=%d' % (len(txt), len(b1), len(b2)))


if __name__ == '__main__':
    main()