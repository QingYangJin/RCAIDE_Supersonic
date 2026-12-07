# -*- coding: utf-8 -*-
"""B 工作包总状态面板：B1 13 格 / B2 四批 / B3 三类图 / 后台作业。
输出 out/B_status.md + out/B_status.json"""
import os, io, json, glob, time

H = 'D:/RCAIDE/research/fsaf_reproduction'
B1 = os.path.join(H, 'out', 'b1')
B2 = os.path.join(H, 'out', 'b2')
FIG = 'D:/RCAIDE/research/fsaf_benchmark_extended/out/fig'

CELLS = [('B01','gp',0,'Matern-3/2 3D',7),('B02','gp',1,'Matern-3/2 5D',7),
         ('B03','gp',2,'RBF 3D',7),('B04','gp',3,'RBF 5D',7),
         ('B05','gp',6,'SM[0.2,0.4,0.8] 3D',7),('B06','gp',7,'SM[0.2,0.4,0.8] 5D',7),
         ('B07','gp',4,'SM[0.3,0.6,0.9] 3D',7),('B08','gp',5,'SM[0.3,0.6,0.9] 5D',7),
         ('B09','bb',0,'Styblinski-Tang 2D',8),('B10','bb',1,'Eggholder 2D',8),
         ('B11','bb',2,'Ackley 2D',8),('B12','bb',3,'Dixon-Price 7D',8),('B13','bb',4,'Powell 10D',8)]
GP = ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES']
BB = GP + ['TAF-ME']


def cnt_json(d, pref):
    n = 0
    for p in glob.glob(os.path.join(d, pref + '*.json')):
        try:
            if json.load(io.open(p, encoding='utf-8')).get('ok'): n += 1
        except Exception: pass
    return n


def main():
    rows = []
    L = ['# B 工作包状态面板', '', '生成 %s' % time.strftime('%Y-%m-%d %H:%M:%S'), '']
    L += ['## B1 原论文预算（13 格）', '',
          '| 图号 | 函数 | 臂 | B1 图 | B2 扩展 | B2 等成本 |', '|---|---|---|---|---|---|']
    for code, kind, idx, nm, need in CELLS:
        arms = GP if kind == 'gp' else BB
        got = 0
        for a in arms:
            p = os.path.join(B1, 'b1_%s_%d_%s.json' % (kind, idx, a))
            if os.path.exists(p):
                try:
                    if json.load(io.open(p, encoding='utf-8')).get('ok'): got += 1
                except Exception: pass
        o = os.path.exists(os.path.join(FIG, code + '_original.png'))
        e = os.path.exists(os.path.join(FIG, code + '_extended.png'))
        c = os.path.exists(os.path.join(FIG, code + '_equal_cost.png'))
        rows.append({'code': code, 'name': nm, 'arms': got, 'need': need,
                     'b1': o, 'ext': e, 'eq': c})
        L.append('| %s | %s | %d/%d | %s | %s | %s |' % (code, nm, got, need,
                 'OK' if o else '—', 'OK' if e else '—', 'OK' if c else '—'))
    L.append('')
    n1 = sum(1 for r in rows if r['arms'] >= r['need'])
    L.append('B1 臂齐: **%d/13**；原协议图: **%d/13**；扩展图: **%d/13**；等成本图: **%d/13**' % (
        n1, sum(1 for r in rows if r['b1']), sum(1 for r in rows if r['ext']), sum(1 for r in rows if r['eq'])))
    # B2 批次
    L += ['', '## B2 四批', '']
    for name, pref, total in [('b2x_gp（扩展 GP T=200）', 'b2_gp_', 64),
                              ('b2x_bb（扩展 BB T=160）', 'b2_bb_', 40),
                              ('b2e_gp（等成本 GP）', 'b2e_gp_', 56),
                              ('b2e_bb（等成本 BB）', 'b2e_bb_', 35)]:
        L.append('- %s: **%d/%d**' % (name, cnt_json(B2, pref), total))
    # 标记
    L += ['', '## 里程碑标记', '']
    for m in ['.b1_done_B01','.b1_done_B02','.b1_done_B03','.b1_done_B04','.b1_done_B05',
              '.b1_done_B06','.b1_done_B07','.b1_done_B08','.b1_done_B09','.b1_done_B10',
              '.b1_done_B11','.b1_done_B12','.b1_done_B13','.b1_all_done','.b2_all_done']:
        L.append('- %s: %s' % (m, 'OK' if os.path.exists(os.path.join(H, 'out', m)) else '—'))
    txt = '\n'.join(L)
    io.open(os.path.join(H, 'out', 'B_status.md'), 'w', encoding='utf-8').write(txt)
    io.open(os.path.join(H, 'out', 'B_status.json'), 'w', encoding='utf-8').write(
        json.dumps({'rows': rows, 'ts': time.strftime('%Y-%m-%d %H:%M:%S')}, indent=1, ensure_ascii=False))
    print(txt)


if __name__ == '__main__':
    main()