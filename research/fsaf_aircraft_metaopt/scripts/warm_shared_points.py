# -*- coding: utf-8 -*-
"""P1/P2 共享预热（并发版）。

六臂共享的 32 个初始化点 + 16 个支持点，先用并发算好写入缓存，
再并行启动六臂，避免 6 个进程重复计算同一批点。
"""
import os, io, sys, json, time, argparse, subprocess
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
sys.path.insert(0, HERE)
import g2_evaluator as G
from arms_core import N_INIT, N_SUPPORT

PY = sys.executable


def gen_init(seed, n):
    rng = np.random.default_rng(seed)
    pts = [dict(G.X0)]
    for _ in range(n - 1):
        v = {k: float(G.LO[k] + rng.random() * (G.HI[k] - G.LO[k])) for k in G.NAMES}
        pts.append({k: float(np.clip(v[k], G.LO[k], G.HI[k])) for k in G.NAMES})
    return pts


def gen_support(seed, n):
    rng = np.random.default_rng(seed + 991)
    out = []
    for _ in range(n):
        v = {k: float(G.LO[k] + rng.random() * (G.HI[k] - G.LO[k])) for k in G.NAMES}
        out.append({k: float(np.clip(v[k], G.LO[k], G.HI[k])) for k in G.NAMES})
    return out


def one_point(args):
    task_name, x, outp = args
    import g2_evaluator as GG
    r = GG.evaluate_aircraft(x, GG.TASK_MATRIX[task_name], use_cache=True, verbose=False)
    io.open(outp, 'w', encoding='utf-8').write(json.dumps({
        'feasible': r.get('feasible'), 'objective': r.get('objective_fuel_kg'),
        'codes': r.get('failure_codes'), 'cache_hit': r.get('cache_hit'),
        'wall_s': r.get('wall_s'), 'request_id': r.get('request_id'),
    }, ensure_ascii=False))
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--task', required=True)
    ap.add_argument('--seed', type=int, default=20261213)
    ap.add_argument('--workers', type=int, default=8)
    args = ap.parse_args()

    work = os.path.join(RES, 'tmp', 'warm_%s_s%d' % (args.task, args.seed))
    os.makedirs(work, exist_ok=True)
    print('=== 并发预热 %s seed=%d workers=%d ===' % (args.task, args.seed, args.workers), flush=True)

    pts = [('init', i, p) for i, p in enumerate(gen_init(args.seed, N_INIT))]
    pts += [('support', i, p) for i, p in enumerate(gen_support(args.seed, N_SUPPORT))]
    # 落盘点位清单（复算用）
    io.open(os.path.join(work, '_points.json'), 'w', encoding='utf-8').write(
        json.dumps([{'phase': ph, 'index': i, 'x': x} for ph, i, x in pts],
                   ensure_ascii=False, indent=1))
    print('共 %d 点（%d init + %d support）' % (len(pts), N_INIT, N_SUPPORT), flush=True)

    t0 = time.time()
    # 写一个 worker 脚本
    worker = os.path.join(work, '_worker.py')
    io.open(worker, 'w', encoding='utf-8').write(
        'import sys, os, json, io\n'
        'HERE = r"%s"\n'
        'sys.path.insert(0, HERE)\n'
        'import g2_evaluator as G\n'
        'task_name, xs, outp = sys.argv[1], sys.argv[2], sys.argv[3]\n'
        'x = json.loads(io.open(xs, encoding="utf-8").read())\n'
        'r = G.evaluate_aircraft(x, G.TASK_MATRIX[task_name], use_cache=True, verbose=False)\n'
        'io.open(outp, "w", encoding="utf-8").write(json.dumps({\n'
        '  "feasible": r.get("feasible"), "objective": r.get("objective_fuel_kg"),\n'
        '  "codes": r.get("failure_codes"), "cache_hit": r.get("cache_hit"),\n'
        '  "wall_s": r.get("wall_s"), "request_id": r.get("request_id")}, ensure_ascii=False))\n'
        % HERE)

    env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1',
               MKL_NUM_THREADS='1', PYTHONIOENCODING='utf-8')

    running = []
    pending = list(pts)
    done = 0
    results = []
    while pending or running:
        while pending and len(running) < args.workers:
            ph, i, x = pending.pop(0)
            tag = '%s_%02d' % (ph, i)
            xs = os.path.join(work, tag + '.x.json')
            outp = os.path.join(work, tag + '.json')
            io.open(xs, 'w', encoding='utf-8').write(json.dumps(x, ensure_ascii=False))
            if os.path.exists(outp):
                pass
            p = subprocess.Popen([PY, worker, args.task, xs, outp],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 cwd=ROOT, env=env)
            running.append({'tag': tag, 'p': p, 'out': outp})
        time.sleep(15)
        still = []
        for r in running:
            rc = r['p'].poll()
            if rc is None:
                still.append(r)
                continue
            done += 1
            try:
                d = json.load(io.open(r['out'], encoding='utf-8'))
                results.append(d)
            except Exception:
                d = {}
            print('[%3d/%3d] %-12s rc=%d feas=%-5s obj=%-12s cache=%-5s %.0fs' % (
                done, len(pts), r['tag'], rc, d.get('feasible'),
                ('%.3f' % d['objective']) if d.get('objective') else 'None',
                d.get('cache_hit'), time.time() - t0), flush=True)
        running = still

    n_feas = sum(1 for d in results if d.get('feasible'))
    n_cache = sum(1 for d in results if d.get('cache_hit'))
    objs = [d['objective'] for d in results if d.get('objective')]
    print('', flush=True)
    print('=== 预热完成：%d 点 可行=%d 缓存命中=%d 最佳=%.3f 用时 %.1f 分钟 ===' % (
        len(results), n_feas, n_cache,
        min(objs) if objs else -1, (time.time() - t0) / 60), flush=True)


if __name__ == '__main__':
    main()
