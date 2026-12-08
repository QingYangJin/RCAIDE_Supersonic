# -*- coding: utf-8 -*-
"""合并三片剩余队列为单一 LPT 队列（按预估工时降序）。"""
import os, json, glob
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
RATE_GP = {'EI':0.043,'PI':0.043,'GP-UCB':0.043,'MES':0.075,'FSAF':0.109,'iclr2020_MetaBO':0.082,'MetaBO-T':0.078,'TAF-ME':0.258}
RATE_BB = {'EI':0.033,'PI':0.034,'GP-UCB':0.033,'MES':0.064,'FSAF':0.097,'iclr2020_MetaBO':0.078,'MetaBO-T':0.066,'TAF-ME':0.290}
def arg(j, k):
    a = j['args']
    return a[a.index(k)+1]
def est(j):
    kind = arg(j,'--kind'); af = arg(j,'--af')
    T = int(arg(j,'--T')); ne = int(arg(j,'--n-episodes'))
    r = (RATE_GP if kind=='gp' else RATE_BB).get(af, 0.08)
    return T*ne*r + (260 if af=='FSAF' else 0)
def ok_already(j):
    p = os.path.join(HERE, j['out']) if not os.path.isabs(j['out']) else j['out']
    if not os.path.exists(p): return False
    try:
        with open(p,'r',encoding='utf-8') as f: d = json.load(f)
        return bool(d.get('ok'))
    except Exception:
        return False
names = ['_b2q_tafme.json','_b2q_ext_rest.json','_b2q_eq_rest.json']
jobs = []
for n in names:
    p = os.path.join(OUT, n)
    if not os.path.exists(p):
        print('[warn] missing', n); continue
    with open(p,'r',encoding='utf-8') as f: js = json.load(f)
    jobs.extend(js)
seen = set(); uniq = []
for j in jobs:
    if j['name'] in seen: continue
    seen.add(j['name']); uniq.append(j)
pend = [j for j in uniq if not ok_already(j)]
pend.sort(key=lambda j: -est(j))
tot = sum(est(j) for j in pend)/3600.0
dst = os.path.join(OUT, '_b2q_all_lpt.json')
with open(dst,'w',encoding='utf-8') as f: json.dump(pend, f, ensure_ascii=False, indent=1)
print('[write]', dst, 'n=%d est=%.1fh' % (len(pend), tot))
for j in pend[:12]:
    print('  %8.2fh %s' % (est(j)/3600.0, j['name']))