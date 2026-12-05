# -*- coding: utf-8 -*-
"""为已跑完但登记失败的 seed 目录补快照与登记（不重训）。"""
import io, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import a1_seed_sweep as S

HERE = os.path.dirname(os.path.abspath(__file__))
LOGROOT = os.path.join(HERE, 'fsaf_src', 'fsaf', 'log', 'FSAF-GP-v0')
OUT = os.path.join(HERE, 'out', 'a1_seed_sweep.json')
ITER = 100

MAP = {1: '2026-12-06-01-21-03', 2: '2026-12-06-02-22-10', 3: '2026-12-06-03-25-15'}

def max_stat(d):
    ns = []
    for f in os.listdir(d):
        if f.startswith('stats_') and f[6:].isdigit():
            ns.append(int(f[6:]))
    return max(ns) if ns else None

res = json.load(io.open(OUT, encoding='utf-8')) if os.path.exists(OUT) else []
by = {r['seed']: r for r in res}
for sd, name in sorted(MAP.items()):
    d = os.path.join(LOGROOT, name)
    if not os.path.isdir(d):
        print('[skip] seed %d dir missing %s' % (sd, name)); continue
    ms = max_stat(d)
    last = ITER - 1
    want = os.path.join(d, 'weights_%d' % last)
    if ms != last or not os.path.exists(want):
        print('[wait] seed %d max_stat=%s (need %d)' % (sd, ms, last)); continue
    rec = by.get(sd)
    if rec is None:
        rec = {'seed': sd, 'iters': ITER, 'tag': 'seed%d_%04d' % (sd, ITER)}
        res.append(rec); by[sd] = rec
    rec['logpath'] = d
    rec['ok'] = True
    rec['rc'] = rec.get('rc', 0)
    rec.pop('err', None)
    rec['manifest'] = S.snapshot(d, rec['tag'], last)
    print('[fixed] seed %d -> %s ok=True (%d files)' % (sd, rec['tag'], len(rec['manifest']['files'])))

json.dump(res, io.open(OUT, 'w', encoding='utf-8'), indent=1, ensure_ascii=False)
print('[json]', [(r['seed'], r.get('ok'), bool(r.get('logpath'))) for r in res])