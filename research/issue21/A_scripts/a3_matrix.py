# -*- coding: utf-8 -*-
"""A3：737-800 空中多段任务评价器 —— 参数化可调用接口 + 扰动矩阵。

用法：
  python a3_matrix.py --case base            # 单算例
  python a3_matrix.py --matrix               # 全套扰动矩阵（并行）
"""
import os, sys, json, time, math, argparse, traceback
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import a2_mission as M

OUT = os.path.join(HERE, 'out')
RESULTS = os.path.join(OUT, 'a3')

BASE = dict(
    payload_kg=17000.0, fuel_start_kg=15000.0, range_km=926.0,
    cruise_alt_m=10668.0, cruise_mach=0.785, climb_factor=1.0,
    oew_kg=41413.0, max_fuel=20897.0, mtow=79016.0, mzfw=62731.0,
    h0=0.0, v0=125.0, hf=1500.0, vf=145.0,
)
CLIMB_RATES = [10.0, 7.0, 6.0]
DESCENT_RATES = [8.0, 8.0, 6.0]


def tas_at(h, mach):
    import RCAIDE
    ATM = RCAIDE.Framework.Analyses.Atmospheric.US_Standard_1976
    a = ATM()
    st = a.compute_values(np.array([[float(h)]]))
    sos = float(np.ravel(st.speed_of_sound)[0])
    return mach * sos


def fix_mass(an, cfg):
    m_start = cfg['oew_kg'] + cfg['payload_kg'] + cfg['fuel_start_kg']
    for tag, a in an.items():
        w = a.weights
        w.settings.overwrite_operating_empty_weight = False
        w.settings.run_weights_analysis = False
        w.settings.update_fuel_mass = False
        w.settings.update_max_fuel_mass = False
        w.print_weight_analysis_report = False
        try:
            a.geometry.settings.update_max_fuel = False
        except Exception:
            pass
        mp = a.vehicle.mass_properties
        mp.operating_empty = cfg['oew_kg']
        mp.payload = cfg['payload_kg']
        mp.max_payload = cfg['payload_kg']
        mp.fuel = cfg['fuel_start_kg']
        mp.max_fuel = cfg['max_fuel']
        mp.max_takeoff = cfg['mtow']
        mp.max_zero_fuel = cfg['mzfw']
        mp.takeoff = m_start
        M.set_tank_geometry(a, cfg['max_fuel'])
        net = a.vehicle.networks['fuel']
        for fl in net.fuel_lines.values():
            for tk in fl.fuel_tanks.values():
                tk.fuel.mass_properties.mass = cfg['fuel_start_kg']
    return m_start


def build_mission_par(Seg, analyses, cfg, cruise_km):
    import RCAIDE
    m = RCAIDE.Framework.Mission.Sequential_Segments()
    m.tag = 'a3_case'
    base = RCAIDE.Framework.Mission.Segments.Segment()
    base.state.numerics.solver.type = 'root_finder'
    m.base_segment = base
    hc = cfg['cruise_alt_m']
    mc = cfg['cruise_mach']
    TAS_C = tas_at(hc, mc)
    cf = cfg['climb_factor']
    cr = [r * cf for r in CLIMB_RATES]
    segs = []
    segs.append(M.mk_segment(Seg, 'climb_1', 'Climb.Constant_Speed_Constant_Rate',
                             altitude_start=cfg['h0'], altitude_end=3000.0,
                             air_speed=cfg['v0'], climb_rate=cr[0]))
    segs.append(M.mk_segment(Seg, 'climb_2', 'Climb.Linear_Speed_Constant_Rate',
                             altitude_start=3000.0, altitude_end=8000.0,
                             air_speed_start=cfg['v0'], air_speed_end=190.0, climb_rate=cr[1]))
    segs.append(M.mk_segment(Seg, 'climb_3', 'Climb.Linear_Speed_Constant_Rate',
                             altitude_start=8000.0, altitude_end=hc,
                             air_speed_start=None, air_speed_end=TAS_C, climb_rate=cr[2]))
    segs.append(M.mk_segment(Seg, 'cruise', 'Cruise.Constant_Mach_Constant_Altitude',
                             altitude=hc, mach_number=mc, distance=cruise_km * 1000.0))
    segs.append(M.mk_segment(Seg, 'descent_1', 'Descent.Linear_Speed_Constant_Rate',
                             altitude_start=hc, altitude_end=8000.0,
                             air_speed_start=None, air_speed_end=200.0, descent_rate=DESCENT_RATES[0]))
    segs.append(M.mk_segment(Seg, 'descent_2', 'Descent.Linear_Speed_Constant_Rate',
                             altitude_start=8000.0, altitude_end=4000.0,
                             air_speed_start=None, air_speed_end=170.0, descent_rate=DESCENT_RATES[1]))
    segs.append(M.mk_segment(Seg, 'descent_3', 'Descent.Linear_Speed_Constant_Rate',
                             altitude_start=4000.0, altitude_end=cfg['hf'],
                             air_speed_start=None, air_speed_end=cfg['vf'], descent_rate=DESCENT_RATES[2]))
    for s in segs:
        s.analyses.extend(analyses)
        m.append_segment(s)
    return m


