
# -*- coding: utf-8 -*-
"""B2 extended 汇总热力图（与 b1_heatmap.py 同口径：author p50@T）。

差异说明：
  - B1 原协议 T=100(GP)/80(BB)，B2 扩展 T=200(GP)/160(BB)
  - 主口径用 author_p50_T（R_best 逐 episode 平移后），与 b1_heatmap 可直接对比
  - 同时输出 raw 口径的附录矩阵 csv
  - 未运行的臂（B09-B13 的 TAF-ME）显式标 'n/a'，不静默留白
"""
import io, os, csv, sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
from matplotlib import rcParams
rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
rcParams['axes.unicode_minus'] = False
import matplotlib.pyplot as plt

HERE = r'D:/RCAIDE/research/fsaf_reproduction'
B2 = os.path.join(HERE, 'out', 'b2')
FIG = r'D:/RCAIDE/research/fsaf_benchmark_extended/out/fig'

CELLS = [('B01','Matern-3/2 3D','GP'),('B02','Matern-3/2 5D','GP'),('B03','RBF 3D','GP'),('B04','RBF 5D','GP'),
         ('B05','SM[.2,.4,.8] 3D','GP'),('B06','SM[.2,.4,.8] 5D','GP'),('B07','SM[.3,.6,.9] 3D','GP'),('B08','SM[.3,.6,.9] 5D','GP'),
         ('B09','Styblinski 2D','BB'),('B10','Eggholder 2D','BB'),('B11','Ackley 2D','BB'),('B12','Dixon-Price 7D','BB'),('B13','Powell 10D','BB')]
GP = ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES']
BB = GP + ['TAF-ME']
LBL = {'iclr2020_MetaBO': 'MetaBO'}


def rows(code):
    p = os.path.join(B2, '%s_extended_summary.csv' % code)
    if not os.path.exists(p):
        return {}
    out = {}
    for r in csv.DictReader(io.open(p, encoding='utf-8')):
        out[r['arm']] = r
    return out


def num(r, k):
    v = (r or {}).get(k)
    if v in (None, ''):
        return np.nan
    try:
        x = float(v)
    except Exception:
        return np.nan
    return x if x == x else np.nan


