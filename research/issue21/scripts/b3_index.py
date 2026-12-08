# -*- coding: utf-8 -*-
"""B3 最终索引：13 格 x 三类图（original / extended / equal_cost）完成情况表。
输出 out/b3_index.md + out/b3_index.json"""
import os, io, json, csv

HERE = 'D:/RCAIDE/research/fsaf_reproduction'
B1D = os.path.join(HERE, 'out', 'b1')
B2D = os.path.join(HERE, 'out', 'b2')
FIGD = 'D:/RCAIDE/research/fsaf_benchmark_extended/out/fig'
NAME = [('B01','Matern-3/2 3D','gp'),('B02','Matern-3/2 5D','gp'),('B03','RBF 3D','gp'),('B04','RBF 5D','gp'),
        ('B05','SM[0.2,0.4,0.8] 3D','gp'),('B06','SM[0.2,0.4,0.8] 5D','gp'),
        ('B07','SM[0.3,0.6,0.9] 3D','gp'),('B08','SM[0.3,0.6,0.9] 5D','gp'),
        ('B09','Styblinski-Tang 2D','bb'),('B10','Eggholder 2D','bb'),('B11','Ackley 2D','bb'),
        ('B12','Dixon-Price 7D','bb'),('B13','Powell 10D','bb')]
NEED = {'gp': 7, 'bb': 8}


def arms_done(kind, idx):
    ARMS = ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES','TAF-ME']
    n = 0
    for a in ARMS:
        p = os.path.join(B1D, 'b1_%s_%d_%s.json' % (kind, idx, a))
        if os.path.exists(p):
            try:
                if json.load(io.open(p, encoding='utf-8')).get('ok'): n += 1
            except Exception: pass
    return n


def b2_arms(kind, idx, mode):
    n = 0
    pref = ('b2x_' if mode == 'extended' else 'b2e_') + ('%s_%d_' % (kind, idx))
    for p in os.listdir(B2D) if os.path.isdir(B2D) else []:
        if p.startswith(pref) and p.endswith('.json'):
            try:
                if json.load(io.open(os.path.join(B2D, p), encoding='utf-8')).get('ok'): n += 1
            except Exception: pass
    return n


def main():
    rows = []
    L = ['| 图号 | 函数 | 维/族 | 臂数(需求) | 原协议图 | 扩展图 | 等成本图 | 完成度 |',
         '|---|---|---|---|---|---|---|---|']
    for code, nm, kind in NAME:
        idx = int(code[1:]) - 1
        idx = {'B01':0,'B02':1,'B03':2,'B04':3,'B05':6,'B06':7,'B07':4,'B08':5,
               'B09':0,'B10':1,'B11':2,'B12':3,'B13':4}[code]
        na = arms_done(kind, idx)
        need = NEED[kind]
        o_png = os.path.exists(os.path.join(FIGD, '%s_original.png' % code))
        o_md = os.path.exists(os.path.join(B1D, '%s_summary.md' % code))
        e_arm = b2_arms(kind, idx, 'extended')
        c_arm = b2_arms(kind, idx, 'equal_cost')
        e_png = os.path.exists(os.path.join(FIGD, '%s_extended.png' % code)) and e_arm >= need
        c_png = os.path.exists(os.path.join(FIGD, '%s_equal_cost.png' % code)) and c_arm >= need
        def m(x): return 'OK' if x else '—'
        full = (na >= need) and o_png and o_md and e_png and c_png
        rows.append({'code': code, 'name': nm, 'kind': kind, 'arms': na, 'need': need,
                     'original': o_png and o_md, 'extended': e_png, 'equal_cost': c_png,
                     'extended_arms': e_arm, 'equal_cost_arms': c_arm, 'complete': full})
        def mm(ok, arm):
            if ok:
                return 'OK'
            if arm:
                return 'PARTIAL(%d/%d)' % (arm, need)
            return chr(8212)
        L.append('| %s | %s | %s | %d(%d) | %s | %s | %s | %s |' % (
            code, nm, 'GP' if kind=='gp' else 'BB', na, need,
            m(o_png and o_md), mm(e_png, e_arm), mm(c_png, c_arm), '完成' if full else ('原协议完成' if na>=need and o_png and o_md else '进行中')))
    nfull = sum(1 for r in rows if r['complete'])
    L.append('')
    L.append('**汇总：13/13 中完全完成 %d 格（三类图齐）**；原协议图完成 %d 格。' % (
        nfull, sum(1 for r in rows if r['original'])))
    txt = '\n'.join(L)
    io.open(os.path.join(HERE, 'out/b3_index.md'), 'w', encoding='utf-8').write(txt)
    io.open(os.path.join(HERE, 'out/b3_index.json'), 'w', encoding='utf-8').write(
        json.dumps({'rows': rows, 'n_complete': nfull}, indent=1, ensure_ascii=False))
    print(txt)


if __name__ == '__main__':
    main()