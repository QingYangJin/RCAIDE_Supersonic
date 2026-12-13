# -*- coding: utf-8 -*-
"""A2/G7 批次（Issue #23 §8）：修复后评价器的正式诊断验证。

内容：
  B0-a  x0 @ D01 / D02 / F01 基准回归（cruise_range_km 语义）
  B0-b  G14 全变量 ± 扰动 @ D01（28 点）
  B0-c  G14 强敏感变量 @ D02 复核（x5/x9/x10/x13，8 点）
  B0-d  边界角点（下降段稳健性压力测试，6 点）

并发 8（实测内存 ~7 GB < 17 GB 可用）。
"""
import os, sys, io, json, time, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
PY   = sys.executable
EVAL = os.path.join(HERE, 'g2_evaluator.py')
RES  = os.path.join(ROOT, 'results')
TMP  = os.path.join(RES, 'tmp', 'a2v2')
sys.path.insert(0, HERE)
from g2_evaluator import VARS, X0, LO, HI, NAMES, TASK_MATRIX


def build_jobs():
    jobs = []
    D01, D02, F01 = TASK_MATRIX['D01'], TASK_MATRIX['D02'], TASK_MATRIX['F01']
    for nm, tk in (('D01', D01), ('D02', D02), ('F01', F01)):
        jobs.append(('x0_%s' % nm, dict(X0), nm))
    for name, unit, base, lo, hi in VARS:
        d = (hi - lo) * 0.10
        for sgn, v in (('p', base + d), ('m', base - d)):
            xx = dict(X0); xx[name] = v
            jobs.append(('%s_%s_D01' % (name, sgn), xx, 'D01'))
    for nm in ('x5', 'x9', 'x10', 'x13'):
        base = X0[nm]; d = (HI[nm] - LO[nm]) * 0.10
        for sgn, v in (('p', base + d), ('m', base - d)):
            xx = dict(X0); xx[nm] = v
            jobs.append(('%s_%s_D02' % (nm, sgn), xx, 'D02'))
    # 边界角点：下降段稳健性
    corners = [
        ('corner_span_hi', dict(X0, x5=HI['x5'])),
        ('corner_span_lo', dict(X0, x5=LO['x5'])),
        ('corner_twist_hi', dict(X0, x9=HI['x9'], x10=HI['x10'])),
        ('corner_twist_lo', dict(X0, x9=LO['x9'], x10=LO['x10'])),
        ('corner_thin', dict(X0, x13=LO['x13'], x14=LO['x14'])),
        ('corner_thick', dict(X0, x13=HI['x13'], x14=HI['x14'])),
    ]
    for nm, xx in corners:
        jobs.append((nm + '_D01', xx, 'D01'))
    return jobs


def main():
    jobs = build_jobs()
    os.makedirs(TMP, exist_ok=True)
    n = len(jobs)
    MAXP = 8
    print('=== A2/G7 批次：%d 点，并发 %d ===' % (n, MAXP), flush=True)
    env = dict(os.environ)
    env.update({'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1',
                'MKL_NUM_THREADS': '1', 'PYTHONIOENCODING': 'utf-8'})
    running, queue, res = [], list(jobs), []
    t0 = time.time()
    while queue or running:
        while queue and len(running) < MAXP:
            tag, x, tname = queue.pop(0)
            outp = os.path.join(TMP, tag + '.json')
            logp = os.path.join(TMP, tag + '.log')
            fo = open(logp, 'wb'); fe = open(errp if False else os.path.join(TMP, tag + '.err'), 'wb')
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
                            'cache_hit': j.get('cache_hit'),
                            'valid': j.get('valid'),
                            'codes': j.get('failure_codes'),
                            'margins': j.get('constraint_margins'),
                            'summary': j.get('summary'), 'key': j.get('key')})
            except Exception as e:
                rec['parse_error'] = str(e)[:200]
            res.append(rec)
            print('[%2d/%2d] %-22s obj=%-11s feasible=%-5s cache=%-5s wall=%5.0fs %s' % (
                len(res), n, tag,
                ('%.3f' % rec['objective']) if rec.get('objective') else 'None',
                rec.get('feasible'), rec.get('cache_hit'), dt,
                ','.join(rec.get('codes') or [])[:70] or 'OK'), flush=True)
        running = still
    total = time.time() - t0
    out = {'n_points': n, 'concurrency': MAXP, 'total_wall_s': round(total, 1),
           'throughput_pts_per_hour': round(3600.0 * n / total, 2),
           'results': sorted(res, key=lambda r: r['tag'])}
    p2 = os.path.join(RES, 'a2v2_perturbation.json')
    io.open(p2, 'w', encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    print(chr(10) + '[OK] %s  总墙钟 %.1f s  吞吐 %.2f 点/h' % (p2, total, out['throughput_pts_per_hour']), flush=True)

    print(chr(10) + '=== 基准回归 ===', flush=True)
    for nm in ('D01', 'D02', 'F01'):
        r = next((z for z in res if z['tag'] == 'x0_' + nm), None)
        if r and r.get('summary'):
            s = r['summary']
            print('  %-4s obj=%s cruise=%.4f km total=%.4f km OEW=%.1f maxfuel=%.1f feasible=%s' % (
                nm, r.get('objective'), s['cruise_range_km'], s['total_air_range_km'],
                s['structural']['OEW'], s['tank']['max_fuel_kg'], r.get('feasible')), flush=True)

    print(chr(10) + '=== D01 敏感性（基准 x0_D01）===', flush=True)
    base = next((z for z in res if z['tag'] == 'x0_D01'), None)
    if base and base.get('objective'):
        print('%-5s %-26s %12s %12s %12s %9s %8s' % (
            'var', 'unit', 'obj_m', 'obj_p', 'd_kg', 'd_%', 'feas'), flush=True)
        for name, unit, b, lo, hi in VARS:
            rp = next((z for z in res if z['tag'] == '%s_p_D01' % name), None)
            rm = next((z for z in res if z['tag'] == '%s_m_D01' % name), None)
            if rp and rm and rp.get('diagnostic') and rm.get('diagnostic'):
                d = rp['diagnostic'] - rm['diagnostic']
                feas = '%s/%s' % ('Y' if rp.get('feasible') else 'N', 'Y' if rm.get('feasible') else 'N')
                print('%-5s %-26s %12.3f %12.3f %+12.3f %+9.4f %8s' % (
                    name, unit, rm['diagnostic'], rp['diagnostic'], d,
                    100 * d / base['objective'], feas), flush=True)


if __name__ == '__main__':
    main()