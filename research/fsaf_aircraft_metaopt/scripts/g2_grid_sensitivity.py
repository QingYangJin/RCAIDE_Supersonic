# -*- coding: utf-8 -*-
"""G2 网格/控制点敏感性验证（Issue #23 §3 最后一条）。

两个维度独立扫描，均在 x0 @ D01：
  1. VLM 涡格密度（spanwise x chordwise）：验证 M 0.74-0.80 插值区间内升阻力是否稳定
  2. 每段控制点数：验证目标油耗数值不确定性是否低于局部敏感性信号
"""
import os, sys, io, json, time, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES  = os.path.join(ROOT, 'results')
TMP  = os.path.join(RES, 'tmp', 'grid')
PROBE = os.path.join(HERE, '_grid_probe.py')
PY = sys.executable

VLM_CASES = [
    ('vlm_20x10', 20, 10, 0),
    ('vlm_30x15', 30, 15, 0),
    ('vlm_40x20', 40, 20, 0),
    ('vlm_50x25', 50, 25, 0),
]
NPT_CASES = [
    ('npt_16', 30, 15, 16),
    ('npt_24', 30, 15, 24),
    ('npt_32', 30, 15, 32),
]


def main():
    os.makedirs(TMP, exist_ok=True)
    env = dict(os.environ)
    env.update({'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1',
                'MKL_NUM_THREADS': '1', 'PYTHONIOENCODING': 'utf-8'})
    jobs = VLM_CASES + NPT_CASES
    n = len(jobs)
    MAXP = 4
    print('=== G2 网格敏感性：%d 算例，并发 %d ===' % (n, MAXP), flush=True)
    running, queue, res = [], list(jobs), []
    t0 = time.time()
    while queue or running:
        while queue and len(running) < MAXP:
            tag, ns_, nc_, npt_ = queue.pop(0)
            outp = os.path.join(TMP, tag + '.json')
            fo = open(os.path.join(TMP, tag + '.log'), 'wb')
            fe = open(os.path.join(TMP, tag + '.err'), 'wb')
            cmd = [PY, '-u', PROBE, '--nspan', str(ns_), '--nchord', str(nc_),
                   '--npoints', str(npt_), '--task', 'D01', '--out', outp]
            p = subprocess.Popen(cmd, stdout=fo, stderr=fe, env=env, cwd=HERE)
            running.append((p, tag, ns_, nc_, npt_, time.time(), outp, fo, fe))
        time.sleep(2.0)
        still = []
        for (p, tag, ns_, nc_, npt_, t1, outp, fo, fe) in running:
            rc = p.poll()
            if rc is None:
                still.append((p, tag, ns_, nc_, npt_, t1, outp, fo, fe)); continue
            fo.close(); fe.close()
            dt = time.time() - t1
            rec = {'tag': tag, 'nspan': ns_, 'nchord': nc_, 'npoints': npt_,
                   'wall_s': round(dt, 1), 'rc': rc}
            try:
                j = json.loads(io.open(outp, encoding='utf-8').read())
                s = j.get('summary') or {}
                rec.update({'feasible': j.get('feasible'),
                            'objective': j.get('objective_fuel_kg'),
                            'diagnostic': j.get('diagnostic_fuel_kg'),
                            'codes': j.get('failure_codes'),
                            'cruise_km': s.get('cruise_range_km'),
                            'total_km': s.get('total_air_range_km'),
                            'fuel_integral_delta': (s.get('fuel_integral_kg', 0) - s.get('fuel_total_kg', 0)) if s else None,
                            'segments': [{'tag': z['tag'], 'n': z['n'],
                                          'cl_max': z['cl_max'], 'cd_max': z['cd_max'],
                                          'thrust_max': z['thrust_max']} for z in s.get('segments', [])]})
            except Exception as e:
                rec['parse_error'] = str(e)[:200]
            res.append(rec)
            print('[%d/%d] %-14s obj=%-11s feasible=%-5s wall=%4.0fs %s' % (
                len(res), n, tag,
                ('%.3f' % rec['objective']) if rec.get('objective') else 'None',
                rec.get('feasible'), dt,
                ','.join(rec.get('codes') or [])[:50] or 'OK'), flush=True)
        running = still
    total = time.time() - t0
    base = next((z for z in res if z['tag'] == 'vlm_30x15'), None)
    out = {'n_cases': n, 'total_wall_s': round(total, 1), 'base_case': 'vlm_30x15',
           'results': sorted(res, key=lambda z: z['tag'])}
    if base and base.get('diagnostic'):
        for z in out['results']:
            if z.get('diagnostic'):
                z['delta_vs_base_kg'] = round(z['diagnostic'] - base['diagnostic'], 3)
                z['delta_vs_base_pct'] = round(100.0 * (z['diagnostic'] - base['diagnostic']) / base['diagnostic'], 4)
    p2 = os.path.join(RES, 'g2_grid_sensitivity.json')
    io.open(p2, 'w', encoding='utf-8').write(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    print(chr(10) + '[OK] %s' % p2, flush=True)
    print(chr(10) + '=== 汇总（基准 vlm_30x15）===', flush=True)
    print('%-14s %-12s %-12s %-12s %-10s' % ('case', 'objective', 'd_kg', 'd_%', 'feasible'), flush=True)
    for z in out['results']:
        print('%-14s %-12s %-12s %-12s %-10s' % (
            z['tag'],
            ('%.3f' % z['objective']) if z.get('objective') else 'None',
            ('%+.3f' % z['delta_vs_base_kg']) if z.get('delta_vs_base_kg') is not None else '-',
            ('%+.4f' % z['delta_vs_base_pct']) if z.get('delta_vs_base_pct') is not None else '-',
            z.get('feasible')), flush=True)


if __name__ == '__main__':
    main()