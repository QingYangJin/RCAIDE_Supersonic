import os, io, json, glob, datetime
H = 'D:/RCAIDE/research/fsaf_reproduction'
B2 = os.path.join(H, 'out', 'b2')
OUTD = os.path.join(H, 'out', 'b2_config')
CELLS = {'B01':('gp',0),'B02':('gp',1),'B03':('gp',2),'B04':('gp',3),'B05':('gp',6),'B06':('gp',7),'B07':('gp',4),'B08':('gp',5),'B09':('bb',0),'B10':('bb',1),'B11':('bb',2),'B12':('bb',3),'B13':('bb',4)}
NINIT = {'gp': {i:10 for i in range(8)}, 'bb': {0:5,1:5,2:0,3:0,4:10}}
ADAPT = {'FSAF': 250}
EQ_ARMS = ['FSAF','iclr2020_MetaBO','EI','PI','GP-UCB','MES','TAF-ME']
XT_ARMS = ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES']
BUDGET = 500

def load(p):
    try:
        d = json.load(io.open(p, encoding='utf-8'))
        return d if isinstance(d, dict) else None
    except Exception:
        return None

def armrec(kind, idx, af, mode):
    if mode == 'extended':
        pats = ['b2_%s_%d_%s.json' % (kind, idx, af), 'b2x_%s_%d_%s.json' % (kind, idx, af)]
    else:
        pats = ['b2e_%s_%d_%s.json' % (kind, idx, af)]
    for q in pats:
        p = os.path.join(B2, q)
        if os.path.exists(p):
            d = load(p)
            if not d or d.get('ok') is not True:
                return None
            T = d.get('T'); ne = d.get('n_episodes'); nw = d.get('n_workers')
            sd = d.get('seeds') or []
            return {'arm': af, 'T': T, 'n_init': NINIT[kind][idx],
                    'adapt_cost': ADAPT.get(af, 0),
                    'total_calls': NINIT[kind][idx] + ADAPT.get(af, 0) + int(T),
                    'n_episodes': ne, 'n_workers': nw,
                    'n_seeds': len(sd), 'seeds_first': sd[:3], 'seeds_last': sd[-2:],
                    'best_iter': d.get('best_iter'), 'load_iter': d.get('load_iter'),
                    'adapt': d.get('adapt'), 'li': d.get('li'),
                    'shot_path': d.get('shot_path'), 'model': d.get('model'),
                    'n_trajectories': d.get('n_trajectories'), 'wall_s': d.get('wall_s'),
                    'source': os.path.basename(p)}
    return None

os.makedirs(OUTD, exist_ok=True)
summary = []
for code, (kind, idx) in sorted(CELLS.items()):
    for mode in ('extended', 'equal_cost'):
        arms = EQ_ARMS if mode == 'equal_cost' else (XT_ARMS if kind == 'gp' else XT_ARMS + ['TAF-ME'])
        recs = [r for r in (armrec(kind, idx, a, mode) for a in arms) if r]
        cfg = {'cell': code, 'kind': kind, 'idx': idx, 'mode': mode,
               'n_init': NINIT[kind][idx], 'total_budget_per_task': BUDGET if mode == 'equal_cost' else None,
               'arms_expected': arms, 'arms_present': [r['arm'] for r in recs],
               'n_arms_present': len(recs), 'n_arms_expected': len(arms),
               'complete': len(recs) == len(arms), 'arms': recs,
               'generated': datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}
        fn = os.path.join(OUTD, '%s_%s.json' % (code, mode))
        io.open(fn, 'w', encoding='utf-8').write(json.dumps(cfg, ensure_ascii=False, indent=1))
        summary.append((code, mode, len(recs), len(arms)));

lines = ['# B2 逐格配置（扩展 horizon / 等总预算）', '',
         '本表由 b2_config_export.py 从结果 JSON 自动生成，登记每格每臂实际生效的 T、初始点、适配计费、总真实调用数、seed 数、checkpoint 与适配档。', '',
         '等总预算口径：total_calls = n_init + adapt_cost + T = 500（FSAF 的 adapt_cost = 5 x 50 = 250）。', '',
         '| 格 | 模式 | 已到臂 | 应有臂 |', '|---|---|---|---|']
for c, m, a, b in summary:
    lines.append('| %s | %s | %d | %d |' % (c, m, a, b))
lines.append('')
fe = sum(1 for c, m, a, b in summary if m == 'extended' and a == b)
ee = sum(1 for c, m, a, b in summary if m == 'equal_cost' and a == b)
lines.append('臂齐的格：扩展 horizon %d/13，等总预算 %d/13。' % (fe, ee))
io.open(os.path.join(H, 'out', 'B2_configs.md'), 'w', encoding='utf-8').write(chr(10).join(lines))
print('[ok] configs %d files | extended_full=%d equal_full=%d' % (len(summary), fe, ee))