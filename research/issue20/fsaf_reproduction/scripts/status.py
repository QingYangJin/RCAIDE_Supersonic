# -*- coding: utf-8 -*-
import glob, json, os, time
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
RES = os.path.join(OUT, 'a3res')
def js(p, d=None):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return d
def n_done(name, key='out', sub='a3res'):
    jobs = js(os.path.join(OUT, name), []) or []
    n = 0
    for j in jobs:
        d = js(os.path.join(HERE, j[key]), {})
        if d.get('ok'): n += 1
    return n, len(jobs)
def main():
    ok = bad = 0
    for p in glob.glob(os.path.join(RES, '*.json')):
        d = js(p, {})
        if d.get('ok'): ok += 1
        else: bad += 1
    j710 = n_done('_a3jobs_fsaf710_adapt_all.json')
    j1000 = n_done('_a3jobs_fsaf1000_adapt_all.json')
    adapt1000 = len(glob.glob(os.path.join(OUT, 'a3_adapt_*_b1000.json')))
    seeds = [d for d in glob.glob(os.path.join(HERE, 'fsaf_src', 'fsaf', 'log', 'FSAF-GP-v0', '2026-12-06-*'))]
    sd = ''
    if seeds:
        last = max(seeds)
        st = glob.glob(os.path.join(last, 'stats_*'))
        its = sorted(int(os.path.basename(p).split('_')[1]) for p in st)
        sd = '%s max=%d n=%d' % (os.path.basename(last), its[-1] if its else -1, len(its))
    sweep = js(os.path.join(OUT, 'a1_seed_sweep.json'), {}) or {}
    print('time      %s' % time.strftime('%Y-%m-%d %H:%M:%S'))
    print('a3res     ok=%d bad=%d adapt_json=%d' % (ok, bad, len(glob.glob(os.path.join(OUT, 'a3_adapt_*.json')))))
    print('jobs710   %d/%d   jobs1000 %d/%d   adapt1000=%d' % (j710[0], j710[1], j1000[0], j1000[1], adapt1000))
    _sk = [(r.get('seed'), r.get('ok')) for r in sweep] if isinstance(sweep, list) else list(sweep.keys())
    print('seed100   %s  sweep=%s' % (sd or 'none', _sk or '无'))
    for m in ['.fsaf710_ready', '.fsaf710_adapt_launched', '.finalize_done', '.fsaf1000_done']:
        print('mark      %-28s %s' % (m, os.path.exists(os.path.join(OUT, m))))
main()