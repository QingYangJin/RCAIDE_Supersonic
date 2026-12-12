# -*- coding: utf-8 -*-
"""C0 并发基准：实测本机在 N 并发下的真实吞吐、内存峰值与失败率。

用途：为 Issue #22 C2「分阶段预算矩阵」提供本机实测依据，而非按旧 400.7 s 外推。
"""
import os, sys, io, json, time, subprocess, tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
PY   = sys.executable
EVAL = os.path.join(HERE, 'g1_evaluator.py')
RES  = os.path.join(ROOT, 'results')

def make_points(n):
    """构造 n 个互不相同但都在可行域内的点（微扰 x1/x2/x5）。"""
    import random
    rnd = random.Random(20261213)
    pts = []
    for i in range(n):
        pts.append({'x1': 7.760 * (1 + rnd.uniform(-0.02, 0.02)),
                    'x2': 3.880 * (1 + rnd.uniform(-0.02, 0.02)),
                    'x5': 34.32 * (1 + rnd.uniform(-0.01, 0.01))})
    return pts

def run_one(idx, x, task='926,0.785'):
    out = os.path.join(RES, 'tmp', 'conc_%d.out' % idx)
    err = os.path.join(RES, 'tmp', 'conc_%d.err' % idx)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    env = dict(os.environ)
    env.update({'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1','PYTHONIOENCODING':'utf-8'})
    cmd = [PY, '-u', EVAL, '--task', task, '--x', json.dumps(x)]
    t0 = time.time()
    with open(out,'wb') as fo, open(err,'wb') as fe:
        p = subprocess.run(cmd, stdout=fo, stderr=fe, env=env, cwd=os.path.join(os.path.dirname(EVAL)))
    dt = time.time() - t0
    ok = False; fuel = None; codes = None
    try:
        txt = io.open(out, encoding='utf-8', errors='replace').read()
        j = json.loads(txt[txt.index('{'):])
        ok = True; fuel = j.get('objective_fuel_kg'); codes = j.get('failure_codes')
    except Exception:
        pass
    return {'idx': idx, 'wall_s': round(dt,1), 'parsed': ok, 'fuel': fuel, 'codes': codes}

def mem_probe():
    try:
        import ctypes
        class M(ctypes.Structure):
            _fields_=[('dwLength',ctypes.c_ulong),('dwMemoryLoad',ctypes.c_ulong),
                      ('ullTotalPhys',ctypes.c_ulonglong),('ullAvailPhys',ctypes.c_ulonglong),
                      ('ullTotalPageFile',ctypes.c_ulonglong),('ullAvailPageFile',ctypes.c_ulonglong),
                      ('ullTotalVirtual',ctypes.c_ulonglong),('ullAvailVirtual',ctypes.c_ulonglong),
                      ('ullAvailExtendedVirtual',ctypes.c_ulonglong)]
        m=M(); m.dwLength=ctypes.sizeof(M)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullAvailPhys/2**30, m.dwMemoryLoad
    except Exception:
        return -1, -1

def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--n', type=int, default=8)
    ap.add_argument('--out', default=os.path.join(RES, 'c0_concurrency.json'))
    a = ap.parse_args()
    pts = make_points(a.n)
    av0, load0 = mem_probe()
    print('=== C0 并发基准 N=%d ===' % a.n, flush=True)
    print('起始可用内存 %.2f GB, 负载 %d%%' % (av0, load0), flush=True)
    t0 = time.time()
    res = []
    peak_probe = {'min_avail_gb': av0}
    import threading
    stop = {'v': False}
    def sampler():
        while not stop['v']:
            av, ld = mem_probe()
            if av > 0 and av < peak_probe['min_avail_gb']:
                peak_probe['min_avail_gb'] = av
            time.sleep(2.0)
    th = threading.Thread(target=sampler, daemon=True); th.start()
    with ThreadPoolExecutor(max_workers=a.n) as ex:
        futs = [ex.submit(run_one, i, p) for i, p in enumerate(pts)]
        for f in futs:
            res.append(f.result())
    stop['v'] = True
    total = time.time() - t0
    ok = [r for r in res if r['parsed']]
    feas = [r for r in ok if r['codes'] == []]
    walls = [r['wall_s'] for r in res]
    out = {
        'n_concurrency': a.n,
        'n_points': a.n,
        'total_wall_s': round(total,1),
        'per_point_wall_s_mean': round(sum(walls)/len(walls),1),
        'per_point_wall_s_min': min(walls), 'per_point_wall_s_max': max(walls),
        'throughput_pts_per_hour': round(3600.0*a.n/total, 2),
        'n_parsed': len(ok), 'n_feasible': len(feas),
        'n_failed': a.n - len(ok),
        'mem_avail_start_gb': round(av0,2),
        'mem_avail_floor_gb': round(peak_probe['min_avail_gb'],2),
        'mem_peak_used_gb': round(av0 - peak_probe['min_avail_gb'],2),
        'results': sorted(res, key=lambda r: r['idx']),
    }
    os.makedirs(RES, exist_ok=True)
    io.open(a.out,'w',encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps({k:v for k,v in out.items() if k!='results'}, ensure_ascii=False, indent=1), flush=True)
    print('[OK]', a.out, flush=True)

if __name__ == '__main__':
    main()
