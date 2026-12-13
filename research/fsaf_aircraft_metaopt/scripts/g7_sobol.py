# -*- coding: utf-8 -*-
"""G7 DOE：Sobol 联合采样（Issue #23 §8）。

D01 与 D02 各 64 点（2^6），共 128 点。
Sobol 序列用 scipy.stats.qmc.Sobol，scramble=True，seed 固定。
每点走完整 G2 评价器（含结构重量、油箱容积、失速裕度）。
"""
import os, sys, io, json, time, subprocess
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
PY   = sys.executable
EVAL = os.path.join(HERE, 'g2_evaluator.py')
RES  = os.path.join(ROOT, 'results')
TMP  = os.path.join(RES, 'tmp', 'sobol')
sys.path.insert(0, HERE)
from g2_evaluator import VARS, X0, LO, HI, NAMES, TASK_MATRIX


def sobol_points(n, seed):
    from scipy.stats import qmc
    sampler = qmc.Sobol(d=len(NAMES), scramble=True, seed=seed)
    u = sampler.random(n)
    pts = []
    for row in u:
        x = {}
        for i, k in enumerate(NAMES):
            x[k] = LO[k] + row[i] * (HI[k] - LO[k])
        pts.append(x)
    return pts


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--n', type=int, default=64)
    ap.add_argument('--tasks', default='D01,D02')
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--seed', type=int, default=20261213)
    a = ap.parse_args()
    os.makedirs(TMP, exist_ok=True)
    jobs = []
    # 确定性 seed 偏移：Python 的 hash(str) 跨进程随机化（PYTHONHASHSEED），
    # 用它做 seed 会破坏可重复性，故改用任务名在任务矩阵中的序号。
    task_order = sorted(TASK_MATRIX.keys())
    seeds = {}
    for tname in a.tasks.split(','):
        if tname not in TASK_MATRIX:
            print('unknown task %s; valid: %s' % (tname, task_order)); sys.exit(2)
        seed = a.seed + 1000 * task_order.index(tname)
        seeds[tname] = seed
        pts = sobol_points(a.n, seed)
        for i, x in enumerate(pts):
            jobs.append(('sobol_%s_%03d' % (tname, i), x, tname))
    n = len(jobs)
    print('=== G7 Sobol DOE：%d 点（%s x %d），并发 %d ===' % (
        n, a.tasks, a.n, a.workers), flush=True)
    env = dict(os.environ)
    env.update({'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1',
                'MKL_NUM_THREADS': '1', 'PYTHONIOENCODING': 'utf-8'})
    running, queue, res = [], list(jobs), []
    t0 = time.time()
    while queue or running:
        while queue and len(running) < a.workers:
            tag, x, tname = queue.pop(0)
            outp = os.path.join(TMP, tag + '.json')
            fo = open(os.path.join(TMP, tag + '.log'), 'wb')
            fe = open(os.path.join(TMP, tag + '.err'), 'wb')
            cmd = [PY, '-u', EVAL, '--task', tname, '--x', json.dumps(x), '--out', outp]
            p = subprocess.Popen(cmd, stdout=fo, stderr=fe, env=env, cwd=HERE)
            running.append((p, tag, x, tname, time.time(), outp, fo, fe))
        time.sleep(2.0)
        still = []
        for (p, tag, x, tname, t1, outp, fo, fe) in running:
            rc = p.poll()
            if rc is None:
                still.append((p, tag, x, tname, t1, outp, fo, fe)); continue
            fo.close(); fe.close()
            dt = time.time() - t1
            rec = {'tag': tag, 'task': tname, 'x': x, 'wall_s': round(dt, 1), 'rc': rc}
            try:
                j = json.loads(io.open(outp, encoding='utf-8').read())
                rec.update({'feasible': j.get('feasible'),
                            'objective': j.get('objective_fuel_kg'),
                            'diagnostic': j.get('diagnostic_fuel_kg'),
                            'codes': j.get('failure_codes'),
                            'margins': j.get('constraint_margins'),
                            'summary': j.get('summary'),
                            'cache_hit': j.get('cache_hit'), 'key': j.get('key')})
            except Exception as e:
                rec['parse_error'] = str(e)[:200]
            res.append(rec)
            if len(res) % 8 == 0 or len(res) == n:
                nf = sum(1 for z in res if z.get('feasible'))
                print('[%3d/%3d] 可行 %d  最近: %-20s obj=%-11s wall=%4.0fs %s' % (
                    len(res), n, nf, tag,
                    ('%.3f' % rec['objective']) if rec.get('objective') else 'None',
                    dt, ','.join(rec.get('codes') or [])[:50] or 'OK'), flush=True)
        running = still
    total = time.time() - t0
    out = {'n_points': n, 'concurrency': a.workers, 'base_seed': a.seed,
           'task_seeds': seeds,
           'total_wall_s': round(total, 1),
           'throughput_pts_per_hour': round(3600.0 * n / total, 2),
           'results': sorted(res, key=lambda r: r['tag'])}
    p2 = os.path.join(RES, 'g7_sobol.json')
    io.open(p2, 'w', encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    nf = sum(1 for z in res if z.get('feasible'))
    print(chr(10) + '[OK] %s' % p2, flush=True)
    print('总墙钟 %.1f s  吞吐 %.2f 点/h  可行 %d/%d (%.1f%%)' % (
        total, out['throughput_pts_per_hour'], nf, n, 100.0 * nf / n), flush=True)
    if nf / n < 0.20:
        print('[H5 停机] 开发集可行率 < 20%%，需排查几何边界/物理模型', flush=True)


if __name__ == '__main__':
    main()