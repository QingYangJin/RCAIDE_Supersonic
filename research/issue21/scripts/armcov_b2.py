# -*- coding: utf-8 -*-
"""逐格逐臂核对 B1（原协议）与 B2（extended/equal_cost）的 arm 覆盖。"""
import os, io, json
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
B1D = os.path.join(OUT, 'b1')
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
print('%-4s %-8s %-8s %-8s' % ('cell','B1','B2x','B2e'))
tot = {'b1':0,'b2x':0,'b2e':0}
for code, kind, idx in CELLS:
    arms1 = GP7 if kind=='gp' else BB8
    n1 = sum(1 for a in arms1 if ok(os.path.join(B1D, 'b1_%s_%d_%s.json' % (kind, idx, a))))
    nx = sum(1 for a in arms1 if ok(os.path.join(B2D, 'b2x_%s_%d_%s.json' % (kind, idx, a))))
    ne = sum(1 for a in EQ7 if ok(os.path.join(B2D, 'b2e_%s_%d_%s.json' % (kind, idx, a))))
    tot['b1'] += n1; tot['b2x'] += nx; tot['b2e'] += ne
    print('%-4s %-8s %-8s %-8s' % (code, '%d/%d' % (n1, len(arms1)), '%d/%d' % (nx, len(arms1)), '%d/%d' % (ne, len(EQ7))))
print('TOTAL b1=%d/104 b2x=%d/104 b2e=%d/91' % (tot['b1'], tot['b2x'], tot['b2e']))