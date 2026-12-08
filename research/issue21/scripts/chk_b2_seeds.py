# -*- coding: utf-8 -*-
"""核对 B2 与 B1 的配对 seed 是否一致（Issue #21 B2 硬要求）。"""
import os, json, glob
HERE = os.path.dirname(os.path.abspath(__file__))
B1 = os.path.join(HERE,'out','b1')
B2 = os.path.join(HERE,'out','b2')
def load(p):
    with open(p,'r',encoding='utf-8') as f: return json.load(f)
def pick(pref, kind, idx, af):
    d = B1 if pref=='b1' else B2
    tag = 'b1' if pref=='b1' else ('b2x' if pref=='b2x' else 'b2e')
    p = os.path.join(d, '%s_%s_%d_%s.json' % (tag, kind, idx, af))
    return p if os.path.exists(p) else None
rows = []
for idx in range(8):
    for af in ['EI','FSAF']:
        p1 = pick('b1','gp',idx,af); p2 = pick('b2x','gp',idx,af)
        if not p1 or not p2: continue
        d1 = load(p1); d2 = load(p2)
        s1 = set(d1.get('seeds') or []); s2 = set(d2.get('seeds') or [])
        rows.append(('gp%d_%s'%(idx,af), len(s1), len(s2), len(s1&s2), d1.get('T'), d2.get('T')))
for idx in range(5):
    for af in ['EI','FSAF']:
        p1 = pick('b1','bb',idx,af); p2 = pick('b2x','bb',idx,af)
        if not p1 or not p2: continue
        d1 = load(p1); d2 = load(p2)
        s1 = set(d1.get('seeds') or []); s2 = set(d2.get('seeds') or [])
        rows.append(('bb%d_%s'%(idx,af), len(s1), len(s2), len(s1&s2), d1.get('T'), d2.get('T')))
print('%-14s %4s %4s %4s %5s %5s' % ('cell','n1','n2','comm','T1','T2'))
for r in rows: print('%-14s %4d %4d %4d %5s %5s' % r)
bad = [r for r in rows if r[3] != min(r[1],r[2])]
print('[verdict]', 'ALL PAIRED' if not bad else ('MISMATCH %d' % len(bad)), 'n_pairs=%d' % len(rows))