def n_reversals(v):
    '速度单调变号次数（Ground 段病态特征检测）'
    dv = np.diff(np.asarray(v, float))
    sg = np.sign(dv)
    sg = sg[sg != 0]
    return int(np.sum(sg[1:] != sg[:-1])) if len(sg) > 1 else 0


def init_env():
    ns = M.build_vehicle()
    import RCAIDE
    veh = ns['vehicle_setup']()
    cfgs = ns['configs_setup'](veh)
    an = ns['analyses_setup'](cfgs)
    Seg = RCAIDE.Framework.Mission.Segments
    return ns, an, Seg


def run_case(cfg, ns, an, Seg, tag='case'):
    t0 = time.time()
    m_start = fix_mass(an, cfg)
    analyses = an['cruise']
    target_km = cfg['range_km']
    cruise_km = target_km
    recs = None
    n_iter = 0
    for it in range(4):
        n_iter = it + 1
        mission = build_mission_par(Seg, analyses, cfg, cruise_km)
        res = mission.evaluate()
        recs = M.extract(res)
        total_km = (recs[-1]['range'][-1] - recs[0]['range'][0]) / 1000.0
        if abs(total_km - target_km) <= M.TOL_RANGE_FRAC * target_km:
            break
        noncruise_km = sum((r['range'][-1] - r['range'][0]) for r in recs if r['tag'] != 'cruise') / 1000.0
        cruise_km = max(10.0, target_km - noncruise_km)
    summary = {
        'tag': tag,
        'cfg': cfg,
        'm_start': float(m_start),
        'm_end': float(recs[-1]['mass'][-1]),
        'fuel_total_kg': float(recs[0]['mass'][0] - recs[-1]['mass'][-1]),
        'range_km': float((recs[-1]['range'][-1] - recs[0]['range'][0]) / 1000.0),
        'time_total_s': float(recs[-1]['t'][-1] - recs[0]['t'][0]),
        'cruise_km_used': float(cruise_km),
        'n_range_iter': int(n_iter),
        'wall_s': round(time.time() - t0, 2),
        'converged_all': bool(all(r['converged'] for r in recs)),
        'segments': [{'tag': r['tag'], 'n': r['n_points'],
                      't0': r['t'][0], 't1': r['t'][-1],
                      'alt0': r['altitude'][0], 'alt1': r['altitude'][-1],
                      'v0': r['true_airspeed'][0], 'v1': r['true_airspeed'][-1],
                      'mach_max': float(np.max(r['mach'])),
                      'mass0': r['mass'][0], 'mass1': r['mass'][-1],
                      'range0': r['range'][0], 'range1': r['range'][-1],
                      'thrust_max': float(np.max(r['thrust'])),
                      'thrust_min': float(np.min(r['thrust'])),
                      'cl_max': float(np.max(r['cl'])),
                      'cl_min': float(np.min(r['cl'])),
                      'cd_max': float(np.max(r['cd'])),
                      'throttle_max': float(np.max(r['throttle'])),
                      'throttle_min': float(np.min(r['throttle'])),
                      'n_rev': n_reversals(r['true_airspeed']),
                      'conv': bool(r['converged'])} for r in recs],
    }
    return {'summary': summary, 'segments': recs}


