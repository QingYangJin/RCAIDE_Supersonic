# -*- coding: utf-8 -*-
"""Refresh out/a1_seed_summary_300.json only when the 300-iter sweep has >=3 ok seeds.

Keeps refresh_all idempotent while D2 (3 seeds x 300 iters) is still running.
"""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')
OUT = os.path.join(HERE, 'out')
SWEEP = os.path.join(OUT, 'a1_seed_sweep_300.json')
SUM = os.path.join(OUT, 'a1_seed_summary_300.json')


def main():
    ok = 0
    if os.path.exists(SWEEP):
        try:
            rows = json.load(open(SWEEP, encoding='utf-8')) or []
        except Exception:
            rows = []
        ok = len(set(int(r['seed']) for r in rows
                     if r.get('ok') and int(r.get('iters') or 0) == 300))
    if ok < 3:
        print('[skip] 300-sweep not ready (ok=%d/3)' % ok)
        return 0
    r = subprocess.run([PY, os.path.join(HERE, 'a1_seed_summary.py'),
                        '--iters', '300', '--sweep', SWEEP,
                        '--out', os.path.join(OUT, 'a1_seed_summary_300')],
                       cwd=HERE)
    if r.returncode != 0:
        print('[FAIL] a1_seed_summary --iters 300 rc=%d' % r.returncode)
        return r.returncode
    d = json.load(open(SUM, encoding='utf-8'))
    cs = d.get('cross_seed') or {}
    print('[OK] a1_seed_summary_300 n=%s mean=%s cv=%s' % (cs.get('n'), cs.get('mean'), cs.get('cv')))
    return 0


if __name__ == '__main__':
    sys.exit(main())