# -*- coding: utf-8 -*-
'''A2 验收检查：闭合 / 物理 / 连续性 / 确定性 / 失败码。读 out/a2_results.json，不重跑求解。'''
import os, sys, json, math
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'out')

OEW, PAYLOAD, FUEL = 41413.0, 17000.0, 15000.0
MTOW, MZFW, MAX_FUEL = 79016.0, 62731.0, 20897.0
RANGE_KM = 926.0
H0, V0, HF, VF = 0.0, 125.0, 1500.0, 145.0
CRUISE_ALT, CRUISE_MACH = 10668.0, 0.785

TOL_MASS_KG = 0.01
TOL_FUEL_REL = 1e-3
TOL_RANGE_FRAC = 0.005
TOL_SEAM_T = 1e-9
TOL_SEAM_M = 1e-6
TOL_SEAM_RNG = 1e-6
TOL_SEAM_H = 1e-6
TOL_SEAM_V = 1e-6


def trapz(y, x):
    return float(np.trapezoid(np.asarray(y, float), np.asarray(x, float)))


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(OUT, 'a2_results.json')
    d = json.load(open(path, encoding='utf-8'))
    segs = d['segments']
    checks = []
    def add(name, ok, detail):
        checks.append({'name': name, 'ok': bool(ok), 'detail': detail})

    # ---- 1. 质量闭合 ----
    m0 = segs[0]['mass'][0]
    m_end = segs[-1]['mass'][-1]
    m_expect = OEW + PAYLOAD + FUEL
    add('mass_start_eq_spec', abs(m0 - m_expect) < TOL_MASS_KG,
        'm0=%.6f spec=%.6f diff=%.2e kg' % (m0, m_expect, m0 - m_expect))
    # 逐段质量守恒：段末 = 段初 - 段油耗（段内 mass_rate 积分）
    worst_abs, worst_tag = 0.0, None
    for r in segs:
        dm_field = r['mass'][0] - r['mass'][-1]
        # mass_rate 是正的耗油率 kg/s（conditions.weights.vehicle.mass_rate），积分即本段耗油
        dm_int = trapz(r['mass_rate'], r['t'])
        dd = dm_field - dm_int
        if abs(dd) > abs(worst_abs):
            worst_abs, worst_tag = dd, r['tag']
    # 端点瞬时速率与段平均的离散差在 0.5 kg 量级，容差取 1.0 kg
    add('mass_seg_closure', abs(worst_abs) < 1.0,
        'max |Δm_field-∫mdot| = %.3e kg @ %s' % (worst_abs, worst_tag))
    # 段间缝合
    bad = []
    for a, b in zip(segs, segs[1:]):
        for key, tol, lbl in (('t', TOL_SEAM_T, 'dt'), ('mass', TOL_SEAM_M, 'dm'),
                              ('range', TOL_SEAM_RNG, 'dR'), ('altitude', TOL_SEAM_H, 'dh')):
            dd = abs(a[key][-1] - b[key][0])
            if dd > tol:
                bad.append('%s %s=%.3e' % (a['tag'] + '->' + b['tag'], lbl, dd))
        dd = abs(a['true_airspeed'][-1] - b['true_airspeed'][0])
        if dd > TOL_SEAM_V:
            bad.append('%s dv=%.3e' % (a['tag'] + '->' + b['tag'], dd))
    add('segment_seams', not bad, 'violations=%d %s' % (len(bad), bad[:4]))

    # ---- 2. 燃油账 ----
    fuel_from_mass = m0 - m_end
    fuel_from_field = segs[-1]['fuel_consumption_cum'][-1] - segs[0]['fuel_consumption_cum'][0]
    rel = abs(fuel_from_mass - fuel_from_field) / max(fuel_from_mass, 1e-9)
    add('fuel_book_consistency', rel < TOL_FUEL_REL,
        'ammount=%.6f field=%.6f rel=%.3e' % (fuel_from_mass, fuel_from_field, rel))
    add('fuel_nonneg', fuel_from_mass > 0 and fuel_from_mass <= FUEL,
        'burn=%.3f kg of %.1f kg' % (fuel_from_mass, FUEL))

    # ---- 3. 航程 ----
    rng = (segs[-1]['range'][-1] - segs[0]['range'][0]) / 1000.0
    add('range_matches_target', abs(rng - RANGE_KM) <= TOL_RANGE_FRAC * RANGE_KM,
        'range=%.4f km target=%.4f err=%.4f%%' % (rng, RANGE_KM, 100.0 * (rng - RANGE_KM) / RANGE_KM))
    add('range_monotone', all(np.diff(np.array(r['range'], float)).min() > -1e-9 for r in segs),
        'all segments non-decreasing range')

    # ---- 4. 初末状态 ----
    add('initial_state', abs(segs[0]['altitude'][0] - H0) < 1e-6 and abs(segs[0]['true_airspeed'][0] - V0) < 1e-3,
        'h0=%.4f v0=%.4f' % (segs[0]['altitude'][0], segs[0]['true_airspeed'][0]))
    add('final_state', abs(segs[-1]['altitude'][-1] - HF) < 1e-2 and abs(segs[-1]['true_airspeed'][-1] - VF) < 1e-2,
        'hf=%.4f vf=%.4f' % (segs[-1]['altitude'][-1], segs[-1]['true_airspeed'][-1]))
    add('cruise_alt_mach', abs(segs[3]['altitude'][0] - CRUISE_ALT) < 1e-2 and abs(segs[3]['mach'][0] - CRUISE_MACH) < 1e-4,
        'h=%.2f M=%.5f' % (segs[3]['altitude'][0], segs[3]['mach'][0]))

    # ---- 5. 物理 ----
    valid = []
    for r in segs:
        for k, lbl, lo, hi in (('altitude', 'h', -1e-6, 12000.0), ('mach', 'M', 0.0, 0.82),
                               ('true_airspeed', 'V', 100.0, 260.0)):
            arr = np.array(r[k], float)
            if np.any(~np.isfinite(arr)):
                valid.append('%s %s NaN/Inf' % (r['tag'], lbl))
            if arr.min() < lo - 1e-9 or arr.max() > hi + 1e-9:
                valid.append('%s %s=%.3f..%.3f out of [%.1f,%.1f]' % (r['tag'], lbl, arr.min(), arr.max(), lo, hi))
    add('physical_ranges', not valid, 'violations=%d %s' % (len(valid), valid[:5]))
    # A0 §4.4 第 7 条：油门指令必须在 [0,1]（原版漏检，2026-12-07 补）
    tbad2 = []
    for r in segs:
        tl = np.array(r['throttle'], float)
        if tl.min() < -1e-9 or tl.max() > 1.0 + 1e-9:
            tbad2.append('%s throttle=%.4f..%.4f' % (r['tag'], tl.min(), tl.max()))
    add('throttle_in_range', not tbad2, 'violations=%d %s' % (len(tbad2), tbad2[:4]))
    # 推力非负 + 燃油单调
    tbad = []
    for r in segs:
        thr = np.array(r['thrust'], float)
        if thr.min() < -1.0:
            tbad.append('%s thrust_min=%.2f' % (r['tag'], thr.min()))
    add('thrust_nonneg', not tbad, 'violations=%d %s' % (len(tbad), tbad[:4]))
    fbad = []
    for r in segs:
        f = np.array(r['fuel_consumption_cum'], float)
        if np.diff(f).min() < -1e-9:
            fbad.append(r['tag'])
    add('fuel_monotone', not fbad, 'violations=%s' % fbad)
    # 速度非单调变号（关键：Ground 段那个病态特征）
    rev = []
    for r in segs:
        v = np.array(r['true_airspeed'], float)
        dv = np.diff(v)
        sgn = np.sign(dv)
        sgn = sgn[sgn != 0]
        nrev = int(np.sum(sgn[1:] != sgn[:-1])) if len(sgn) > 1 else 0
        rev.append((r['tag'], nrev))
    add('speed_no_thrashing', all(n <= 2 for _, n in rev), 'reversals=%s' % rev)
    # 质量单调
    mbad = [r['tag'] for r in segs if np.diff(np.array(r['mass'], float)).max() > 1e-6]
    add('mass_monotone_dec', not mbad, 'violations=%s' % mbad)

    # ---- 6. 时间合理性（对比公开量级：爬升 20 min 级，全程 500nmi ~1.2-1.5 h）----
    t_climb = segs[2]['t'][-1] - segs[0]['t'][0]
    t_total = segs[-1]['t'][-1] - segs[0]['t'][0]
    add('time_plausible', 600.0 <= t_climb <= 1800.0 and 3000.0 <= t_total <= 7000.0,
        't_climb=%.1f s (%.1f min) t_total=%.1f s (%.2f h)' % (t_climb, t_climb / 60.0, t_total, t_total / 3600.0))

    # ---- 7. 裁决 ----
    fails = [c['name'] for c in checks if not c['ok']]
    verdict = 'OK' if not fails else 'FAIL_PHYSICAL'
    d['checks'] = checks
    d['verdict'] = verdict
    d['failures'] = fails
    json.dump(d, open(path, 'w', encoding='utf-8'), ensure_ascii=False)
    print('[A2-CHECK] verdict =', verdict, ' failures =', fails)
    for c in checks:
        print(('  %-24s %s  %s' % (c['name'], 'PASS' if c['ok'] else 'FAIL', c['detail'])))
    return 0 if verdict == 'OK' else 1


if __name__ == '__main__':
    sys.exit(main())