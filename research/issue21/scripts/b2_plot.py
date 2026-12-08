# -*- coding: utf-8 -*-
"""B2 扩展 horizon / 等总成本 图与表（复用 b1_plot 的格子定义与配色口径）。

两种模式：
  --mode extended   : 正式评价 horizon 扩展（GP T=200 / BB T=160），x 轴 = optimization step
  --mode equal_cost : 统一总预算 B=500 次真实目标函数调用，x 轴 = 累计真实调用次数

用法: python b2_plot.py --mode extended --cell B01
输出:
  fsaf_benchmark_extended/out/fig/Bxx_<mode>.png/.pdf
  fsaf_reproduction/out/b2/Bxx_<mode>_summary.csv/.md
  fsaf_reproduction/out/b2/Bxx_<mode>_paired.json
"""
import os, sys, json, glob, io, csv
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import b1_plot as B1

RES_B2 = os.path.abspath(os.path.join(B1.HERE, '..', 'fsaf_reproduction', 'out', 'b2'))
FIG = B1.FIG

GP_N_INIT = 10
BB_N_INITS = [5, 5, 0, 0, 10]
SHOT_STEP = 5
SHOT_T = 50
ADAPT_COST = {'FSAF': SHOT_STEP * SHOT_T}    # 5-shot x T=50 = 250 次真实调用
TOTAL_BUDGET = 500


def load_cell2(kind, idx, mode='extended'):
    out = {}
    if mode == 'equal_cost':
        pats = ['b2e_%s_%d_*.json']
    else:
        pats = ['b2_%s_%d_*.json', 'b2x_%s_%d_*.json']
    paths = []
    for pat in pats:
        paths += glob.glob(os.path.join(RES_B2, pat % (kind, idx)))
    for p in sorted(paths):
        try:
            d = json.load(io.open(p, encoding='utf-8'))
        except Exception:
            continue
        if not d.get('ok'):
            continue
        out[d['af']] = d
    return out


def n_init_of(kind, idx):
    return GP_N_INIT if kind == 'gp' else BB_N_INITS[idx]


