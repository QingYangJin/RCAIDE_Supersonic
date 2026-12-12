# -*- coding: utf-8 -*-
"""B0 批次：A2 门禁 ± 扰动矩阵（G14 每变量 ±Δ）+ x0 回归 + 确定性核验。

沙箱下 multiprocessing.Pipe 被 WinError 5 拒绝（#21 已记录同一问题），
因此用 subprocess.Popen 做并发调度。

按本机实测：单点 289 s / 274 MB，8 并发吞吐 32.33 点/小时。
33 点预计 ~62 min。
"""
import os, sys, io, json, time, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
PY   = sys.executable
EVAL = os.path.join(HERE, 'g1_evaluator.py')
RES  = os.path.join(ROOT, 'results')
TMP  = os.path.join(RES, 'tmp', 'b0')
sys.path.insert(0, HERE)
from g1_evaluator import VARS, X0, LO, HI, NAMES

D01 = {'range_km': 500.0, 'mach': 0.765}
F01 = {'range_km': 700.0, 'mach': 0.785}


def build_jobs():
    jobs = []
    jobs.append(('x0_D01', dict(X0), D01))
    jobs.append(('x0_F01', dict(X0), F01))
    a = dict(X0); a['x1'] = X0['x1'] * (1 + 1e-9)
    jobs.append(('det_check_D01', a, D01))
    for name, unit, base, lo, hi in VARS:
        d = (hi - lo) * 0.10
        for sgn, v in (('p', base + d), ('m', base - d)):
            xx = dict(X0); xx[name] = v
            jobs.append(('%s_%s_D01' % (name, sgn), xx, D01))
    return jobs


def main():
    jobs = build_jobs()
    os.makedirs(TMP, exist_ok=True)
    n = len(jobs)
    print('=== B0 批次：%d 点，并发 8 ===' % n, flush=True)
    env = dict(os.environ)
    env.update({'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1','PYTHONIOENCODING':'utf-8'})
    MAXP = 8
    running = []   # (proc, tag, task, logfile, t0, out_path)
    queue = list(jobs)
    res = []
    t0 = time.time()
    while queue or running:
        while queue and len(running) < MAXP:
            tag, x, task = queue.pop(0)
            outp = os.path.join(TMP, tag + '.out')
            errp = os.path.join(TMP, tag + '.err')
            fo = open(outp, 'wb'); fe = open(errp, 'wb')
            cmd = [PY, '-u', EVAL, '--task', '%g,%g' % (task['range_km'], task['mach']),
                   '--x', json.dumps(x)]
            p = subprocess.Popen(cmd, stdout=fo, stderr=fe, env=env, cwd=HERE)
            running.append((p, tag, task, x, time.time(), outp, fo, fe))
        time.sleep(2.0)
        still = []
        for (p, tag, task, x, t1, outp, fo, fe) in running:
            rc = p.poll()
            if rc is None:
                still.append((p, tag, task, x, t1, outp, fo, fe)); continue
            fo.close(); fe.close()
            dt = time.time() - t1
            rec = {'tag': tag, 'task': task, 'x': x, 'wall_s': round(dt,1), 'rc': rc}
            try:
                txt = io.open(outp, encoding='utf-8', errors='replace').read()
                j = json.loads(txt[txt.index('{'):])
                rec.update({'feasible': j.get('feasible'), 'fuel': j.get('objective_fuel_kg'),
                            'codes': j.get('failure_codes'), 'margins': j.get('constraint_margins'),
                            'geom': (j.get('summary') or {}).get('geom'),
                            'n_iter': (j.get('summary') or {}).get('n_range_iter'),
                            'key': j.get('key')})
            except Exception as e:
                rec['parse_error'] = str(e)[:200]
            res.append(rec)
            print('[%2d/%2d] %-16s fuel=%-10s feasible=%-5s wall=%6.0fs %s' % (
                len(res), n, tag,
                ('%.3f' % rec['fuel']) if rec.get('fuel') else 'None',
                rec.get('feasible'), dt,
                ','.join(rec.get('codes') or [])[:70] or 'OK'), flush=True)
        running = still
    total = time.time() - t0
    out = {'n_points': n, 'total_wall_s': round(total,1),
           'throughput_pts_per_hour': round(3600.0*n/total, 2),
           'concurrency': MAXP,
           'results': sorted(res, key=lambda r: r['tag'])}
    p2 = os.path.join(RES, 'b0_perturbation.json')
    io.open(p2,'w',encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1))
    print(chr(10) + '[OK] %s  总墙钟 %.1f s  吞吐 %.2f 点/h' % (p2, total, out['throughput_pts_per_hour']), flush=True)

    print(chr(10) + '=== 敏感性汇总（D01，基准 x0_D01）===', flush=True)
    base = next((r for r in res if r['tag']=='x0_D01'), None)
    if base and base.get('fuel'):
        print('%-5s %-26s %12s %12s %12s %9s' % ('var','unit','fuel_m','fuel_p','d_kg','d_%'), flush=True)
        for name, unit, b, lo, hi in VARS:
            rp = next((r for r in res if r['tag']=='%s_p_D01'%name), None)
            rm = next((r for r in res if r['tag']=='%s_m_D01'%name), None)
            if rp and rm and rp.get('fuel') and rm.get('fuel'):
                d = rp['fuel'] - rm['fuel']
                print('%-5s %-26s %12.3f %12.3f %+12.3f %+9.4f' % (
                    name, unit, rm['fuel'], rp['fuel'], d, 100*d/base['fuel']), flush=True)


if __name__ == '__main__':
    main()
