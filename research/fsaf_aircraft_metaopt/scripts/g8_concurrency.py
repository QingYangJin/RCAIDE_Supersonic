# -*- coding: utf-8 -*-
"""G8 资源实测（Issue #23 §9）：修复后评价器在并发 1/2/4/8 下的吞吐、内存、失败率。

注意：必须等其它批次跑完再执行，否则 CPU 争用会污染测量。
"""
import os, sys, io, json, time, subprocess, threading, ctypes
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
PY   = sys.executable
EVAL = os.path.join(HERE, 'g2_evaluator.py')
RES  = os.path.join(ROOT, 'results')
TMP  = os.path.join(RES, 'tmp', 'g8')
sys.path.insert(0, HERE)
from g2_evaluator import VARS, X0, LO, HI, NAMES, TASK_MATRIX


def mem_avail_gb():
    try:
        class M(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                        ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                        ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                        ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                        ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
        m = M(); m.dwLength = ctypes.sizeof(M)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullAvailPhys / 2**30, m.dwMemoryLoad
    except Exception:
        return -1.0, -1


def make_points(n, seed=20261213):
    rng = np.random.default_rng(seed)
    pts = []
    for _ in range(n):
        x = {}
        for k in NAMES:
            x[k] = LO[k] + rng.random() * (HI[k] - LO[k])
        pts.append(x)
    return pts


def run_level(conc, n, task='D01'):
    os.makedirs(TMP, exist_ok=True)
    pts = make_points(n, seed=777 + conc)
    env = dict(os.environ)
    env.update({'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1',
                'MKL_NUM_THREADS': '1', 'PYTHONIOENCODING': 'utf-8'})
    jobs = [('g8_c%d_%03d' % (conc, i), x, task) for i, x in enumerate(pts)]
    running, queue, res = [], list(jobs), []
    probe = {'min_avail': 99.0, 'max_load': 0}
    stop = {'v': False}
    def sampler():
        while not stop['v']:
            av, ld = mem_avail_gb()
            if av > 0:
                probe['min_avail'] = min(probe['min_avail'], av)
                probe['max_load'] = max(probe['max_load'], ld)
            time.sleep(2.0)
    th = threading.Thread(target=sampler, daemon=True); th.start()
    av0, ld0 = mem_avail_gb()
    t0 = time.time()
    while queue or running:
        while queue and len(running) < conc:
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
            rec = {'tag': tag, 'wall_s': round(dt, 1), 'rc': rc}
            try:
                j = json.loads(io.open(outp, encoding='utf-8').read())
                rec.update({'feasible': j.get('feasible'),
                            'objective': j.get('objective_fuel_kg'),
                            'codes': j.get('failure_codes'),
                            'cache_hit': j.get('cache_hit')})
            except Exception as e:
                rec['parse_error'] = str(e)[:160]
            res.append(rec)
        running = still
    total = time.time() - t0
    stop['v'] = True
    walls = [r['wall_s'] for r in res]
    ok = [r for r in res if 'parse_error' not in r]
    feas = [r for r in ok if r.get('feasible')]
    return {
        'concurrency': conc, 'n_points': n, 'task': task,
        'total_wall_s': round(total, 1),
        'per_point_wall_s_mean': round(sum(walls) / len(walls), 1),
        'per_point_wall_s_min': min(walls), 'per_point_wall_s_max': max(walls),
        'throughput_pts_per_hour': round(3600.0 * n / total, 2),
        'n_parsed': len(ok), 'n_feasible': len(feas), 'n_failed': n - len(ok),
        'mem_avail_start_gb': round(av0, 2),
        'mem_avail_floor_gb': round(probe['min_avail'], 2),
        'mem_peak_used_gb': round(av0 - probe['min_avail'], 2),
        'mem_load_max_pct': probe['max_load'],
    }


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--levels', default='1,2,4,8')
    ap.add_argument('--n', type=int, default=8)
    ap.add_argument('--task', default='D01')
    a = ap.parse_args()
    levels = [int(v) for v in a.levels.split(',')]
    out = {'task': a.task, 'n_per_level': a.n, 'levels': []}
    print('=== G8 资源实测：levels=%s, n=%d, task=%s ===' % (levels, a.n, a.task), flush=True)
    for c in levels:
        print('--- 并发 %d ---' % c, flush=True)
        r = run_level(c, a.n, a.task)
        out['levels'].append(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)
    p = os.path.join(RES, 'g8_concurrency.json')
    io.open(p, 'w', encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1))
    print(chr(10) + '[OK] %s' % p, flush=True)
    print(chr(10) + '汇总：', flush=True)
    print('%-6s %-12s %-14s %-12s %-10s' % ('并发', '吞吐 点/h', '单点墙钟 s', '内存峰值 GB', '失败'), flush=True)
    for r in out['levels']:
        print('%-6d %-12.2f %-14.1f %-12.2f %-10d' % (
            r['concurrency'], r['throughput_pts_per_hour'], r['per_point_wall_s_mean'],
            r['mem_peak_used_gb'], r['n_failed']), flush=True)


if __name__ == '__main__':
    main()