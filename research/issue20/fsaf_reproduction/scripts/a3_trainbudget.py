# -*- coding: utf-8 -*-
"""训练量敏感性表：300 / 710 / 999(1000) 三档 FSAF 在同一协议下的 regret。

口径与取档：
  - 主表用 li=0（未适配、weights_<iter>）三档，语义完全一致，只改训练量。
  - 附表用 li=5（5-shot 适配后 theta_4）对照 710 vs 999。
  - 数值 author 口径 R_best 修正 ×100。
"""
import os, json, glob
HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, 'out', 'a3res')
OUT = os.path.join(HERE, 'out')
CELLS3 = [('SM0204_3D',6),('SM0306_3D',4),('RBF_3D',2),('Matern32_3D',0)]
CELLS5 = [('SM0204_5D',7),('SM0306_5D',5),('RBF_5D',3),('Matern32_5D',1)]
BB = [('STYBLINSKI_TANG_2D',0),('egg_2D',1),('ackley_2D',2),('DIXON_PRICE_7D',3),('POWELL_10D',4)]
BASE_ARMS = ('iclr2020_MetaBO','EI','PI','GP-UCB','MES','FSAF')

def load():
    out = {}
    for p in glob.glob(os.path.join(RES, '*.json')):
        try:
            d = json.load(open(p, encoding='utf-8'))
        except Exception:
            continue
        if not d.get('ok'):
            continue
        key = (d['kind'], int(d['idx']), d['af'], int(d.get('li') or 0), int(d.get('best_iter') or 0))
        prev = out.get(key)
        if prev is None:
            out[key] = d
    return out

def pctl(a, q):
    a = sorted(a)
    if not a: return None
    if len(a) == 1: return a[0]
    pos = (len(a)-1)*q/100.0
    lo = int(pos); hi = min(lo+1, len(a)-1)
    return a[lo] + (a[hi]-a[lo])*(pos-lo)

def author_fix(trajs):
    """R_best：每 episode 取全臂 final 最小值，负则整条轨迹加 -Rb（同 episode 全臂共享）。"""
    nmax = max(len(t) for t in trajs.values())
    fixed = {af: [] for af in trajs}
    for i in range(nmax):
        fins = [t[i][-1] for t in trajs.values() if len(t) > i]
        rb = min(fins) if fins else 0.0
        sh = -rb if rb < 0 else 0.0
        for af, t in trajs.items():
            if len(t) > i:
                fixed[af].append([v+sh for v in t[i]])
    return fixed

def pick_arm(store, kind, idx, af, li, it):
    """取某臂轨迹。FSAF 按训练档 it 精确匹配；其它臂与训练量无关（协议固定），
    按 (kind, idx, af) 取在库记录（优先 best_iter 大者）；经典 AF / MetaBO / TAF-ME 与 li 无关，li=5 档同样复用 li=0 的轨迹，否则 R_best 的臂集会随档位缺失。"""
    d = store.get((kind, idx, af, li, it))
    if d is not None:
        return d
    if af == 'FSAF':
        return None
    cands = [k for k in store if k[0] == kind and k[1] == idx and k[2] == af]
    if not cands:
        return None
    return store[sorted(cands, key=lambda k: -k[4])[0]]

def cell_trajs(store, kind, idx, iters_li):
    """返回 {iter_label: trajs_dict}；trajs_dict 含该档下全部在库臂（用于 R_best 共享平移）。
    经典 AF / MetaBO / TAF-ME 的轨迹与训练档无关，三档共用同一份，保证 R_best 平移可比。"""
    res = {}
    for lab, it, li in iters_li:
        trajs = {}
        for af in BASE_ARMS + ('TAF-ME',):
            d = pick_arm(store, kind, idx, af, li, it)
            if d:
                trajs[af] = d['trajectories']
        if trajs:
            res[lab] = author_fix(trajs)
    return res

TAGS = [('300', 300, 0), ('710', 710, 0), ('1000', 999, 0)]
ADAPT_TAGS = [('710', 710, 5), ('1000', 999, 5)]

store = load()
L = []
L.append('# FSAF 训练量敏感性表（自动生成）')
L.append('')
L.append('口径：author（R_best 同 episode 全臂共享偏移，论文 Table 2 口径），数值 ×100。')
L.append('每档均用 li=0（未适配权重 weights_<iter>），三档之间**只改训练量**，协议其余部分完全一致。')
L.append('')

def build(kind, cells, tags, header_extra):
    rows = []
    for name, idx in cells:
        tr = cell_trajs(store, kind, idx, tags)
        row = {}
        for lab, it, li in tags:
            if lab not in tr or 'FSAF' not in tr[lab]:
                row[lab] = None; continue
            t = tr[lab]['FSAF']
            q = 50 if (kind == 'gp' and name.endswith('_3D')) else (100 if kind == 'gp' else 80)
            vals = [ep[q-1] for ep in t if len(ep) >= q]
            row[lab] = pctl(vals, 50) if vals else None
        rows.append((name, row))
    return rows

