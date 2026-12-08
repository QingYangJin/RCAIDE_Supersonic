# -*- coding: utf-8 -*-
"""核对 B2 三个分片队列是否覆盖全部缺口 (kind,idx,af,mode)。"""
import os, io, json, glob
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
B2D = os.path.join(OUT, 'b2')
CELLS = [('B01','gp',0),('B02','gp',1),('B03','gp',2),('B04','gp',3),('B05','gp',6),('B06','gp',7),('B07','gp',4),('B08','gp',5),
         ('B09','bb',0),('B10','bb',1),('B11','bb',2),('B12','bb',3),('B13','bb',4)]
GP7 = ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES']
BB8 = ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES','TAF-ME']
EQ7 = ['FSAF','iclr2020_MetaBO','EI','PI','GP-UCB','MES','TAF-ME']
def ok(p):
    if not os.path.exists(p): return False
    try: return bool(json.load(io.open(p, encoding='utf-8')).get('ok'))
    except Exception: return False
def key_of(args):
    d = {}
    i = 0
    while i < len(args)-1:
        if args[i].startswith('--'): d[args[i][2:]] = args[i+1]; i += 2
        else: i += 1
    return d
def jobkey(j):
    d = key_of(j['args'])
    return (d.get('kind'), int(d.get('idx')), d.get('af'))
q = {}
for fn in ['_b2q_tafme2.json','_b2q_ext_rest.json','_b2q_eq_rest.json']:
    p = os.path.join(OUT, fn)
    if not os.path.exists(p): print('[miss]', fn); continue
    js = json.load(io.open(p, encoding='utf-8'))
    for j in js:
        k = jobkey(j)
        q.setdefault(k, []).append((fn, j.get('out')))
need = []
for code, kind, idx in CELLS:
    arms = GP7 if kind=='gp' else BB8
    for a in arms:
        p = os.path.join(B2D, 'b2x_%s_%d_%s.json' % (kind, idx, a))
        if not ok(p): need.append(('extended', kind, idx, a, code))
    for a in EQ7:
        p = os.path.join(B2D, 'b2e_%s_%d_%s.json' % (kind, idx, a))
        if not ok(p): need.append(('equal_cost', kind, idx, a, code))
print('need (缺口) =', len(need), ' queue items =', sum(len(v) for v in q.values()))
cov = 0; miss = []
for mode, kind, idx, a, code in need:
    lst = q.get((kind, idx, a))
    if not lst: miss.append((mode, code, kind, idx, a)); continue
    hit = False
    for fn, outp in lst:
        pref = 'b2x_' if mode=='extended' else 'b2e_'
        if outp and os.path.basename(outp).startswith(pref): hit = True
    if hit: cov += 1
    else: miss.append((mode, code, kind, idx, a))
print('covered =', cov, '/', len(need))
if miss:
    print('UNCOVERED:')
    for m in miss[:40]: print('  ', m)
else: print('ALL COVERED')