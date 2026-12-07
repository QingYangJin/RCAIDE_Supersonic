# -*- coding: utf-8 -*-
"""B01-B13 逐图回执生成器（分批）。

用法: python write_b3_receipt.py '<本轮标题>' [--cells B01,B02,...] [--out 路径]
默认输出 D:/RCAIDE/research/_issue21_round_b3.md
"""
import os, sys, io, json, csv

HERE = os.path.dirname(os.path.abspath(__file__))
B1D = os.path.join(HERE, 'out', 'b1')
RAW = 'https://raw.githubusercontent.com/QingYangJin/RCAIDE_Supersonic/research/airborne-mission-fsaf-benchmark/'
BLOB = 'https://github.com/QingYangJin/RCAIDE_Supersonic/blob/research/airborne-mission-fsaf-benchmark/'

NAME = {'B01': 'Matern-3/2 3D', 'B02': 'Matern-3/2 5D', 'B03': 'RBF 3D', 'B04': 'RBF 5D',
        'B05': 'SM[0.2,0.4,0.8] 3D', 'B06': 'SM[0.2,0.4,0.8] 5D',
        'B07': 'SM[0.3,0.6,0.9] 3D', 'B08': 'SM[0.3,0.6,0.9] 5D',
        'B09': 'Styblinski-Tang 2D', 'B10': 'Eggholder 2D', 'B11': 'Ackley 2D',
        'B12': 'Dixon-Price 7D', 'B13': 'Powell 10D'}
KIND = dict([(c, 'gp') for c in ['B01','B02','B03','B04','B05','B06','B07','B08']] +
            [(c, 'bb') for c in ['B09','B10','B11','B12','B13']])
ARM = {'iclr2020_MetaBO': 'MetaBO', 'TAF-ME': 'TAF-ME'}


def rd(p):
    return io.open(p, encoding='utf-8').read() if os.path.exists(p) else None


def rows_of(code):
    p = os.path.join(B1D, '%s_summary.csv' % code)
    if not os.path.exists(p): return []
    with io.open(p, encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def reading(code):
    rs = rows_of(code)
    if not rs: return []
    dim3 = code in ('B01','B03','B05','B07')
    k = 'author_p50_s25' if dim3 else 'author_p50_s50'
    L = []
    def fl(x):
        try: return float(x)
        except Exception: return float('nan')
    order = sorted([r for r in rs if r.get(k)], key=lambda r: fl(r[k]))
    txt = ' < '.join('%s %.4f' % (ARM.get(r['arm'], r['arm']), fl(r[k])) for r in order)
    L.append('**节点排名（author 口径 p50@%s，越小越好）**：%s' % ('s25' if dim3 else 's50', txt))
    L.append('')
    nt = sum(1 for r in rs if r.get('author_p50_T'))
    orderT = sorted([r for r in rs if r.get('author_p50_T')], key=lambda r: fl(r['author_p50_T']))
    txtT = ' < '.join('%s %.4f' % (ARM.get(r['arm'], r['arm']), fl(r['author_p50_T'])) for r in orderT)
    L.append('**终局排名（author 口径 p50@T）**：%s' % txtT)
    L.append('')
    return L


def sec(code):
    mdp = os.path.join(B1D, '%s_summary.md' % code)
    pairp = os.path.join(B1D, '%s_paired.json' % code)
    if not os.path.exists(mdp): return None
    md = rd(mdp)
    lines = md.splitlines()
    # 去掉 md 自带的标题行（'### ...'）与末尾空行，保留表格
    body = '\n'.join(l for l in lines if not l.startswith('### ')).strip()
    pair = json.loads(rd(pairp)) if os.path.exists(pairp) else []
    L = []
    L.append('#### %s %s（%s）' % (code, NAME[code], 'GP 合成函数' if KIND[code]=='gp' else '黑盒函数'))
    L.append('')
    L.append('- 图：[%s_original.png](%sresearch/issue21/figures/%s_original.png) ｜ [PDF](%sresearch/issue21/figures/%s_original.pdf)' % (code, RAW, code, BLOB, code))
    L.append('- 表：[summary.md](%sresearch/issue21/tables/%s_summary.md) ｜ [summary.csv](%sresearch/issue21/tables/%s_summary.csv)' % (BLOB, code, BLOB, code))
    L.append('- 数据：[paired.json](%sresearch/issue21/data/%s_paired.json)' % (BLOB, code))
    L.append('')
    L.append('![%s](%sresearch/issue21/figures/%s_original.png)' % (code, RAW, code))
    L.append('')
    L.extend(reading(code))
    L.append(body)
    L.append('')
    if pair:
        L.append('**配对差（d = FSAF − 对手，×100；正 = FSAF 更差）**')
        L.append('')
        L.append('| 对手 | n | mean | median | sd | Wilcoxon p | 方向 |')
        L.append('|---|---|---|---|---|---|---|')
        for q in pair:
            p = q['wilcoxon_p']
            if p < 0.05:
                d = '优于 FSAF（显著）' if q['mean'] < 0 else '劣于 FSAF（显著）'
            else:
                d = '不显著'
            L.append('| %s | %d | %+.3f | %+.3f | %.3f | %.3g | %s |' % (
                ARM.get(q['arm'], q['arm']), q['n'], q['mean'], q['median'], q['sd'], p, d))
        L.append('')
    return '\n'.join(L)


def main():
    a = sys.argv[1:]
    title = a[0] if a else 'Round 3'
    cells = a[a.index('--cells') + 1].split(',') if '--cells' in a else \
        [c for c in NAME if os.path.exists(os.path.join(B1D, '%s_summary.md' % c))]
    outp = a[a.index('--out') + 1] if '--out' in a else 'D:/RCAIDE/research/_issue21_round_b3.md'
    L = []
    L.append('## B3 逐图交付：%s' % title)
    L.append('')
    L.append('本批交付 %d 个基准图号：%s。每图独立编号，含 PNG/PDF 图、summary 表（CSV+MD）、'
             'paired 数据与生成脚本；三口径（raw / audit / author-R_best）定义见 B0 预注册。' % (len(cells), ', '.join(cells)))
    L.append('')
    L.append('统一配置：上游固定 [pinghsieh/FSAF@7aeae0f](https://github.com/pinghsieh/FSAF/tree/7aeae0fd9797bfb91c50c49ca895e760624b56ae)；'
             'FSAF 权重为本项目自训 1000 轮（run `2026-12-05-15-09-43`，weights_710 sha256 `29559a80…1f81572b`），'
             '论文冻结口径 5-shot 适配（li=5 → theta_4）；每格每臂 **n=100 个独立配对实例**（seed 100–199 固定），'
             'GP T=100 / 黑盒 T=80。')
    L.append('')
    cmpp = os.path.join(HERE, 'out', 'b1_paper_cmp.md')
    if os.path.exists(cmpp):
        L.append('### 论文 Table 2 对账（本批已完成的格子）')
        L.append('')
        L.append('复现口径 = author/R_best 的 p50；论文口径 = Table 2 的 p50 行；7 臂顺序 FSAF/MetaBO/MetaBO-T/EI/PI/GP-UCB/MES。论文值由 `_paper_all.py` 从 paper/fsaf_text.txt 自动解析（禁止手抄）。')
        L.append('')
        L.append(rd(cmpp).strip())
        L.append('')
    for c in cells:
        s = sec(c)
        if s: L.append(s)
    txt = '\n'.join(L)
    io.open(outp, 'w', encoding='utf-8').write(txt)
    print('written %s (%d chars, %d cells)' % (outp, len(txt), len(cells)))


if __name__ == '__main__':
    main()