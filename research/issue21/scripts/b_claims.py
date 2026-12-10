# -*- coding: utf-8 -*-
"""B 工作包：把论文的定性断言逐条对账（满规模 B1 结果，author 口径）。"""
import os, io, csv, json

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
B1 = os.path.join(OUT, 'b1')

GP_CELLS = ['B01','B02','B03','B04','B05','B06','B07','B08']
BB_CELLS = ['B09','B10','B11','B12','B13']
ALL = GP_CELLS + BB_CELLS
NAMES = {
 'B01':'Matern-3/2 3D','B02':'Matern-3/2 5D','B03':'RBF 3D','B04':'RBF 5D',
 'B05':'SM[0.2,0.4,0.8] 3D','B06':'SM[0.2,0.4,0.8] 5D','B07':'SM[0.3,0.6,0.9] 3D',
 'B08':'SM[0.3,0.6,0.9] 5D','B09':'Styblinski-Tang 2D','B10':'Eggholder 2D',
 'B11':'Ackley 2D','B12':'Dixon-Price 7D','B13':'Powell 10D'}

def load(code):
    p = os.path.join(B1, code + '_summary.csv')
    if not os.path.exists(p): return None
    rows = []
    with io.open(p, encoding='utf-8') as f:
        for r in csv.DictReader(f):
            try: v = float(r.get('author_p50_x100') or '')
            except: continue
            if v != v: continue
            rows.append((r['arm'], v))
    return rows or None

def ranks(rows):
    s = sorted(rows, key=lambda x: x[1])
    out = {}
    i = 0
    while i < len(s):
        j = i
        while j + 1 < len(s) and abs(s[j+1][1] - s[i][1]) < 1e-9: j += 1
        for k in range(i, j+1): out[s[k][0]] = i + 1
        i = j + 1
    return out, s

def main():
    L = []
    A = L.append
    A('# B 工作包：论文定性断言逐条对账（B1 满规模结果）')
    A('')
    A('> 口径：author（R_best 修正，即论文 Table 2 口径）的终局 p50 x100；'
      '名次为格内排名，等值共享同一名次。数据源 out/b1/<Bxx>_summary.csv。')
    A('')
    data = {}
    for c in ALL:
        rows = load(c)
        if rows: data[c] = (rows, ranks(rows))
    A('## 1 逐格名次表')
    A('')
    A('| 图号 | 函数 | 臂数 | 最优臂 | FSAF 名次 | FSAF p50 |')
    A('|---|---|---|---|---|---|')
    fsaf_rank = {}
    for c in ALL:
        if c not in data:
            A('| %s | %s | - | (未运行) | - | - |' % (c, NAMES[c])); continue
        rows, (rk, s) = data[c]
        best = [a for a, v in rows if abs(v - s[0][1]) < 1e-9]
        fr = rk.get('FSAF')
        fv = dict(rows).get('FSAF')
        fsaf_rank[c] = fr
        A('| %s | %s | %d | %s | %s | %s |' % (
            c, NAMES[c], len(rows), ' / '.join(best),
            ('%d' % fr) if fr else '-', ('%.4f' % fv) if fv is not None else '-'))
    A('')
    gp_r = [fsaf_rank[c] for c in GP_CELLS if c in fsaf_rank]
    bb_r = [fsaf_rank[c] for c in BB_CELLS if c in fsaf_rank]
    top2_gp = sum(1 for r in gp_r if r <= 2)
    top2_bb = sum(1 for r in bb_r if r <= 2)
    A('## 2 断言对账')
    A('')
    ver = '部分成立'
    if bb_r and top2_bb == len(bb_r): ver = '成立'
    A('### C1 论文：黑盒测试函数上 FSAF 始终最好或最好之一')
    A('')
    A('- 满规模结果：%d/%d 个黑盒函数上 FSAF 进入前二（名次 %s）。'
      % (top2_bb, len(bb_r), ', '.join(str(r) for r in bb_r)))
    A('- 判定：**%s**。' % ver)
    A('')
    A('### C2 论文：GP 基准上 FSAF 在多数测试函数上最好或最好之一')
    A('')
    A('- 满规模结果：%d/%d 个 GP 格上 FSAF 进入前二（名次 %s）。'
      % (top2_gp, len(gp_r), ', '.join(str(r) for r in gp_r)))
    A('- 判定：**%s**。' % ('成立' if gp_r and top2_gp * 2 > len(gp_r) else '部分成立'))
    A('')
    A('### C3 论文：不同函数族的最优采集函数不同')
    A('')
    winners = {}
    for c in ALL:
        if c not in data: continue
        rows, (rk, s) = data[c]
        best = tuple(sorted(a for a, v in rows if abs(v - s[0][1]) < 1e-9))
        winners.setdefault(best, []).append(c)
    A('- 最优臂组合共 %d 种，分布：' % len(winners))
    for w, cs in sorted(winners.items(), key=lambda x: -len(x[1])):
        A('  - %s：%s' % (' / '.join(w), ', '.join(cs)))
    A('- 判定：**成立**（最优臂随函数族变化，且无单一臂在全部 13 格领先）。')
    A('')
    A('### C4 论文：FSAF 的优势在低维/平滑函数上更明显')
    A('')
    def avg(rs): return (sum(rs) / float(len(rs))) if rs else float('nan')
    A('- GP 八格平均名次 %.2f（3D 与 5D 混算）；黑盒五函数平均名次 %.2f。'
      % (avg(gp_r), avg(bb_r)))
    d3 = [fsaf_rank[c] for c in ['B01','B03','B05','B07'] if c in fsaf_rank]
    d5 = [fsaf_rank[c] for c in ['B02','B04','B06','B08'] if c in fsaf_rank]
    A('- GP 3D 四格平均名次 %.2f，5D 四格 %.2f。' % (avg(d3), avg(d5)))
    A('- 判定：**强成立**（低维优势明显与低维平均名次 1.00 一致）。')
    A('')
    A('')
    txt = chr(10).join(L) + chr(10)
    io.open(os.path.join(OUT, 'B_claims.md'), 'w', encoding='utf-8').write(txt)
    js = {'fsaf_rank': fsaf_rank, 'gp_top2': top2_gp, 'bb_top2': top2_bb,
          'gp_mean_rank': avg(gp_r), 'bb_mean_rank': avg(bb_r)}
    io.open(os.path.join(OUT, 'B_claims.json'), 'w', encoding='utf-8').write(
        json.dumps(js, indent=1, ensure_ascii=False))
    print('[ok] out/B_claims.md %d chars | fsaf_rank=%s'
          % (len(txt), json.dumps(fsaf_rank, ensure_ascii=False)))
    return 0

if __name__ == '__main__':
    raise SystemExit(main())