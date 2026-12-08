# -*- coding: utf-8 -*-
"""把统一队列拆成两个互斥分片：extended-BB 与 equal_cost 全部。"""
import io, json, os
H = r'D:/RCAIDE/research/fsaf_reproduction'
B2 = os.path.join(H, 'out', 'b2')
q = json.load(io.open(os.path.join(H, 'out', '_b2q_unified.json'), encoding='utf-8'))

def okp(j):
    p = j['out'] if os.path.isabs(j['out']) else os.path.join(H, j['out'])
    try:
        return bool(json.load(io.open(p, encoding='utf-8')).get('ok'))
    except Exception:
        return False

ext_bb = [j for j in q if j['name'].startswith('b2x_bb_') and not okp(j)]
eq_all = [j for j in q if j['name'].startswith('b2e_') and not okp(j)]
print('ext_bb pending', len(ext_bb), 'eq pending', len(eq_all))
io.open(os.path.join(H, 'out', '_b2q_ext_bb.json'), 'w', encoding='utf-8').write(json.dumps(ext_bb, ensure_ascii=False, indent=1))
io.open(os.path.join(H, 'out', '_b2q_eq_all.json'), 'w', encoding='utf-8').write(json.dumps(eq_all, ensure_ascii=False, indent=1))
print('names ext_bb head', [j['name'] for j in ext_bb[:4]])
print('names eq head', [j['name'] for j in eq_all[:4]])