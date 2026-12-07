# -*- coding: utf-8 -*-
"""生成 B2 两类作业清单：
  1) extended horizon : GP T=200 / BB T=160，8 臂（含 TAF-ME）
  2) equal_cost      : 统一总预算 B=500 次真实调用；7 臂（MetaBO-T 标不可执行、不入主图）
计费：real_calls = n_init + adapt_cost + T
  - GP  : n_init=10；FSAF 适配 5-shot x T=50 = 250
  - BB  : n_inits=[5,5,0,0,10]；FSAF 适配同样 250
"""
import os, json, io

R = r'D:/RCAIDE/research/fsaf_reproduction'
OUT = os.path.join(R, 'out')
os.makedirs(OUT, exist_ok=True)

ARMS8 = ['FSAF', 'iclr2020_MetaBO', 'MetaBO-T', 'EI', 'PI', 'GP-UCB', 'MES', 'TAF-ME']
ARMS_EQ = ['FSAF', 'iclr2020_MetaBO', 'EI', 'PI', 'GP-UCB', 'MES', 'TAF-ME']
GP_N_INIT = 10
BB_N_INITS = [5, 5, 0, 0, 10]
ADAPT = {'FSAF': 250}
B_TOTAL = 500


def fsaf_extra(af):
    return ['--best-iter', '710', '--adapt', '1', '--li', '5'] if af == 'FSAF' else []


# ---------- 1) extended ----------
gp, bb = [], []
for idx in range(8):
    for af in ARMS8:
        a = ['--kind', 'gp', '--idx', str(idx), '--af', af,
             '--n-episodes', '100', '--n-workers', '100', '--T', '200'] + fsaf_extra(af)
        nm = 'b2x_gp_%d_%s' % (idx, af)
        gp.append({'name': nm, 'out': 'out/b2/%s.json' % nm, 'args': a})
for idx in range(5):
    for af in ARMS8:
        a = ['--kind', 'bb', '--idx', str(idx), '--af', af,
             '--n-episodes', '200', '--n-workers', '200', '--T', '160'] + fsaf_extra(af)
        nm = 'b2x_bb_%d_%s' % (idx, af)
        bb.append({'name': nm, 'out': 'out/b2/%s.json' % nm, 'args': a})
io.open(os.path.join(OUT, '_b2x_gp.json'), 'w', encoding='utf-8').write(
    json.dumps(gp, indent=1, ensure_ascii=False))
io.open(os.path.join(OUT, '_b2x_bb.json'), 'w', encoding='utf-8').write(
    json.dumps(bb, indent=1, ensure_ascii=False))

# ---------- 2) equal cost ----------
eqgp, eqbb = [], []
meta = []
for idx in range(8):
    ni = GP_N_INIT
    for af in ARMS_EQ:
        T = B_TOTAL - ni - ADAPT.get(af, 0)
        a = ['--kind', 'gp', '--idx', str(idx), '--af', af,
             '--n-episodes', '100', '--n-workers', '100', '--T', str(T)] + fsaf_extra(af)
        nm = 'b2e_gp_%d_%s' % (idx, af)
        eqgp.append({'name': nm, 'out': 'out/b2/%s.json' % nm, 'args': a})
        meta.append({'name': nm, 'kind': 'gp', 'idx': idx, 'arm': af, 'n_init': ni,
                     'adapt_cost': ADAPT.get(af, 0), 'T': T,
                     'real_calls': ni + ADAPT.get(af, 0) + T})
for idx in range(5):
    ni = BB_N_INITS[idx]
    for af in ARMS_EQ:
        T = B_TOTAL - ni - ADAPT.get(af, 0)
        a = ['--kind', 'bb', '--idx', str(idx), '--af', af,
             '--n-episodes', '200', '--n-workers', '200', '--T', str(T)] + fsaf_extra(af)
        nm = 'b2e_bb_%d_%s' % (idx, af)
        eqbb.append({'name': nm, 'out': 'out/b2/%s.json' % nm, 'args': a})
        meta.append({'name': nm, 'kind': 'bb', 'idx': idx, 'arm': af, 'n_init': ni,
                     'adapt_cost': ADAPT.get(af, 0), 'T': T,
                     'real_calls': ni + ADAPT.get(af, 0) + T})
io.open(os.path.join(OUT, '_b2e_gp.json'), 'w', encoding='utf-8').write(
    json.dumps(eqgp, indent=1, ensure_ascii=False))
io.open(os.path.join(OUT, '_b2e_bb.json'), 'w', encoding='utf-8').write(
    json.dumps(eqbb, indent=1, ensure_ascii=False))
io.open(os.path.join(OUT, '_b2e_ledger.json'), 'w', encoding='utf-8').write(
    json.dumps(meta, indent=1, ensure_ascii=False))

print('extended: gp=%d bb=%d' % (len(gp), len(bb)))
print('equal   : gp=%d bb=%d' % (len(eqgp), len(eqbb)))
print('equal ledger: %d entries, real_calls range %d..%d' % (
    len(meta), min(m['real_calls'] for m in meta), max(m['real_calls'] for m in meta)))