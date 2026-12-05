# -*- coding: utf-8 -*-
"""从 checkpoint 文件的 mtime 实测训练节拍，推算 710 / 1000 轮 ETA。"""
import os, sys, time, json, glob

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, 'fsaf_src', 'fsaf', 'log', 'FSAF-GP-v0', '2026-12-05-15-09-43')


def main():
    ap_iter = None
    items = []
    for p in glob.glob(os.path.join(LOG, 'stats_*')):
        b = os.path.basename(p)
        try:
            it = int(b.split('_')[1])
        except Exception:
            continue
        items.append((it, os.path.getmtime(p)))
    items.sort()
    if len(items) < 3:
        print('not enough checkpoints'); return 1
    last_it, last_t = items[-1]
    # 用最近 K 个 checkpoint 的线性回归斜率（iter -> mtime）
    K = min(8, len(items))
    pts = items[-K:]
    n = len(pts)
    sx = sum(x for x, _ in pts); sy = sum(y for _, y in pts)
    sxx = sum(x * x for x, _ in pts); sxy = sum(x * y for x, y in pts)
    den = n * sxx - sx * sx
    slope = (n * sxy - sx * sy) / den if den else None
    if not slope or slope <= 0:
        print('bad slope'); return 1
    now = time.time()
    out = {'last_iter': last_it, 'last_mtime': last_t,
           'sec_per_iter_recent': slope, 'window': K,
           'asof': now, 'eta': {}}
    # 训练终止条件是 n_timesteps >= max_steps(128000)，n_iters 从 0 起算，
    # 因此「1000 轮」的最后一个 checkpoint 编号是 999（n_iters 0..999 共 1000 次）。
    FINAL = 999
    for target in (100, 300, 500, 710):
        if target <= last_it:
            out['eta'][target] = {'done': True}
            continue
        dt = (target - last_it) * slope
        out['eta'][target] = {'done': False, 'sec': dt,
                              'at': time.strftime('%Y-%m-%d %H:%M', time.localtime(last_t + dt))}
    if last_it >= FINAL:
        out['eta'][1000] = {'done': True, 'final_checkpoint': last_it}
    else:
        dt = (FINAL - last_it) * slope
        out['eta'][1000] = {'done': False, 'sec': dt, 'final_checkpoint': FINAL,
                           'at': time.strftime('%Y-%m-%d %H:%M', time.localtime(last_t + dt))}
    out['final_checkpoint'] = FINAL
    for target in ():
        if False:
            pass
        dt = (target - last_it) * slope
        out['eta'][target] = {'done': False, 'sec': dt,
                              'at': time.strftime('%Y-%m-%d %H:%M', time.localtime(last_t + dt))}
    out['elapsed_s'] = last_t - items[0][1]
    out['avg_batch_size_note'] = 'slope from last %d checkpoints' % K
    json.dump(out, open(os.path.join(HERE, 'out', 'a1_eta.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print('last_iter=%d  sec/iter=%.1f (window=%d)' % (last_it, slope, K))
    print('  as-of %s, %.1f min/10 iter' % (time.strftime('%H:%M:%S', time.localtime(now)), slope * 10 / 60.0))
    for t in (300, 500, 710, 1000):
        e = out['eta'][t]
        if e.get('done'):
            print('  iter %4d: DONE' % t)
        else:
            print('  iter %4d: +%.2f h  -> %s' % (t, e['sec'] / 3600.0, e['at']))
    return 0


if __name__ == '__main__':
    sys.exit(main())