L.append('## GP 八格（T=100，3D 取 step50 的 p50，5D 取 step100 的 p50）')
L.append('')
L.append('| 格 | step | 300 轮 | 710 轮 | 1000 轮(999) | 710→1000 Δ |')
L.append('|---|---|---|---|---|---|')
grows = build('gp', CELLS3 + CELLS5, TAGS, '')
for name, row in grows:
    q = 50 if name.endswith('_3D') else 100
    def f(x):
        return '—' if x is None else '%.2f' % (x*100)
    d = '—' if (row['710'] is None or row['1000'] is None) else '%.2f' % ((row['1000']-row['710'])*100)
    L.append('| %s | %d | %s | %s | %s | %s |' % (name, q, f(row['300']), f(row['710']), f(row['1000']), d))

L.append('')
L.append('## 黑盒五函数（T=80，p50@step80）')
L.append('')
L.append('| 函数 | 300 轮 | 710 轮 | 1000 轮(999) | 710→1000 Δ |')
L.append('|---|---|---|---|---|')
brows = build('bb', BB, TAGS, '')
for name, row in brows:
    def f(x):
        return '—' if x is None else '%.2f' % (x*100)
    d = '—' if (row['710'] is None or row['1000'] is None) else '%.2f' % ((row['1000']-row['710'])*100)
    L.append('| %s | %s | %s | %s | %s |' % (name, f(row['300']), f(row['710']), f(row['1000']), d))

L.append('')
L.append('## 附表：5-shot 适配档（li=5，论文 Table 2 口径）710 vs 1000')
L.append('')
L.append('| 格/函数 | 710 轮 | 1000 轮(999) | Δ |')
L.append('|---|---|---|---|')
arows = build('gp', CELLS3 + CELLS5, ADAPT_TAGS, '')
for name, row in arows:
    def f(x):
        return '—' if x is None else '%.2f' % (x*100)
    d = '—' if (row['710'] is None or row['1000'] is None) else '%.2f' % ((row['1000']-row['710'])*100)
    L.append('| %s | %s | %s | %s |' % (name, f(row['710']), f(row['1000']), d))
abrows = build('bb', BB, ADAPT_TAGS, '')
for name, row in abrows:
    def f(x):
        return '—' if x is None else '%.2f' % (x*100)
    d = '—' if (row['710'] is None or row['1000'] is None) else '%.2f' % ((row['1000']-row['710'])*100)
    L.append('| %s | %s | %s | %s |' % (name, f(row['710']), f(row['1000']), d))

L.append('')
L.append('## 读数说明')
L.append('')
gp_imp = sum(1 for n,r in grows if r['710'] is not None and r['1000'] is not None and r['1000'] < r['710'])
gp_n = sum(1 for n,r in grows if r['710'] is not None and r['1000'] is not None)
bb_imp = sum(1 for n,r in brows if r['710'] is not None and r['1000'] is not None and r['1000'] < r['710'])
bb_n = sum(1 for n,r in brows if r['710'] is not None and r['1000'] is not None)
if gp_n:
    L.append('- GP：710→1000 轮后 %d/%d 格 p50 下降（改善）。' % (gp_imp, gp_n))
if bb_n:
    L.append('- 黑盒：710→1000 轮后 %d/%d 个函数 p50 下降。' % (bb_imp, bb_n))
if not gp_n and not bb_n:
    L.append('- 1000 轮（末轮编号 999）档评测尚未出数，本表暂只有 300 / 710 两列；出数后本脚本重跑即自动补齐第三列与 Δ。')
# 300 vs 710 的读数（两列都已全量出数）
gp_dn = sum(1 for n, r in grows if r['300'] is not None and r['710'] is not None and r['710'] < r['300'])
gp_c = sum(1 for n, r in grows if r['300'] is not None and r['710'] is not None)
gp_up = sum(1 for n, r in grows if r['300'] is not None and r['710'] is not None and r['710'] > r['300'])
if gp_c:
    L.append('- GP：300→710 轮后 %d/%d 格 p50 下降、%d 格上升（其余持平）。' % (gp_dn, gp_c, gp_up))
bb_dn = sum(1 for n, r in brows if r['300'] is not None and r['710'] is not None and r['710'] < r['300'])
bb_c = sum(1 for n, r in brows if r['300'] is not None and r['710'] is not None)
if bb_c:
    L.append('- 黑盒：300→710 轮后 %d/%d 个函数 p50 下降（黑盒无 300 轮档数据时为 0/0，见 D1）。' % (bb_dn, bb_c))
if gp_n or bb_n:
    _tot = gp_n + bb_n
    _imp = gp_imp + bb_imp
    L.append('- 该表是 A3 偏差 D1（训练轮数）的直接对照证据：710→1000 轮共 %d 个格/函数可对照，其中 %d 个 p50 下降。训练量继续增加带来的改善是分格、非全局的，因此「训练不足」只能解释部分差距。' % (_tot, _imp))
else:
    L.append('- 该表是 A3 偏差 D1（训练轮数）的直接对照证据：若训练量翻倍仍不改善，说明「训练不足」不能解释 FSAF 与论文的差距。')
L.append('')

txt = '\n'.join(L)
open(os.path.join(OUT, 'a3_tab_trainbudget.md'), 'w', encoding='utf-8').write(txt)
print('wrote out/a3_tab_trainbudget.md %d chars' % len(txt))
print(txt)