def one_case(args):
    cfg, tag = args
    try:
        ns, an, Seg = init_env()
        r = run_case(cfg, ns, an, Seg, tag)
        os.makedirs(RESULTS, exist_ok=True)
        p = os.path.join(RESULTS, tag + '.json')
        json.dump(r, open(p, 'w', encoding='utf-8'), ensure_ascii=False)
        return (tag, True, r['summary']['fuel_total_kg'], r['summary']['wall_s'], '')
    except Exception as e:
        return (tag, False, None, None, traceback.format_exc()[-800:])


def matrix():
    cases = []
    cases.append(('base', dict(BASE)))
    for v in (10000.0, 13500.0, 20000.0):
        c = dict(BASE); c['payload_kg'] = v
        cases.append(('payload_%d' % int(v), c))
    for v in (8000.0, 11000.0, 19000.0):
        c = dict(BASE); c['fuel_start_kg'] = v
        cases.append(('fuel_%d' % int(v), c))
    for v in (500.0, 700.0, 1200.0, 1500.0):
        c = dict(BASE); c['range_km'] = v
        cases.append(('range_%d' % int(v), c))
    for v in (9144.0, 11887.0):
        c = dict(BASE); c['cruise_alt_m'] = v
        cases.append(('alt_%d' % int(v), c))
    for v in (0.74, 0.76, 0.80):
        c = dict(BASE); c['cruise_mach'] = v
        cases.append(('mach_%03d' % int(round(v * 1000)), c))
    for v in (0.75, 1.25):
        c = dict(BASE); c['climb_factor'] = v
        cases.append(('climbf_%03d' % int(round(v * 100)), c))
    return cases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--case', default=None)
    ap.add_argument('--matrix', action='store_true')
    ap.add_argument('--workers', type=int, default=3)
    ap.add_argument('--only', default=None)
    ap.add_argument('--cfg', default=None)
    a = ap.parse_args()
    os.makedirs(RESULTS, exist_ok=True)
    if a.case:
        cfg = dict(BASE)
        if a.cfg:
            cfg.update(json.loads(a.cfg))
        ns, an, Seg = init_env()
        r = run_case(cfg, ns, an, Seg, a.case)
        json.dump(r, open(os.path.join(RESULTS, a.case + '.json'), 'w', encoding='utf-8'), ensure_ascii=False)
        print('[A3] case %s fuel=%.3f kg wall=%.1fs' % (a.case, r['summary']['fuel_total_kg'], r['summary']['wall_s']), flush=True)
        return
    cases = matrix()
    if a.only:
        keep = set(a.only.split(','))
        cases = [c for c in cases if c[0] in keep]
    print('[A3] matrix cases = %d' % len(cases), flush=True)
    # 沙箱下 multiprocessing.Queue/Pool 被 WinError 5 拒绝 => 用 subprocess 并发
    import subprocess
    t0 = time.time()
    ok = fail = 0
    running = []
    queue = list(cases)
    py = sys.executable
    env = dict(os.environ)
    env['OMP_NUM_THREADS'] = '1'; env['OPENBLAS_NUM_THREADS'] = '1'; env['MKL_NUM_THREADS'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    while queue or running:
        while queue and len(running) < a.workers:
            tag, cfg0 = queue.pop(0)
            lg = open(os.path.join(RESULTS, '_log_%s.txt' % tag), 'w', encoding='utf-8')
            pr = subprocess.Popen([py, '-u', os.path.abspath(__file__), '--case', tag, '--cfg', json.dumps(cfg0)],
                                  stdout=lg, stderr=subprocess.STDOUT, cwd=HERE, env=env)
            running.append((pr, tag, lg, time.time()))
        time.sleep(1.0)
        still = []
        for pr, tag, lg, t1 in running:
            rc = pr.poll()
            if rc is None:
                still.append((pr, tag, lg, t1))
                continue
            lg.close()
            jp = os.path.join(RESULTS, tag + '.json')
            if rc == 0 and os.path.exists(jp):
                ok += 1
                s = json.load(open(jp, encoding='utf-8'))['summary']
                print('[ok  ] %-16s fuel=%10.3f kg wall=%7.1fs' % (tag, s['fuel_total_kg'], s['wall_s']), flush=True)
            else:
                fail += 1
                print('[FAIL] %-16s rc=%s' % (tag, rc), flush=True)
        running = still
    print('[A3] matrix done ok=%d fail=%d elapsed=%.1fs' % (ok, fail, time.time() - t0), flush=True)


if __name__ == '__main__':
    main()