def main():
    os.makedirs(FIG, exist_ok=True)
    os.makedirs(RES_B2, exist_ok=True)
    mode = sys.argv[sys.argv.index('--mode') + 1] if '--mode' in sys.argv else 'extended'
    cell = sys.argv[sys.argv.index('--cell') + 1] if '--cell' in sys.argv else 'B01'
    meta = [c for c in B1.CELLS if c[0] == cell][0]
    code, kind, idx, name, dim = meta
    if mode == 'equal_cost':
        arms_order = ['FSAF', 'iclr2020_MetaBO', 'EI', 'PI', 'GP-UCB', 'MES', 'TAF-ME']
    else:
        arms_order = B1.TABLE2_ARMS if kind == 'gp' else B1.FIG2_ARMS
    data = load_cell2(kind, idx, mode)
    have = [a for a in arms_order if a in data]
    missing = [a for a in arms_order if a not in data]
    ni = n_init_of(kind, idx)
    print('[%s|%s] %s (%s idx=%d) loaded=%s missing=%s' % (code, mode, name, kind, idx, have, missing))
    if not have:
        print('[skip] no data'); return 1

    if mode == 'equal_cost':
        # 各臂 T 不同（FSAF 扣掉 250 次适配），不截断
        raw = {a: np.array([list(t) for t in data[a]['trajectories']], dtype=float) for a in have}
        xaxis = {a: ni + ADAPT_COST.get(a, 0) + np.arange(1, len(raw[a][0]) + 1) for a in have}
        Ts = {a: len(raw[a][0]) for a in have}
        aut = None
    else:
        T = min(data[a]['T'] for a in have)
        raw = {a: np.array([t[:T] for t in data[a]['trajectories']], dtype=float) for a in have}
        xaxis = {a: np.arange(1, T + 1) for a in have}
        Ts = {a: T for a in have}
        aut = B1.author_fix({a: [list(r) for r in raw[a]] for a in have})

    # ---------- summary ----------
    rows = []
    for a in have:
        d = data[a]
        r50 = float(np.percentile(raw[a][:, -1], 50) * 100)
        a50 = float(np.percentile(aut[a][:, -1], 50) * 100) if aut is not None else float('nan')
        aud = d.get('audit_final_regrets')
        au50 = float(np.percentile(np.array(aud, dtype=float), 50) * 100) if aud else float('nan')
        rfin = raw[a][:, -1]
        sr1 = float(np.mean(rfin <= 1e-2) * 100.0)
        sr10 = float(np.mean(rfin <= 1e-1) * 100.0)
        if aut is not None:
            afin = aut[a][:, -1]
            asr1 = float(np.mean(afin <= 1e-2) * 100.0)
            asr10 = float(np.mean(afin <= 1e-1) * 100.0)
        else:
            asr1 = asr10 = float('nan')
        _rs = np.random.RandomState(12345)
        _bs = [float(np.median(rfin[_rs.randint(0, len(rfin), len(rfin))])) for _ in range(2000)]
        ci_lo = float(np.percentile(_bs, 2.5) * 100.0)
        ci_hi = float(np.percentile(_bs, 97.5) * 100.0)
        _hit = np.argmax(rfin <= 1e-2) if np.any(rfin <= 1e-2) else -1
        _hit10 = np.argmax(rfin <= 1e-1) if np.any(rfin <= 1e-1) else -1
        steps_to_sr1 = int(_hit + 1) if _hit >= 0 else -1
        steps_to_sr10 = int(_hit10 + 1) if _hit10 >= 0 else -1
        _n_hit = int(np.sum(rfin <= 1e-2))
        rows.append({'arm': a, 'n': len(raw[a]), 'T': Ts[a], 'n_init': ni,
                     'adapt_cost': ADAPT_COST.get(a, 0),
                     'total_calls': ni + ADAPT_COST.get(a, 0) + Ts[a],
                     'raw_p50_T': round(r50, 6), 'author_p50_T': round(a50, 6),
                     'audit_p50_T': round(float(au50), 6),
                     'raw_sr1': round(sr1, 4), 'raw_sr10': round(sr10, 4),
                     'author_sr1': round(asr1, 4), 'author_sr10': round(asr10, 4),
                     'raw_p50_lo': round(ci_lo, 6), 'raw_p50_hi': round(ci_hi, 6),
                     'n_hit_sr1': _n_hit, 'steps_to_sr1_med': steps_to_sr1, 'steps_to_sr10_med': steps_to_sr10,
                     'wall_s': d.get('wall_s'),
                     'n_workers': d.get('n_workers'), 'n_episodes': d.get('n_episodes'),
                     'adapt': d.get('adapt'), 'li': d.get('li')})
    # 节点分位数
    if mode == 'extended':
        nodes = [25, 50, 80, 100, 160] if dim == 3 else [50, 80, 100, 160, 200]
    else:
        nodes = [50, 100, 250, 500]
    np_ = 's' if mode == 'extended' else 'c'
    for r, a in zip(rows, have):
        for s in nodes:
            if mode == 'extended':
                k = s - 1
            else:
                k = s - ni - ADAPT_COST.get(a, 0) - 1
            if 0 <= k < Ts[a]:
                r['raw_p50_%s%d' % (np_, s)] = round(float(np.percentile(raw[a][:, k], 50) * 100), 6)
                if aut is not None:
                    r['author_p50_%s%d' % (np_, s)] = round(float(np.percentile(aut[a][:, k], 50) * 100), 6)
    csvp = os.path.join(RES_B2, '%s_%s_summary.csv' % (code, mode))
    keys = ['arm', 'n', 'T', 'n_init', 'adapt_cost', 'total_calls', 'raw_p50_T', 'author_p50_T', 'audit_p50_T']
    keys += ['raw_sr1', 'raw_sr10', 'author_sr1', 'author_sr10', 'raw_p50_lo', 'raw_p50_hi', 'n_hit_sr1', 'steps_to_sr1_med', 'steps_to_sr10_med']
    keys += ['raw_p50_%s%d' % (np_, s) for s in nodes]
    if aut is not None:
        keys += ['author_p50_%s%d' % (np_, s) for s in nodes]
    keys += ['wall_s', 'n_workers', 'n_episodes', 'adapt', 'li']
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
    fig, ax = plt.subplots(1, 1, figsize=(8.6, 4.8))
    for a in have:
        p25, p50, p75 = B1.pct_band(raw[a])
        x = xaxis[a]
        style = '--' if a == 'TAF-ME' else '-'
        ax.plot(x, p50 * 100, color=B1.COL.get(a, 'k'), lw=1.7, ls=style, label=B1.LAB.get(a, a))
        ax.fill_between(x, p25 * 100, p75 * 100, color=B1.COL.get(a, 'k'), alpha=0.13, linewidth=0)
    if mode == 'equal_cost':
        ax.axvline(TOTAL_BUDGET, color='k', lw=0.9, ls=':', alpha=0.7)
        ax.set_xlabel('cumulative real objective-function calls  (n_init + adaptation + search)', fontsize=10)
    else:
        ax.set_xlabel('optimization step', fontsize=10)
    ax.set_ylabel('simple regret  (median, x100)', fontsize=10)
    sub = 'extended horizon' if mode == 'extended' else 'equal total budget B=500 real calls'
    ax.set_title('%s  %s  %s  (n=%d)' % (code, name, sub, max(r['n'] for r in rows)), fontsize=11.5)
    ax.grid(alpha=0.28, ls=':')
    ax.axhline(0, color='k', lw=0.6, alpha=0.5)
    ax.legend(fontsize=8, loc='upper right', framealpha=0.9, ncol=2)
    # CAPTION_ADDED: 图内脚注（n / checkpoint / 适配档 / 预算 / 带含义）
    _n_arm = max(r['n'] for r in rows)
    _ck = 710
    if mode == 'equal_cost':
        _cap = 'n=%d independent paired tasks per arm; FSAF checkpoint %d, 5-shot adaptation (5x50=250 calls, billed); budget B=500 real calls; band = 25-75 IQR; median regret x100'
    else:
        _cap = 'n=%d independent paired tasks per arm; FSAF checkpoint %d, 5-shot adaptation; horizon T=%d; band = 25-75 IQR; median regret x100'
    _cap = _cap % ((_n_arm, _ck) if mode == 'equal_cost' else (_n_arm, _ck, max(r['T'] for r in rows)))
    fig.text(0.005, 0.005, _cap, fontsize=6.4, color='0.32', ha='left', va='bottom')
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    png = os.path.join(FIG, '%s_%s.png' % (code, mode))
    pdf = os.path.join(FIG, '%s_%s.pdf' % (code, mode))
    fig.savefig(png, dpi=160); fig.savefig(pdf); plt.close(fig)
    print('[fig]', png)

    # ---------- markdown ----------
    md = []
    md.append('### %s %s（%s，%s，idx=%d，dim=%d，每臂 n=%d）' % (code, name, kind, mode, idx, dim, max(r['n'] for r in rows)))
    md.append('')
    hdr = '| 臂 | n | n_init | 适配成本 | 累计调用 | T | raw p50@T | audit p50@T |'
    sep = '|---|---|---|---|---|---|---|---|'
    if aut is not None:
        hdr = '| 臂 | n | n_init | 适配成本 | 累计调用 | T | author p50@T | raw p50@T | audit p50@T |'
        sep = '|---|---|---|---|---|---|---|---|---|'
    md.append(hdr + ' ' + ' | '.join(['raw p50@%s%d' % (np_, s) for s in nodes]) + ' | 达标率 sr1/sr10 (%) | wall (s) |')
    md.append(sep + '---|' * len(nodes) + '---|---|')
    for r in rows:
        cells = [B1.LAB.get(r['arm'], r['arm']), str(r['n']), str(r['n_init']), str(r['adapt_cost']),
                 str(r['total_calls']), str(r['T'])]
        if aut is not None:
            cells.append('%.4f' % r['author_p50_T'])
        cells += ['%.4f' % r['raw_p50_T'], '%.4f' % r['audit_p50_T']]
        cells += ['%.4f' % r.get('raw_p50_%s%d' % (np_, s), float('nan')) for s in nodes]
        cells.append('%.1f / %.1f' % (r.get('raw_sr1', float('nan')), r.get('raw_sr10', float('nan'))))
        cells.append('%.0f' % (r['wall_s'] or 0))
        md.append('| ' + ' | '.join(cells) + ' |')
    md.append('')
    if missing:
        md.append('**未运行/缺失臂**：%s' % ', '.join(missing))
        md.append('')
    if mode == 'equal_cost':
        md.append('**计费规则（预注册）**：总预算 B=%d 次真实目标函数调用 = n_init + 适配成本 + 搜索步数 T。'
                  'FSAF 的 5-shot 适配记 %d 次（%d 条支持轨迹 x T=%d），故其搜索预算 = %d - %d = %d 步；'
                  '其余臂适配成本为 0，搜索预算 = %d 步。x 轴按上述累计调用次数绘制，横跨各臂真实成本。'
                  % (TOTAL_BUDGET, ADAPT_COST['FSAF'], SHOT_STEP, SHOT_T, TOTAL_BUDGET, ADAPT_COST['FSAF'],
                     TOTAL_BUDGET - ni - ADAPT_COST['FSAF'], TOTAL_BUDGET - ni))
        md.append('')
        md.append('**MetaBO-T 不进入等成本主图（标「该预算不可执行」）**：其官方适配要求 100 轮 PPO 微调'
                  '（batch 300 x 100 iter = 30,000 次采样），远超 B=500；按 Issue #21 要求单列真实成本，'
                  '不给免费适配、不临时扩预算。')
        md.append('')
        md.append('**图中口径 = raw**（上游原指标，可为负）。等成本下各臂轨迹长度不同（%d–%d 步），'
                  '作者 R_best 逐 episode 平移需要同长轨迹，故此处不套用 author 口径；audit 口径见 summary 表。'
                  % (min(Ts.values()), max(Ts.values())))
        md.append('')
    mdp = os.path.join(RES_B2, '%s_%s_summary.md' % (code, mode))
    io.open(mdp, 'w', encoding='utf-8').write('\n'.join(md))
    print('[md]', mdp)

    # ---------- 配对差 ----------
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
            pair.append({'arm': a, 'n': n, 'mean': float(np.mean(d)) * 100,
                         'median': float(np.median(d)) * 100,
                         'sd': float(np.std(d, ddof=1)) * 100, 'wilcoxon_p': p})
        io.open(os.path.join(RES_B2, '%s_%s_paired.json' % (code, mode)), 'w',
                encoding='utf-8').write(json.dumps(pair, indent=1, ensure_ascii=False))
        print('[paired] -> %s_%s_paired.json' % (code, mode))
    return 0


if __name__ == '__main__':
    sys.exit(main())