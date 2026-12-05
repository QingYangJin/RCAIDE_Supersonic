# -*- coding: utf-8 -*-
"""查看 A1/A3 进度与守候器状态的一行式快照（只读）。"""
import glob, json, os, time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
RES = os.path.join(OUT, 'a3res')
LOG = os.path.join(HERE, 'fsaf_src', 'fsaf', 'log', 'FSAF-GP-v0', '2026-12-05-15-09-43')


def js(p, d=None):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return d


def main():
    stats = glob.glob(os.path.join(LOG, 'stats_*'))
    last = max([int(os.path.basename(p).split('_')[1]) for p in stats]) if stats else 0
    eta = js(os.path.join(OUT, 'a1_eta.json'), {}) or {}
    e = eta.get('eta') or {}
    ok = bad = 0
    for p in glob.glob(os.path.join(RES, '*.json')):
        d = js(p, {})
        if d.get('ok'): ok += 1
        else: bad += 1
    adapt = len(glob.glob(os.path.join(OUT, 'a3_adapt_*.json')))
    jobs = js(os.path.join(OUT, '_a3jobs_fsaf710_adapt_all.json'), []) or []
    done = 0
    for j in jobs:
        d = js(os.path.join(HERE, j['out']), {})
        if d.get('ok'): done += 1
    hb = ''
    p_hb = os.path.join(HERE, '_a3watch710_hb.log')
    if os.path.exists(p_hb):
        hb = open(p_hb, encoding='utf-8').read().strip().splitlines()[-1]
    print('time      %s' % time.strftime('%Y-%m-%d %H:%M:%S'))
    print('train     iter=%d  sec/iter=%.1f  ETA710=%s  ETA1000=%s' % (
        last, eta.get('sec_per_iter_recent') or 0,
        (e.get('710') or {}).get('at') or 'done', (e.get('1000') or {}).get('at') or 'done'))
    print('a3res     ok=%d bad=%d  adapt_json=%d  fsaf710_jobs=%d/%d' % (ok, bad, adapt, done, len(jobs)))
    print('watcher   %s' % hb)
    print('markers   ready=%s launch=%s adapt_done=%s finalize=%s' % (
        os.path.exists(os.path.join(OUT, '.fsaf710_ready')),
        os.path.exists(os.path.join(OUT, '.fsaf710_launch_lock')),
        os.path.exists(os.path.join(OUT, '.fsaf710_adapt_launched')),
        os.path.exists(os.path.join(OUT, '.finalize_done'))))


if __name__ == '__main__':
    main()