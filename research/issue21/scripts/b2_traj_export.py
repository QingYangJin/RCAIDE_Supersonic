# -*- coding: utf-8 -*-
"""B2 逐 episode 轨迹导出：13 格 x 2 模式（extended / equal_cost）。

产物: <HERE>/out/b3_traj/<Bxx>_<mode>.tar.gz
  内含每臂 <Bxx>_<arm>.csv.gz（episode,step,simple_regret）与 <Bxx>_final.csv
"""
import os, io, json, glob, gzip, tarfile, csv

H = os.path.dirname(os.path.abspath(__file__))
B2 = os.path.join(H, 'out', 'b2')
OUT = os.path.join(H, 'out', 'b3_traj')
CELLS = [('B01', 'gp', 0, 7), ('B02', 'gp', 1, 7), ('B03', 'gp', 2, 7), ('B04', 'gp', 3, 7),
         ('B05', 'gp', 6, 7), ('B06', 'gp', 7, 7), ('B07', 'gp', 4, 7), ('B08', 'gp', 5, 7),
         ('B09', 'bb', 0, 8), ('B10', 'bb', 1, 8), ('B11', 'bb', 2, 8), ('B12', 'bb', 3, 8), ('B13', 'bb', 4, 8)]
GP = ['FSAF', 'iclr2020_MetaBO', 'MetaBO-T', 'EI', 'PI', 'GP-UCB', 'MES']
BB = GP + ['TAF-ME']
EQ = ['FSAF', 'iclr2020_MetaBO', 'EI', 'PI', 'GP-UCB', 'MES', 'TAF-ME']


def arms_for(kind, mode):
    if mode == 'equal_cost':
        return EQ
    return GP if kind == 'gp' else BB


def one(code, kind, idx, mode, tmp):
    tag = 'b2x' if mode == 'extended' else 'b2e'
    arms = arms_for(kind, mode)
    got = {}
    for a in arms:
        p = os.path.join(B2, '%s_%s_%d_%s.json' % (tag, kind, idx, a))
        if not os.path.exists(p):
            continue
        try:
            d = json.load(io.open(p, encoding='utf-8'))
        except Exception:
            continue
        if not d.get('ok'):
            continue
        got[a] = d
    if not got:
        return None, 0, len(arms)
    files, finals = [], []
    for a, d in got.items():
        trajs = d.get('trajectories') or []
        seeds = d.get('seeds') or []
        fp = os.path.join(tmp, '%s_%s_%s.csv.gz' % (code, mode, a))
        with gzip.open(fp, 'wt', encoding='utf-8', newline='') as f:
            w = csv.writer(f)
            w.writerow(['episode', 'step', 'simple_regret'])
            for ei, tr in enumerate(trajs):
                for si, v in enumerate(tr):
                    w.writerow([ei, si + 1, '%.10g' % v])
        files.append(fp)
        for ei, fr in enumerate(d.get('final_regrets') or []):
            finals.append([code, mode, a, ei, seeds[ei] if ei < len(seeds) else '', '%.10g' % fr])
    fp = os.path.join(tmp, '%s_%s_final.csv' % (code, mode))
    with io.open(fp, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['cell', 'mode', 'arm', 'episode', 'seed', 'final_simple_regret'])
        w.writerows(finals)
    files.append(fp)
    tp = os.path.join(OUT, '%s_%s.tar.gz' % (code, mode))
    with tarfile.open(tp, 'w:gz') as tgz:
        for f in files:
            tgz.add(f, arcname=os.path.basename(f))
    return tp, len(got), len(arms)


def main():
    os.makedirs(OUT, exist_ok=True)
    tmp = os.path.join(OUT, '_tmp2')
    os.makedirs(tmp, exist_ok=True)
    tot = 0
    for mode in ('extended', 'equal_cost'):
        print('=== %s ===' % mode)
        for code, kind, idx, need in CELLS:
            tp, n, na = one(code, kind, idx, mode, tmp)
            if tp:
                tot += 1
                print('%s arms=%d/%d %s %.1f KB' % (code, n, na, os.path.basename(tp), os.path.getsize(tp) / 1024.0))
            else:
                print('%s (no data)' % code)
    print('exported %d cell-mode tar.gz -> %s' % (tot, OUT))


if __name__ == '__main__':
    main()
