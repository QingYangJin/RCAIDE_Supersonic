# -*- coding: utf-8 -*-
"""B3 逐图交付：按 Bxx 单格出图 + 汇总表。

用法: python b1_plot.py --cell B01
输出:
  out/b1/fig/Bxx_original.png / .pdf   (author 口径 + raw 口径双 panel)
  out/b1/Bxx_summary.csv / .md         (三口径分位数 + 配对差)
"""
import os, sys, json, glob, io, csv
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, '..', 'fsaf_reproduction', 'out', 'b1')
RES = os.path.abspath(RES)
FIG = os.path.join(HERE, 'out', 'fig')

# B 编号 -> (kind, idx, 名称, 维数)
CELLS = [
    ('B01', 'gp', 0, 'Matern-3/2 3D', 3),
    ('B02', 'gp', 1, 'Matern-3/2 5D', 5),
    ('B03', 'gp', 2, 'RBF 3D', 3),
    ('B04', 'gp', 3, 'RBF 5D', 5),
    ('B05', 'gp', 6, 'SM[0.2,0.4,0.8] 3D', 3),
    ('B06', 'gp', 7, 'SM[0.2,0.4,0.8] 5D', 5),
    ('B07', 'gp', 4, 'SM[0.3,0.6,0.9] 3D', 3),
    ('B08', 'gp', 5, 'SM[0.3,0.6,0.9] 5D', 5),
    ('B09', 'bb', 0, 'Styblinski-Tang 2D', 2),
    ('B10', 'bb', 1, 'Eggholder 2D', 2),
    ('B11', 'bb', 2, 'Ackley 2D', 2),
    ('B12', 'bb', 3, 'Dixon-Price 7D', 7),
    ('B13', 'bb', 4, 'Powell 10D', 10),
]

# 论文 Table 2 七臂（GP 格原协议集）；黑盒用 Figure 2 八臂
TABLE2_ARMS = ['FSAF', 'iclr2020_MetaBO', 'MetaBO-T', 'EI', 'PI', 'GP-UCB', 'MES']
FIG2_ARMS = ['FSAF', 'iclr2020_MetaBO', 'MetaBO-T', 'EI', 'PI', 'GP-UCB', 'MES', 'TAF-ME']
EXTRA_ARMS = ['TAF-ME']

COL = {'FSAF': '#d62728', 'iclr2020_MetaBO': '#9467bd', 'MetaBO-T': '#8c564b',
       'EI': '#1f77b4', 'PI': '#2ca02c', 'GP-UCB': '#ff7f0e', 'MES': '#17becf', 'TAF-ME': '#7f7f7f'}
LAB = {'FSAF': 'FSAF', 'iclr2020_MetaBO': 'MetaBO', 'MetaBO-T': 'MetaBO-T', 'EI': 'EI',
       'PI': 'PI', 'GP-UCB': 'GP-UCB', 'MES': 'MES', 'TAF-ME': 'TAF-ME'}

def load_cell(kind, idx):
    out = {}
    for p in glob.glob(os.path.join(RES, 'b1_%s_%d_*.json' % (kind, idx))):
        try:
            d = json.load(io.open(p, encoding='utf-8'))
        except Exception:
            continue
        if not d.get('ok'):
            continue
        out[d['af']] = d
    return out

def author_fix(trajs):
    '输入 {af: [n_eps][T]} -> 返回同样结构，按作者 R_best 逐 episode 平移'
    arms = list(trajs.keys())
    if not arms:
        return trajs
    neps = min(len(trajs[a]) for a in arms)
    T = min(len(trajs[a][0]) for a in arms)
    Rb = np.zeros(neps)
    for e in range(neps):
        Rb[e] = min(trajs[a][e][-1] for a in arms)
    out = {}
    for a in arms:
        arr = np.array([trajs[a][e][:T] for e in range(neps)], dtype=float)
        for e in range(neps):
            if Rb[e] < 0:
                arr[e] = arr[e] + (-Rb[e])
        out[a] = arr
    return out

