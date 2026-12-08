# -*- coding: utf-8 -*-
"""B1/B2 逐格配置导出：Issue #21 B3 要求每个图号交付「配置」。

读 out/b1/b1_<kind>_<idx>_<af>.json 与 out/b2/<tag>_<kind>_<idx>_<af>.json，
抽出运行时实际生效的协议字段与 seed 列表，落 out/b1_config/<Bxx>.json 与 out/B1_configs.md。
"""
import io, os, json, glob

H = os.path.dirname(os.path.abspath(__file__))
B1 = os.path.join(H, 'out', 'b1')
B2 = os.path.join(H, 'out', 'b2')
OUTD = os.path.join(H, 'out', 'b1_config')
CELLS = [('B01','gp',0,'Matern-3/2 3D'),('B02','gp',1,'Matern-3/2 5D'),('B03','gp',2,'RBF 3D'),('B04','gp',3,'RBF 5D'),
         ('B05','gp',6,'SM[0.2,0.4,0.8] 3D'),('B06','gp',7,'SM[0.2,0.4,0.8] 5D'),('B07','gp',4,'SM[0.3,0.6,0.9] 3D'),
         ('B08','gp',5,'SM[0.3,0.6,0.9] 5D'),('B09','bb',0,'Styblinski-Tang 2D'),('B10','bb',1,'Eggholder 2D'),
         ('B11','bb',2,'Ackley 2D'),('B12','bb',3,'Dixon-Price 7D'),('B13','bb',4,'Powell 10D')]
FIELDS = ['kind','idx','dim','kernel','periods','T','n_episodes','n_workers','best_iter','load_iter',
          'adapt','li','shot_path','model','deterministic','wall_s']

def grab(p):
    try:
        d = json.load(io.open(p, encoding='utf-8'))
    except Exception:
        return None
    if not d.get('ok'):
        return None
    o = {}
    for k in FIELDS:
        o[k] = d.get(k)
    sd = d.get('seeds') or []
    o['n_seeds'] = len(sd)
    o['seeds_first'] = sd[:3]
    o['seeds_last'] = sd[-2:] if sd else []
    o['n_trajectories'] = d.get('n_trajectories')
    return o

def main():
    if not os.path.isdir(OUTD):
        os.makedirs(OUTD)
    rows = []
    for code, kind, idx, name in CELLS:
        cfg = {'cell': code, 'name': name, 'kind': kind, 'idx': idx, 'B1_original': {}, 'B2_extended': {}, 'B2_equal_cost': {}}
        for a in ['FSAF','iclr2020_MetaBO','MetaBO-T','EI','PI','GP-UCB','MES','TAF-ME']:
            p1 = os.path.join(B1, 'b1_%s_%d_%s.json' % (kind, idx, a))
            o = grab(p1)
            if o:
                cfg['B1_original'][a] = o
            for mode, tag in (('B2_extended','b2x'), ('B2_equal_cost','b2e')):
                p2 = os.path.join(B2, '%s_%s_%d_%s.json' % (tag, kind, idx, a))
                o2 = grab(p2)
                if o2:
                    cfg[mode][a] = o2
        cfg['n_arms'] = {'B1_original': len(cfg['B1_original']), 'B2_extended': len(cfg['B2_extended']), 'B2_equal_cost': len(cfg['B2_equal_cost'])}
        io.open(os.path.join(OUTD, '%s.json' % code), 'w', encoding='utf-8').write(
            json.dumps(cfg, indent=1, ensure_ascii=False))
        rows.append(cfg)
    L = []
    L.append('# B1/B2 逐格运行配置（Issue #21 B3 交付项）')
    L.append('')
    L.append('每格的完整配置见 data/b1_config/<Bxx>.json；下表为格内协议摘要（臂数 / T / n_episodes / n_workers / checkpoint / 适配档）。')
    L.append('')
    L.append('| 图号 | 函数 | B1 臂数 | B1 T | n_ep/n_workers | B1 FSAF checkpoint+适配 | B2x 臂数 | B2x T | B2e 臂数 | B2e T |')
    L.append('|---|---|---|---|---|---|---|---|---|---|')
    def sig(dd):
        if not dd:
            return '—', '—', '—'
        k0 = 'FSAF' if 'FSAF' in dd else sorted(dd)[0]
        e = dd[k0]
        ck = e.get('best_iter')
        ad = e.get('adapt')
        li = e.get('li')
        s = 'ck%s / adapt=%s / li=%s' % (ck, ad, li)
        return str(e.get('T')), '%s/%s' % (e.get('n_episodes'), e.get('n_workers')), s
    for c in rows:
        t1, n1, s1 = sig(c['B1_original'])
        tx, _, _ = sig(c['B2_extended'])
        te, _, _ = sig(c['B2_equal_cost'])
        L.append('| %s | %s | %d | %s | %s | %s | %d | %s | %d | %s |' % (
            c['cell'], c['name'], c['n_arms']['B1_original'], t1, n1, s1,
            c['n_arms']['B2_extended'], tx, c['n_arms']['B2_equal_cost'], te))
    L.append('')
    L.append('字段含义：`T` = horizon（优化步数）；`n_episodes/n_workers` = 独立配对实例数；`best_iter` = FSAF 训练 checkpoint；')
    L.append('`adapt` = 是否走 5-shot 适配；`li` = 适配迭代档（0 = 未适配权重）；`shot_path` = 适配产物目录名。')
    txt = chr(10).join(L)
    io.open(os.path.join(H, 'out', 'B1_configs.md'), 'w', encoding='utf-8').write(txt)
    print('[ok] out/B1_configs.md %d chars, %d per-cell json -> out/b1_config/' % (len(txt), len(rows)))

if __name__ == '__main__':
    main()