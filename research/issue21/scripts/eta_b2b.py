# -*- coding: utf-8 -*-
"""B2 剩余作业的粗粒度 ETA：基于已完成作业的实测 wall 中位数。"""
import os, io, json, statistics, time
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
B2D = os.path.join(OUT, 'b2')
Q = ['_b2q_tafme2.json', '_b2q_ext_rest.json', '_b2q_eq_rest.json']
def key_of(args):
    d = {}; i = 0
    while i < len(args)-1:
        if args[i].startswith('--'): d[args[i][2:]] = args[i+1]; i += 2
        else: i += 1
    return d
walls = {}
for fn in os.listdir(B2D):
    if not fn.endswith('.json') or fn.endswith('_paired.json'): continue
    try: d = json.load(io.open(os.path.join(B2D, fn), encoding='utf-8'))
    except Exception: continue
    if not d.get('ok') or not d.get('wall_s'): continue
    k = (d.get('kind'), d.get('af'))
    walls.setdefault(k, []).append(float(d['wall_s']))
med = {k: statistics.median(v) for k, v in walls.items()}
print('measured median wall per (kind,af), n:');
for k in sorted(med): print('   %-4s %-18s n=%-3d median=%.0f s' % (k[0], k[1], len(walls[k]), med[k]))
tot = 0.0; rows = []
for fn in Q:
    p = os.path.join(OUT, fn)
    if not os.path.exists(p): continue
    js = json.load(io.open(p, encoding='utf-8'))
    s = 0.0; n = 0
    for j in js:
        d = key_of(j['args'])
        est = med.get((d.get('kind'), d.get('af')), 3600.0)
        s += est; n += 1
    rows.append((fn, n, s)); tot += s
print('');
for fn, n, s in rows: print('%-24s pending=%-3d serial=%.1f h' % (fn, n, s/3600.0))
print('TOTAL pending=%d serial=%.1f h' % (sum(r[1] for r in rows), tot/3600.0))
print('with 10 concurrent processes (but per-shard):');
for fn, n, s in rows: print('   %-24s -> %.1f h at conc 4' % (fn, s/3600.0/4))
print('now =', time.strftime('%H:%M:%S'))