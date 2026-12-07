# -*- coding: utf-8 -*-
"""B1 汇总热力图：13 格 × 各臂的 author p50@T（x100）矩阵与排名矩阵。"""
import io, os, csv, sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
from matplotlib import rcParams
rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
rcParams['axes.unicode_minus'] = False
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
B1 = os.path.join(HERE, 'out', 'b1')
FIG = os.path.join(os.path.dirname(HERE), 'fsaf_benchmark_extended', 'out', 'fig')
CELLS = [('B01','Matern-3/2 3D'),('B02','Matern-3/2 5D'),('B03','RBF 3D'),('B04','RBF 5D'),
         ('B05','SM[.2,.4,.8] 3D'),('B06','SM[.2,.4,.8] 5D'),('B07','SM[.3,.6,.9] 3D'),('B08','SM[.3,.6,.9] 5D'),
         ('B09','Styblinski 2D'),('B10','Eggholder 2D'),('B11','Ackley 2D'),('B12','Dixon-Price 7D'),('B13','Powell 10D')]
GP = ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES']
BB = GP + ['TAF-ME']
LBL = {'iclr2020_MetaBO': 'MetaBO'}


def rows(code):
    p = os.path.join(B1, '%s_summary.csv' % code)
    if not os.path.exists(p):
        return {}
    out = {}
    for r in csv.DictReader(io.open(p, encoding='utf-8')):
        out[r['arm']] = r
    return out


def val(r, k):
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
    M = np.full((len(CELLS), len(arms)), np.nan)
    R = np.full((len(CELLS), len(arms)), np.nan)
    for i, (code, nm) in enumerate(CELLS):
        d = rows(code)
        if not d:
            continue
        for j, a in enumerate(arms):
            if a in d:
                M[i, j] = val(d[a], 'author_p50_x100')
        finite = [(j, M[i, j]) for j in range(len(arms)) if M[i, j] == M[i, j]]
        finite.sort(key=lambda t: t[1])
        k = 0
        while k < len(finite):
            m = k
            while m + 1 < len(finite) and abs(finite[m + 1][1] - finite[k][1]) < 1e-9:
                m += 1
            for q in range(k, m + 1):
                R[i, finite[q][0]] = k + 1
            k = m + 1

    fig, axes = plt.subplots(1, 2, figsize=(15.0, 6.4), gridspec_kw={'width_ratios': [1.15, 1.0]})
    labels = [LBL.get(a, a) for a in arms]
    ylabels = ['%s %s' % (c, n) for c, n in CELLS]

    # panel a: 值矩阵（对数色标，nan 白）
    ax = axes[0]
    Mm = np.ma.masked_invalid(M)
    im = ax.imshow(Mm, aspect='auto', cmap='viridis')
    ax.set_xticks(range(len(arms))); ax.set_xticklabels(labels, rotation=40, ha='right', fontsize=9)
    ax.set_yticks(range(len(CELLS))); ax.set_yticklabels(ylabels, fontsize=9)
    for i in range(len(CELLS)):
        for j in range(len(arms)):
            if M[i, j] == M[i, j]:
                ax.text(j, i, '%.2f' % M[i, j], ha='center', va='center', fontsize=7,
                        color='white' if M[i, j] > np.nanmax(M) * 0.55 else 'black')
    ax.set_title('(a) author p50@T (x100)', fontsize=11)
    fig.colorbar(im, ax=ax, fraction=0.035, pad=0.02)

    # panel b: 排名矩阵（1 = 最好）
    ax = axes[1]
    Rm = np.ma.masked_invalid(R)
    im2 = ax.imshow(Rm, aspect='auto', cmap='RdYlGn_r', vmin=1, vmax=len(arms))
    ax.set_xticks(range(len(arms))); ax.set_xticklabels(labels, rotation=40, ha='right', fontsize=9)
    ax.set_yticks(range(len(CELLS))); ax.set_yticklabels([''] * len(CELLS))
    for i in range(len(CELLS)):
        for j in range(len(arms)):
            if R[i, j] == R[i, j]:
                ax.text(j, i, '%d' % int(R[i, j]), ha='center', va='center', fontsize=8, color='black')
    ax.set_title('(b) rank within cell (1 = best, ties share rank)', fontsize=11)
    fig.colorbar(im2, ax=ax, fraction=0.035, pad=0.02)

    fig.suptitle('B1 13-cell summary: terminal simple regret (author/R_best, median x100, GP n=100 / BB n=200)', fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.95])
    os.makedirs(FIG, exist_ok=True)
    for ext in ('png', 'pdf'):
        p = os.path.join(FIG, 'B_summary_heatmap.' + ext)
        fig.savefig(p, dpi=170)
        print('[ok]', p, os.path.getsize(p), 'B')

    # 同时导出矩阵 CSV
    csvp = os.path.join(HERE, 'out', 'csv', 'B1_summary_matrix.csv')
    os.makedirs(os.path.dirname(csvp), exist_ok=True)
    with io.open(csvp, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['cell', 'name'] + ['p50_' + a for a in arms] + ['rank_' + a for a in arms])
        for i, (code, nm) in enumerate(CELLS):
            w.writerow([code, nm] + ['%.4f' % M[i, j] if M[i, j] == M[i, j] else '' for j in range(len(arms))]
                       + [int(R[i, j]) if R[i, j] == R[i, j] else '' for j in range(len(arms))])
    print('[ok]', csvp, os.path.getsize(csvp), 'B')
    return 0


if __name__ == '__main__':
    sys.exit(main())