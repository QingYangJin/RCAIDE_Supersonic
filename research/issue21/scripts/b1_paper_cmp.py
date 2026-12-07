# -*- coding: utf-8 -*-
"""逐格论文 vs 复现对照（author 口径 p50），两个论文节点各算一次 Spearman 与最优臂一致性。"""
import os, io, json, csv
HERE = 'D:/RCAIDE/research/fsaf_reproduction'
B1D = os.path.join(HERE, 'out', 'b1')
PAP = json.loads(io.open(os.path.join(HERE, 'out/paper_table2.json'), encoding='utf-8').read())
NAME = {'B01':'Matern-3/2 3D','B02':'Matern-3/2 5D','B03':'RBF 3D','B04':'RBF 5D',
        'B05':'SM[0.2,0.4,0.8] 3D','B06':'SM[0.2,0.4,0.8] 5D',
        'B07':'SM[0.3,0.6,0.9] 3D','B08':'SM[0.3,0.6,0.9] 5D'}
AF = ['FSAF','MetaBO','MetaBO-T','EI','PI','GP-UCB','MES']
AMAP = {'iclr2020_MetaBO':'MetaBO'}


def repro(code):
    p = os.path.join(B1D, '%s_summary.csv' % code)
    if not os.path.exists(p): return None
    with io.open(p, encoding='utf-8', newline='') as f:
        rs = list(csv.DictReader(f))
    d = {}
    for r in rs:
        k = AMAP.get(r['arm'], r['arm'])
        if k in AF: d[k] = r
    return d


def ranks(v):
    order = sorted(range(len(v)), key=lambda i: v[i])
    rk = [0.0]*len(v)
    i = 0
    while i < len(order):
        j = i
        while j+1 < len(order) and abs(v[order[j+1]] - v[order[i]]) < 1e-12: j += 1
        avg = (i + j) / 2.0 + 1
        for t in range(i, j+1): rk[order[t]] = avg
        i = j + 1
    return rk


def spearman(a, b):
    ra, rb = ranks(a), ranks(b)
    n = len(a); m = (n+1)/2.0
    num = sum((ra[i]-m)*(rb[i]-m) for i in range(n))
    da = sum((ra[i]-m)**2 for i in range(n))**0.5
    db = sum((rb[i]-m)**2 for i in range(n))**0.5
    return num/(da*db) if da*db else float('nan')


def get50(x):
    if x is None: return None
    if isinstance(x, dict): return x.get('50') or x.get(50)
    return None


def main():
    L = []
    L.append('| 图号 | 函数 | 论文节点 | 论文 p50 (7 臂) | 复现 p50 (7 臂) | 论文最优 | 复现最优 | rho@步1 | rho@步2 |')
    L.append('|---|---|---|---|---|---|---|---|---|')
    agree1 = agree2 = 0; n1 = n2 = 0; rhos = []
    detail = []
    for code in ['B01','B02','B03','B04','B05','B06','B07','B08']:
        d = repro(code)
        dim3 = code in ('B01','B03','B05','B07')
        s1, s2 = (25, 50) if dim3 else (50, 100)
        if d is None:
            L.append('| %s | %s | %d/%d | — | （无数据） | — | — | — | — |' % (code, NAME[code], s1, s2))
            continue
        p1 = [(get50(PAP[code][a]) or [None])[0] for a in AF]
        p2 = [(get50(PAP[code][a]) or [None, None])[1] for a in AF]
        r1 = [float(d[a]['author_p50_s%d' % s1]) if (a in d and d[a].get('author_p50_s%d' % s1)) else None for a in AF]
        r2 = [float(d[a]['author_p50_s%d' % s2]) if (a in d and d[a].get('author_p50_s%d' % s2)) else None for a in AF]
        m1 = [i for i in range(len(AF)) if p1[i] is not None and r1[i] is not None]
        m2 = [i for i in range(len(AF)) if p2[i] is not None and r2[i] is not None]
        rho1 = spearman([p1[i] for i in m1], [r1[i] for i in m1]) if len(m1) >= 3 else float('nan')
        rho2 = spearman([p2[i] for i in m2], [r2[i] for i in m2]) if len(m2) >= 3 else float('nan')
        pb1 = AF[min(m1, key=lambda i: p1[i])] if m1 else '—'
        rb1 = AF[min(m1, key=lambda i: r1[i])] if m1 else '—'
        pb2 = AF[min(m2, key=lambda i: p2[i])] if m2 else '—'
        rb2 = AF[min(m2, key=lambda i: r2[i])] if m2 else '—'
        if m1: n1 += 1; agree1 += int(pb1 == rb1)
        if m2: n2 += 1; agree2 += int(pb2 == rb2)
        rhos += [x for x in (rho1, rho2) if x == x]
        ps = ' / '.join('%.2f' % x for x in p1 if x is not None)
        rs = ' / '.join('%.4f' % x for x in r1 if x is not None)
        L.append('| %s | %s | %d/%d | %s | %s | %s | %s | %.3f | %.3f |' % (
            code, NAME[code], s1, s2, ps, rs, pb1, rb1, rho1, rho2))
        detail.append({'code': code, 'name': NAME[code], 'nodes': [s1, s2],
                       'paper': {a: get50(PAP[code][a]) for a in AF},
                       'repro': {a: [r1[i], r2[i]] for i, a in enumerate(AF)},
                       'best': [pb1, rb1, pb2, rb2], 'rho': [rho1, rho2]})
    txt = '\n'.join(L)
    io.open(os.path.join(HERE, 'out/b1_paper_cmp.md'), 'w', encoding='utf-8').write(txt)
    print(txt)
    print()
    print('最优臂一致: 步1 %d/%d, 步2 %d/%d' % (agree1, n1, agree2, n2))
    print('Spearman 均值: %.4f (n=%d)' % (sum(rhos)/len(rhos), len(rhos)))
    io.open(os.path.join(HERE, 'out/b1_paper_cmp.json'), 'w', encoding='utf-8').write(
        json.dumps({'detail': detail, 'agree': [agree1, n1, agree2, n2],
                    'rho_mean': sum(rhos)/len(rhos)}, indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()