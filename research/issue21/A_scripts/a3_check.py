# -*- coding: utf-8 -*-
'''A3 逐算例物理验收：读 out/a3/*.json，不重跑。输出 out/a3_check.json + 打印摘要。'''
import os, sys, json, glob
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')
RES = os.path.join(OUT, 'a3')

TOL_DM = 0.05      # kg, m_start vs OEW+payload+fuel
TOL_FUEL = 1.0     # kg, fuel_total vs m_start-m_end
TOL_RANGE_FRAC = 0.005
TOL_SEAM_T = 1e-9
TOL_SEAM_M = 1e-6
TOL_SEAM_RNG = 1e-6
TOL_SEAM_H = 1e-6
TOL_SEAM_V = 1e-6


def trapz(y, x):
    return float(np.trapezoid(np.asarray(y, float), np.asarray(x, float)))


def nrev(v):
    dv = np.diff(np.asarray(v, float))
    sg = np.sign(dv); sg = sg[sg != 0]
    return int(np.sum(sg[1:] != sg[:-1])) if len(sg) > 1 else 0


def check_one(name, d):
    s = d['summary']; cfg = s['cfg']; segs = d['segments']
    c = []
    def add(k, ok, det): c.append({'name': k, 'ok': bool(ok), 'detail': det})
    m_exp = cfg['oew_kg'] + cfg['payload_kg'] + cfg['fuel_start_kg']
    m0 = segs[0]['mass'][0]
    add('mass_start_eq_spec', abs(m0 - m_exp) < TOL_DM, 'm0=%.3f spec=%.3f d=%.2e' % (m0, m_exp, m0 - m_exp))
    dm = m0 - segs[-1]['mass'][-1]
    add('fuel_eq_mass_drop', abs(dm - s['fuel_total_kg']) < TOL_FUEL, 'dm=%.4f fuel=%.4f d=%.2e' % (dm, s['fuel_total_kg'], dm - s['fuel_total_kg']))
    fr = segs[-1]['fuel_consumption_cum'][-1] - segs[0]['fuel_consumption_cum'][0]
    add('fuel_book', abs(fr - dm) / max(dm, 1e-9) < 1e-3, 'field=%.4f mass=%.4f rel=%.2e' % (fr, dm, abs(fr - dm) / max(dm, 1e-9)))
    worst = 0.0; wtag = None
    for r in segs:
        dd = (r['mass'][0] - r['mass'][-1]) - trapz(r['mass_rate'], r['t'])
        if abs(dd) > abs(worst): worst, wtag = dd, r['tag']
    add('mass_seg_closure', abs(worst) < 1.0, 'max|dm-int| = %.3e @ %s' % (worst, wtag))
    bad = []
    for a, b in zip(segs, segs[1:]):
        for key, tol, lbl in (('t', TOL_SEAM_T, 'dt'), ('mass', TOL_SEAM_M, 'dm'), ('range', TOL_SEAM_RNG, 'dR'), ('altitude', TOL_SEAM_H, 'dh'), ('true_airspeed', TOL_SEAM_V, 'dv')):
            dd = abs(a[key][-1] - b[key][0])
            if dd > tol: bad.append('%s %s=%.2e' % (a['tag'] + '->' + b['tag'], lbl, dd))
    add('seams', not bad, 'violations=%d %s' % (len(bad), bad[:3]))
    rng = s['range_km']
    add('range_match', abs(rng - cfg['range_km']) <= TOL_RANGE_FRAC * cfg['range_km'], 'rng=%.4f target=%.4f err=%.3f%%' % (rng, cfg['range_km'], 100.0 * (rng - cfg['range_km']) / cfg['range_km']))
    add('range_monotone', all(np.diff(np.array(r['range'], float)).min() > -1e-9 for r in segs), 'all non-decreasing')
    add('converged_all', bool(s['converged_all']), 'all %d segs converged' % len(segs))
    vbad = []
    for r in segs:
        for k, lbl, lo, hi in (('altitude', 'h', -1e-6, 12500.0), ('mach', 'M', 0.0, 0.85), ('true_airspeed', 'V', 90.0, 280.0)):
            arr = np.array(r[k], float)
            if not np.all(np.isfinite(arr)): vbad.append('%s %s NaN' % (r['tag'], lbl))
            elif arr.min() < lo - 1e-9 or arr.max() > hi + 1e-9: vbad.append('%s %s=%.2f..%.2f' % (r['tag'], lbl, arr.min(), arr.max()))
    add('physical_ranges', not vbad, 'violations=%d %s' % (len(vbad), vbad[:3]))
    tbad = [r['tag'] for r in segs if np.array(r['throttle'], float).min() < -1e-9 or np.array(r['throttle'], float).max() > 1.0 + 1e-9]
    add('throttle_in_range', not tbad, 'violations=%s' % tbad)
    thrbad = [r['tag'] for r in segs if np.array(r['thrust'], float).min() < -1.0]
    add('thrust_nonneg', not thrbad, 'violations=%s' % thrbad)
    mbad = [r['tag'] for r in segs if np.diff(np.array(r['mass'], float)).max() > 1e-6]
    add('mass_monotone', not mbad, 'violations=%s' % mbad)
    revs = [(r['tag'], nrev(r['true_airspeed'])) for r in segs]
    add('speed_no_thrashing', all(n <= 2 for _, n in revs), 'reversals=%s' % revs)
    add('initial_state', abs(segs[0]['altitude'][0] - cfg['h0']) < 1e-6 and abs(segs[0]['true_airspeed'][0] - cfg['v0']) < 1e-3, 'h0=%.3f v0=%.3f' % (segs[0]['altitude'][0], segs[0]['true_airspeed'][0]))
    add('final_state', abs(segs[-1]['altitude'][-1] - cfg['hf']) < 1e-2 and abs(segs[-1]['true_airspeed'][-1] - cfg['vf']) < 1e-2, 'hf=%.3f vf=%.3f' % (segs[-1]['altitude'][-1], segs[-1]['true_airspeed'][-1]))
    add('fuel_positive', s['fuel_total_kg'] > 0 and s['fuel_total_kg'] < cfg['fuel_start_kg'], 'fuel=%.2f of %.1f' % (s['fuel_total_kg'], cfg['fuel_start_kg']))
    fails = [x['name'] for x in c if not x['ok']]
    return {'case': name, 'cfg': cfg, 'verdict': 'OK' if not fails else 'FAIL', 'n_checks': len(c), 'failures': fails, 'checks': c,
            'fuel_total_kg': s['fuel_total_kg'], 'range_km': rng, 'time_total_s': s['time_total_s'], 'wall_s': s['wall_s']}


def main():
    D = {}
    for p in sorted(glob.glob(os.path.join(RES, '*.json'))):
        b = os.path.basename(p)[:-5]
        if b.startswith('_'): continue
        try: D[b] = json.load(open(p, encoding='utf-8'))
        except Exception as e: print('[warn]', b, e)
    out = [check_one(k, D[k]) for k in sorted(D)]
    nfail = [r for r in out if r['verdict'] != 'OK']
    summary = {'n_cases': len(out), 'n_ok': len(out) - len(nfail), 'n_fail': len(nfail),
               'fail_list': [(r['case'], r['failures']) for r in nfail], 'cases': out}
    json.dump(summary, open(os.path.join(OUT, 'a3_check.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[A3-CHECK] cases=%d ok=%d fail=%d' % (len(out), len(out) - len(nfail), len(nfail)))
    for r in out:
        print('  %-14s %-4s %2d checks fuel=%9.3f t=%8.1f %s' % (r['case'], r['verdict'], r['n_checks'], r['fuel_total_kg'], r['time_total_s'], ('FAIL:' + ','.join(r['failures'])) if r['failures'] else ''))
    return 0 if not nfail else 1


if __name__ == '__main__':
    sys.exit(main())