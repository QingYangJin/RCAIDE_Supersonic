# -*- coding: utf-8 -*-
"""B2 extended 已完成格的中间汇总：GP 8 格 T=200 与 B1 原协议 T=100 对照。"""
import os, io, csv, json
H = r'D:/RCAIDE/research/fsaf_reproduction'
B2 = os.path.join(H, 'out', 'b2')
B1 = os.path.join(H, 'out', 'b1')
CELLS = [('B01','Matern-3/2 3D','gp'),('B02','Matern-3/2 5D','gp'),('B03','RBF 3D','gp'),
         ('B04','RBF 5D','gp'),('B05','SM[0.2,0.4,0.8] 3D','gp'),('B06','SM[0.2,0.4,0.8] 5D','gp'),
         ('B07','SM[0.3,0.6,0.9] 3D','gp'),('B08','SM[0.3,0.6,0.9] 5D','gp'),
         ('B09','Styblinski-Tang 2D','bb'),('B10','Eggholder 2D','bb'),('B11','Ackley 2D','bb'),
         ('B12','Dixon-Price 7D','bb'),('B13','Powell 10D','bb')]

def rd(p):
    if not os.path.exists(p): return []
    with io.open(p, encoding='utf-8') as f:
        raw = f.read().replace('nan', 'nan')
    return list(csv.DictReader(io.StringIO(raw)))

def get(rows, arm, col):
    for r in rows:
        if r.get('arm') == arm:
            v = r.get(col, '')
            try: return float(v)
            except Exception: return None
    return None

out = []
out.append('# B2 extended（GP T=200）已完成格汇总')
out.append('')
out.append('| 格 | 函数 | 完成的臂 | T=200 归零臂数 | T=100（B1）归零臂数 | 最优臂（T=200） | 最优臂（T=100） |')
out.append('|---|---|---|---|---|---|---|')
for code, name, kind in CELLS:
    p2 = os.path.join(B2, '%s_extended_summary.csv' % code)
    p1 = os.path.join(B1, '%s_summary.csv' % code)
    r2 = rd(p2); r1 = rd(p1)
    if not r2:
        out.append('| %s | %s | (未完成) | - | - | - | - |' % (code, name))
        continue
    vals2 = []
    for r in r2:
        v = r.get('author_p50_x100') or r.get('author_p50_T')
        try: v = float(v)
        except Exception: v = None
        vals2.append((r['arm'], v))
    vals2 = [x for x in vals2 if x[1] is not None]
    z2 = sum(1 for a, v in vals2 if abs(v) < 1e-9)
    vals2.sort(key=lambda x: x[1])
    best2 = vals2[0][0] if vals2 else '-'
    vals1 = []
    for r in r1:
        v = r.get('author_p50_x100') or r.get('author_p50_T')
        try: v = float(v)
        except Exception: v = None
        if v is not None: vals1.append((r['arm'], v))
    z1 = sum(1 for a, v in vals1 if abs(v) < 1e-9) if vals1 else -1
    vals1.sort(key=lambda x: x[1])
    best1 = vals1[0][0] if vals1 else '-'
    out.append('| %s | %s | %d | %d | %d | %s | %s |' % (code, name, len(vals2), z2, z1, best2, best1))
out.append('')
io.open(os.path.join(H, 'out', 'b2_ext_mid.md'), 'w', encoding='utf-8').write(chr(10).join(out) + chr(10))
print(chr(10).join(out))