def main():
    arms = GP + ['TAF-ME']
    nC, nA = len(CELLS), len(arms)
    MA = np.full((nC, nA), np.nan)   # author p50@T
    MR = np.full((nC, nA), np.nan)   # raw p50@T
    RK = np.full((nC, nA), np.nan)   # rank
    NA = np.zeros((nC, nA), dtype=bool)  # 该格协议内但未运行

    for i, (code, nm, fam) in enumerate(CELLS):
        d = rows(code)
        legal = GP if fam == 'GP' else BB
        for j, a in enumerate(arms):
            if a not in legal:
                continue
            if a in d:
                MA[i, j] = num(d[a], 'author_p50_T')
                MR[i, j] = num(d[a], 'raw_p50_T')
            else:
                NA[i, j] = True
        finite = [(j, MA[i, j]) for j in range(nA) if MA[i, j] == MA[i, j]]
        finite.sort(key=lambda t: t[1])
        k = 0
        while k < len(finite):
            m = k
            while m + 1 < len(finite) and abs(finite[m+1][1] - finite[k][1]) < 1e-9:
                m += 1
            for q in range(k, m+1):
                RK[i, finite[q][0]] = k + 1
            k = m + 1

    fig, axes = plt.subplots(1, 2, figsize=(15.4, 6.6), gridspec_kw={'width_ratios': [1.18, 1.0]})
    labels = [LBL.get(a, a) for a in arms]
    ylabels = ['%s %s' % (c, n) for c, n, _ in CELLS]

    # ---- panel (a) author p50@T ----
    ax = axes[0]
    Mm = np.ma.masked_invalid(MA)
    vmax = np.nanmax(MA) if np.isfinite(MA).any() else 1.0
    im = ax.imshow(Mm, aspect='auto', cmap='viridis', vmin=0, vmax=vmax)
    ax.set_xticks(range(nA)); ax.set_xticklabels(labels, rotation=40, ha='right', fontsize=9)
    ax.set_yticks(range(nC)); ax.set_yticklabels(ylabels, fontsize=9)
    for i in range(nC):
        for j in range(nA):
            if MA[i, j] == MA[i, j]:
                ax.text(j, i, '%.2f' % MA[i, j], ha='center', va='center', fontsize=7,
                        color='white' if MA[i, j] > vmax * 0.55 else 'black')
            elif NA[i, j]:
                ax.text(j, i, 'n/a', ha='center', va='center', fontsize=6.5, color='0.45', style='italic')
    ax.set_title('(a) author p50@T  (x100, R$_{best}$-shifted)', fontsize=11)
    fig.colorbar(im, ax=ax, fraction=0.035, pad=0.02)

    # ---- panel (b) rank ----
    ax = axes[1]
    Rm = np.ma.masked_invalid(RK)
    im2 = ax.imshow(Rm, aspect='auto', cmap='RdYlGn_r', vmin=1, vmax=len(arms))
    ax.set_xticks(range(nA)); ax.set_xticklabels(labels, rotation=40, ha='right', fontsize=9)
    ax.set_yticks(range(nC)); ax.set_yticklabels([''] * nC)
    for i in range(nC):
        for j in range(nA):
            if RK[i, j] == RK[i, j]:
                ax.text(j, i, '%d' % int(RK[i, j]), ha='center', va='center', fontsize=8, color='black')
            elif NA[i, j]:
                ax.text(j, i, 'n/a', ha='center', va='center', fontsize=6.5, color='0.45', style='italic')
    ax.set_title('(b) rank within cell (1 = best, ties share rank)', fontsize=11)
    fig.colorbar(im2, ax=ax, fraction=0.035, pad=0.02)

    n_done = int(np.isfinite(MA).sum())
    n_legal = int(sum(len(GP if fam == 'GP' else BB) for _, _, fam in CELLS))
    n_na = int(NA.sum())
    sub = ('GP T=200 n=100 (7 arms) / BB T=160 n=200 (8 arms); '
           'author p50 就位 %d/%d 格-臂, 待跑 %d 项 (n/a); 空白 = 该格协议不含此臂'
           % (n_done, n_legal, n_na))
    fig.suptitle('B2 extended-horizon 13-cell summary (author/R$_{best}$ 口径)\n' + sub, fontsize=12)
    fig.tight_layout(rect=[0, 0.025, 1, 0.925])

    png = os.path.join(FIG, 'B2_summary_heatmap_extended.png')
    pdf = os.path.join(FIG, 'B2_summary_heatmap_extended.pdf')
    fig.savefig(png, dpi=170); fig.savefig(pdf); plt.close(fig)
    print('[ok]', png, os.path.getsize(png), 'B')
    print('[ok]', pdf, os.path.getsize(pdf), 'B')

    for tag, MM in (('author', MA), ('raw', MR)):
        csvp = os.path.join(HERE, 'out', 'csv', 'B2_summary_matrix_extended_%s.csv' % tag)
        os.makedirs(os.path.dirname(csvp), exist_ok=True)
        with io.open(csvp, 'w', encoding='utf-8', newline='') as f:
            w = csv.writer(f)
            w.writerow(['cell', 'name'] + ['%s_p50_%s' % (tag, a) for a in arms])
            for i, (code, nm, _) in enumerate(CELLS):
                w.writerow([code, nm] + ['%.4f' % MM[i, j] if MM[i, j] == MM[i, j] else '' for j in range(nA)])
        print('[ok]', csvp)
    csvp = os.path.join(HERE, 'out', 'csv', 'B2_summary_matrix_extended_rank.csv')
    with io.open(csvp, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['cell', 'name'] + ['rank_' + a for a in arms])
        for i, (code, nm, _) in enumerate(CELLS):
            w.writerow([code, nm] + [int(RK[i, j]) if RK[i, j] == RK[i, j] else '' for j in range(nA)])
    print('[ok]', csvp)
    return 0


if __name__ == '__main__':
    sys.exit(main())
