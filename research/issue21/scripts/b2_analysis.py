# -*- coding: utf-8 -*-
"""B2 三档对照：原协议 vs 扩展 horizon vs 等总预算。所有数字从 summary CSV 读取。"""
import os, io, csv
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
B1D = os.path.join(OUT, 'b1')
B2D = os.path.join(OUT, 'b2')
CELLS = [
 ('B01','gp',0,'Matern-3/2 3D'),('B02','gp',1,'Matern-3/2 5D'),
 ('B03','gp',2,'RBF 3D'),('B04','gp',3,'RBF 5D'),
 ('B05','gp',6,'SM[0.2,0.4,0.8] 3D'),('B06','gp',7,'SM[0.2,0.4,0.8] 5D'),
 ('B07','gp',4,'SM[0.3,0.6,0.9] 3D'),('B08','gp',5,'SM[0.3,0.6,0.9] 5D'),
 ('B09','bb',0,'Styblinski-Tang 2D'),('B10','bb',1,'Eggholder 2D'),
 ('B11','bb',2,'Ackley 2D'),('B12','bb',3,'Dixon-Price 7D'),('B13','bb',4,'Powell 10D')]
def rd(p):
    if not os.path.exists(p): return None
    with io.open(p, 'r', encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))
def num(x):
    try: return float(x)
    except Exception: return None
def rk(rows, cands):
    if not rows: return None
    h = rows[0]
    for c in cands:
        if c in h: return c
    return None
def bestarm(rows, key):
    v = []
    for r in rows or []:
        x = num(r.get(key)) if key else None
        if x is not None: v.append((x, r['arm']))
    if not v: return '\u2014'
    v.sort()
    m = v[0][0]
    names = [a for x, a in v if abs(x - m) < 1e-9]
    return ('\u5e76\u5217\uff08%s\uff09' % '/'.join(names)) if len(names) > 1 else names[0]
def zeros(rows, key):
    n = 0
    for r in rows or []:
        x = num(r.get(key)) if key else None
        if x is not None and abs(x) < 1e-9: n += 1
    return n
def perarm(rows, key, arm):
    for r in rows or []:
        if r.get('arm') == arm: return num(r.get(key)) if key else None
    return None
Z = u'\u2014'
lines = []
A = lines.append
A('# B2 \u4e09\u6863\u5bf9\u7167\u5206\u6790\uff08\u81ea\u52a8\u751f\u6210\uff09')
A('')
A('\u53e3\u5f84\uff1a\u539f\u534f\u8bae\u4e0e\u6269\u5c55 horizon \u7528 author\uff08R_best\uff09p50@T\uff1b\u7b49\u603b\u9884\u7b97\u7528 raw p50@T\uff08\u8f68\u8ff9\u4e0d\u7b49\u957f\uff0cauthor \u4e0d\u9002\u7528\uff09\u3002\u5355\u4f4d \u00d7100\u3002')
A('')
A('## 1 \u9010\u683c\uff1a\u539f\u534f\u8bae vs \u6269\u5c55 horizon')
A('')
A('| \u56fe\u53f7 | \u51fd\u6570 | \u539f\u534f\u8bae\u6700\u4f18\u81c2 | \u6269\u5c55\u6700\u4f18\u81c2 | \u539f\u534f\u8bae\u5f52\u96f6\u81c2 | \u6269\u5c55\u5f52\u96f6\u81c2 | \u81c2\u6570(\u539f/\u6269) |')
A('| --- | --- | --- | --- | --- | --- | --- |')
for code, kind, idx, name in CELLS:
    o = rd(os.path.join(B1D, '%s_summary.csv' % code))
    e = rd(os.path.join(B2D, '%s_extended_summary.csv' % code))
    ka = rk(o, ['author_p50_T', 'author_p50_x100'])
    kb = rk(e, ['author_p50_T', 'author_p50_x100'])
    on = len([r for r in (o or []) if num(r.get('raw_p50_T') or r.get('raw_p50_x100')) is not None])
    en = len([r for r in (e or []) if num(r.get('raw_p50_T')) is not None])
    A('| %s | %s | %s | %s | %d | %d | %d/%d |' % (code, name, bestarm(o, ka), bestarm(e, kb), zeros(o, ka), zeros(e, kb), on, en))
A('')
A('## 2 \u7b49\u603b\u9884\u7b97\uff08B=500 real calls\uff09vs \u6269\u5c55 horizon \u7ec8\u5c40 raw p50')
A('')
A('| \u56fe\u53f7 | \u51fd\u6570 | \u6269\u5c55 raw \u6700\u4f18\u81c2 | \u7b49\u6210\u672c raw \u6700\u4f18\u81c2 | \u7b49\u6210\u672c\u81c2\u6570 |')
A('| --- | --- | --- | --- | --- |')
for code, kind, idx, name in CELLS:
    e = rd(os.path.join(B2D, '%s_extended_summary.csv' % code))
    q = rd(os.path.join(B2D, '%s_equal_cost_summary.csv' % code))
    ke = rk(e, ['raw_p50_T', 'raw_p50_x100'])
    kq = rk(q, ['raw_p50_T', 'raw_p50_x100'])
    qn = len([r for r in (q or []) if num(r.get('raw_p50_T')) is not None])
    A('| %s | %s | %s | %s | %d |' % (code, name, bestarm(e, ke), bestarm(q, kq), qn))
A('')
A('## 3 \u8986\u76d6\u7edf\u8ba1')
A('')
n_ext = sum(1 for c, _, _, _ in CELLS if os.path.exists(os.path.join(B2D, '%s_extended_summary.csv' % c)))
n_eq = sum(1 for c, _, _, _ in CELLS if os.path.exists(os.path.join(B2D, '%s_equal_cost_summary.csv' % c)))
A('- \u6269\u5c55 horizon summary \u5b58\u5728\uff1a%d/13' % n_ext)
A('- \u7b49\u6210\u672c summary \u5b58\u5728\uff1a%d/13' % n_eq)
p = os.path.join(OUT, 'B2_analysis.md')
io.open(p, 'w', encoding='utf-8').write(u'\n'.join(lines) + u'\n')
print('[write]', p, len(lines), 'lines')
print(u'\n'.join(lines))