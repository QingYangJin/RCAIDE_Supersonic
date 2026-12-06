# -*- coding: utf-8 -*-
"""D9：FSAF 5-shot 适配迭代步数扫描（li=0..5）。

论文 Appendix D.1 只说明用 5-shot 适配，未报告适配步数敏感性；本轮补 li 全扫。
输出 out/a3_tab_li_sweep.md / .json：每格每 li 的 p50@p（author 口径，R_best 用六臂基线）。
"""
import os, json, glob
import a3_tables as T

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, 'out', 'a3res')
CELLS = [('Matern32_3D', 0), ('RBF_3D', 2), ('SM0306_3D', 4), ('SM0204_3D', 6),
         ('Matern32_5D', 1), ('RBF_5D', 3), ('SM0306_5D', 5), ('SM0204_5D', 7)]
LIS = [0, 1, 2, 3, 4, 5]


def main():
    res = T.load_all()
    rows = {}
    for cname, idx in CELLS:
        s2 = 50 if cname.endswith('_3D') else 100
        rec = {}
        for li in LIS:
            p = os.path.join(RES, 'a3_gp_%d_FSAF_adapt_li%d.json' % (idx, li))
            if not os.path.exists(p):
                continue
            d = json.load(open(p, encoding='utf-8'))
            if not d.get('ok'):
                continue
            rec[li] = d
        if not rec:
            continue
        rows[cname] = {'idx': idx, 'step': s2, 'p50': {}}
        # 每 li 单独做 R_best（基线六臂不变，只有 FSAF 轨迹替换为对应 li）
        base = {}
        for af in ('iclr2020_MetaBO', 'EI', 'PI', 'GP-UCB', 'MES'):
            r = res.get(('gp', idx, af))
            if r and r.get('trajectories'):
                base[af] = [list(t) for t in r['trajectories']]
        nbase = max([len(v) for v in base.values()], default=0)
        Rb = []
        for i in range(nbase):
            fins = [base[af][i][-1] for af in base if len(base[af]) > i]
            Rb.append(min(fins) if fins else 0.0)
        for li, d in sorted(rec.items()):
            ts = [list(t) for t in d['trajectories']]
            fixed = []
            for i, t in enumerate(ts):
                rb = Rb[i] if i < len(Rb) else 0.0
                sh = -rb if rb < 0 else 0.0
                fixed.append([x + sh for x in t])
            v = T.pct([t[s2 - 1] for t in fixed if len(t) >= s2], 50)
            if v is not None:
                rows[cname]['p50'][li] = round(v * 100, 4)
    md = ['# FSAF 适配步数敏感性（D9）', '',
          'author/R_best 口径 p50；数值 x100，越小越好。li=0 = 未适配的 weights_710。', '',
          '| 格 | step | ' + ' | '.join('li=%d' % l for l in LIS) + ' | 最优 li |',
          '|---|---|' + '---|' * len(LIS) + '---|']
    for cname, _ in CELLS:
        if cname not in rows:
            continue
        r = rows[cname]
        cells = []
        for l in LIS:
            v = r['p50'].get(l)
            cells.append('-' if v is None else '%.2f' % v)
        best = min(r['p50'].items(), key=lambda kv: kv[1]) if r['p50'] else None
        md.append('| %s | %d | %s | %s |' % (cname, r['step'], ' | '.join(cells),
                                             '-' if not best else 'li=%d' % best[0]))
    md += ['', '注：li=k 表示加载 theta_{k-1}，即适配 k 步后的策略；li=5 是论文口径。']
    out = os.path.join(HERE, 'out', 'a3_tab_li_sweep.md')
    open(out, 'w', encoding='utf-8').write('\n'.join(md) + '\n')
    json.dump(rows, open(os.path.join(HERE, 'out', 'a3_tab_li_sweep.json'), 'w', encoding='utf-8'),
              indent=1, ensure_ascii=False)
    print('\n'.join(md))


if __name__ == '__main__':
    main()