def pct_band(arr):
    'arr: [n_eps][T] -> p25,p50,p75 各长度 T'
    a = np.asarray(arr, dtype=float)
    return (np.percentile(a, 25, axis=0), np.percentile(a, 50, axis=0), np.percentile(a, 75, axis=0))

def main():
    os.makedirs(FIG, exist_ok=True)
    cell = sys.argv[sys.argv.index('--cell') + 1] if '--cell' in sys.argv else 'B01'
    meta = [c for c in CELLS if c[0] == cell][0]
    code, kind, idx, name, dim = meta
    arms_order = TABLE2_ARMS if kind == 'gp' else FIG2_ARMS
    data = load_cell(kind, idx)
    have = [a for a in arms_order if a in data]
    missing = [a for a in arms_order if a not in data]
    print('[%s] %s (%s idx=%d) loaded=%s missing=%s' % (code, name, kind, idx, have, missing))
    if not have:
        print('[skip] no data'); return
    T = min(data[a]['T'] for a in have)
    # raw 口径
    raw = {a: np.array([t[:T] for t in data[a]['trajectories']], dtype=float) for a in have}
    # author 口径
    aut = author_fix({a: [list(r) for r in raw[a]] for a in have})
    # audit 口径
    aud = {}
    for a in have:
        if data[a].get('audit_final_regrets') and data[a].get('n_audit_trajectories'):
            aud[a] = None  # audit 轨迹未逐 step 保存，只给 final
    # ---------- summary ----------
    rows = []
    for a in have:
        d = data[a]
        r50 = np.percentile(raw[a][:, -1], 50) * 100
        a50 = np.percentile(aut[a][:, -1], 50) * 100
        au50 = np.percentile(np.array(d['audit_final_regrets'], dtype=float), 50) * 100 if d.get('audit_final_regrets') else float('nan')
        rows.append({'arm': a, 'n': len(raw[a]), 'T': T,
                     'raw_p50_x100': round(float(r50), 6),
                     'author_p50_x100': round(float(a50), 6),
                     'audit_p50_x100': round(float(au50), 6),
                     'wall_s': d.get('wall_s'), 'n_workers': d.get('n_workers'),
                     'n_episodes': d.get('n_episodes'), 'adapt': d.get('adapt'), 'li': d.get('li')})
    # 论文节点分位数（3D step25/50，5D step50/100）
    nodes = [25, 50] if dim == 3 else [50, 100]
    for r, a in zip(rows, have):
        for s in nodes:
            k = s - 1
            if k < T:
                r['author_p50_s%d' % s] = round(float(np.percentile(aut[a][:, k], 50) * 100), 6)
                r['raw_p50_s%d' % s] = round(float(np.percentile(raw[a][:, k], 50) * 100), 6)
    csvp = os.path.join(RES, '%s_summary.csv' % code)
    keys = ['arm', 'n', 'T', 'raw_p50_x100', 'author_p50_x100', 'audit_p50_x100'] + \
           ['author_p50_s%d' % s for s in nodes] + ['raw_p50_s%d' % s for s in nodes] + \
           ['wall_s', 'n_workers', 'n_episodes', 'adapt', 'li']
    with io.open(csvp, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, '') for k in keys})
    print('[csv]', csvp)
    # ---------- plot ----------
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
    plt.rcParams['axes.unicode_minus'] = False
    fig, axes = plt.subplots(1, 2, figsize=(13.0, 4.6), sharey=False)
    for ax, (title, dat) in zip(axes, [('(a) author / R$_{best}$ 口径（论文对账）', aut),
                                       ('(b) raw 口径（负 regret 如实显示）', raw)]):
        for a in have:
            p25, p50, p75 = pct_band(dat[a])
            x = np.arange(1, len(p50) + 1)
            style = '--' if a == 'TAF-ME' else '-'
            ax.plot(x, p50 * 100, color=COL.get(a, 'k'), lw=1.7, ls=style, label=LAB.get(a, a))
            ax.fill_between(x, p25 * 100, p75 * 100, color=COL.get(a, 'k'), alpha=0.13, linewidth=0)
        ax.set_title(title, fontsize=11)
        ax.set_xlabel('optimization step', fontsize=10)
        ax.set_ylabel('simple regret  (median, x100)', fontsize=10)
        ax.grid(alpha=0.28, ls=':')
        ax.axhline(0, color='k', lw=0.6, alpha=0.5)
    axes[0].legend(fontsize=8, loc='upper right', framealpha=0.9, ncol=2)
    horizon = 100 if kind == 'gp' else 80
    sup = '%s  %s  (T=%d, n=%d%s)' % (code, name, T, max(r['n'] for r in rows),
                                      ', 含扩展臂 TAF-ME' if (kind == 'gp' and 'TAF-ME' in have) else '')
    fig.suptitle(sup, fontsize=12.5, y=0.995)
    _narm = max(r['n'] for r in rows)
    _ck = 710
    _cap = ('n = %d independent paired tasks per arm; band = 25-75 IQR; ' % _narm) + \
           ('FSAF checkpoint %d, 5-shot adaptation (li=5); ' % _ck) + \
           ('horizon T=%d (original protocol); median regret x100' % T)
    fig.text(0.005, 0.006, _cap, fontsize=6.4, color='0.32', ha='left', va='bottom')
    fig.tight_layout(rect=[0, 0.045, 1, 0.945])
    png = os.path.join(FIG, '%s_original.png' % code); pdf = os.path.join(FIG, '%s_original.pdf' % code)
    fig.savefig(png, dpi=160); fig.savefig(pdf); plt.close(fig)
    print('[fig]', png)
    # ---------- markdown 表 ----------
    md = []
    md.append('### %s %s（%s idx=%d，dim=%d，T=%d，每臂 n=%d）' % (code, name, kind, idx, dim, T, max(r['n'] for r in rows)))
    md.append('')
    md.append('| 臂 | n | author p50@T (x100) | raw p50@T (x100) | audit p50@T (x100) | ' + ' | '.join(['author p50@s%d' % s for s in nodes]) + ' | wall (s) |')
    md.append('|---|---|---|---|---|' + '---|' * len(nodes) + '---|')
    for r in rows:
        md.append('| %s | %d | %.4f | %.4f | %.4f | %s | %.0f |' % (
            LAB.get(r['arm'], r['arm']), r['n'], r['author_p50_x100'], r['raw_p50_x100'], r['audit_p50_x100'],
            ' | '.join(['%.4f' % r.get('author_p50_s%d' % s, float('nan')) for s in nodes]),
            r['wall_s'] or 0))
    md.append('')
    if missing:
        md.append('**未运行/缺失臂**：%s（不静默跳过，见 B3 覆盖表）' % ', '.join(missing))
        md.append('')
    mdp = os.path.join(RES, '%s_summary.md' % code)
    io.open(mdp, 'w', encoding='utf-8').write('\n'.join(md))
    print('[md]', mdp)
    # ---------- 配对差（FSAF vs 其它臂，同 seed 配对）----------
    if 'FSAF' in have:
        fs = raw['FSAF'][:, -1]
        pair = []
        for a in have:
            if a == 'FSAF':
                continue
            o = raw[a][:, -1]
            n = min(len(fs), len(o))
            d = fs[:n] - o[:n]
            try:
                from scipy.stats import wilcoxon
                p = float(wilcoxon(d).pvalue)
            except Exception:
                p = float('nan')
            pair.append({'arm': a, 'n': n, 'mean': float(np.mean(d)) * 100, 'median': float(np.median(d)) * 100,
                         'sd': float(np.std(d, ddof=1)) * 100, 'wilcoxon_p': p})
        io.open(os.path.join(RES, '%s_paired.json' % code), 'w', encoding='utf-8').write(json.dumps(pair, indent=1, ensure_ascii=False))
        print('[paired] FSAF vs others -> %s_paired.json' % code)

if __name__ == '__main__':
    main()