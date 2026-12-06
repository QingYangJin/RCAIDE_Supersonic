# -*- coding: utf-8 -*-
"""MetaBO-T 13 格批量调度（subprocess 并发，单格一个子进程）。"""
import os, sys, json, time, argparse, subprocess
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(HERE, 'env2', 'Scripts', 'python.exe')


def job(kind, idx, iters, force):
    out = os.path.join(HERE, 'out', 'metabot_%s%d.json' % (kind, idx))
    cmd = [PY, os.path.join(HERE, 'run_metabo_t.py'), '--kind', kind, '--idx', str(idx),
           '--iters', str(iters), '--out', out]
    if force:
        cmd.append('--force')
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    env['MPLBACKEND'] = 'Agg'
    env['MPLCONFIGDIR'] = os.path.join(HERE, '_mplcfg')
    t0 = time.time()
    p = subprocess.run(cmd, cwd=HERE, env=env, capture_output=True, text=True,
                       encoding='utf-8', errors='replace')
    wall = time.time() - t0
    ok = p.returncode == 0
    tail = (p.stdout or '')[-400:].replace('\n', ' | ')
    print('[%s] %s%d rc=%d wall=%.0fs %s' % ('OK' if ok else 'FAIL', kind, idx, p.returncode, wall,
                                              '' if ok else (p.stderr or '')[-500:]))
    return {'kind': kind, 'idx': idx, 'rc': p.returncode, 'wall_s': round(wall, 1),
            'ok': ok, 'tail': tail}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--concurrency', type=int, default=3)
    ap.add_argument('--iters', type=int, default=100)
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--kinds', default='gp,bb')
    a = ap.parse_args()
    jobs = []
    for k in a.kinds.split(','):
        k = k.strip()
        jobs += [(k, i) for i in range(8 if k == 'gp' else 5)]
    print('=== %d jobs concurrency=%d iters=%d ===' % (len(jobs), a.concurrency, a.iters))
    t0 = time.time()
    res = []
    with ThreadPoolExecutor(max_workers=a.concurrency) as ex:
        futs = [ex.submit(job, k, i, a.iters, a.force) for k, i in jobs]
        for f in futs:
            try:
                res.append(f.result())
            except Exception as e:
                res.append({'error': '%s: %s' % (type(e).__name__, e)})
            with open(os.path.join(HERE, 'out', 'metabot_all.json'), 'w', encoding='utf-8') as f2:
                json.dump({'elapsed_s': round(time.time() - t0, 1), 'results': res}, f2,
                          indent=2, ensure_ascii=False)
    print('=== ALL DONE %.1fs ok=%d/%d ===' % (time.time() - t0,
                                               sum(1 for r in res if r.get('ok')), len(res)))


if __name__ == '__main__':
    main()