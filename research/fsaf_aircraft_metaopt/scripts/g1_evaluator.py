# -*- coding: utf-8 -*-
"""G1 任务级评价器：真实 7 段 RCAIDE 空中任务，参数化 (R_c, M_c) + 几何 x。

A 门禁（Issue #22 A1/A2）核心组件：evaluate_aircraft(x, task) -> 目标油耗 kg + 约束裕度 + failure_codes

关键设计（相对 #21 a_eval.py 的强化）：
  1. 几何真实生效：x1..x14 写入主翼后再跑 geometry_preprocess_routine；厚度通过缩放翼型文件实现
  2. 参考面积由 wing_planform 重算（不盲抄声明值 124.862）
  3. 质量链固定（指定重量路径），不做 FLOPS 反推
  4. 判据：质量闭合 / 燃油积分 / reserve=1500kg / 包线 / 油门 / 推力 / 收敛 / 航程闭合
  5. 缓存键含完整几何 + 任务 + 燃油政策
  6. 账本 jsonl 追加，记录每点 wall / 内部 mission 次数 / 缓存命中
"""
import os, sys, io, json, math, time, hashlib, traceback, argparse, tempfile, shutil
from copy import deepcopy
import numpy as np

HERE  = os.path.dirname(os.path.abspath(__file__))
ROOT  = os.path.abspath(os.path.join(HERE, '..'))
WORK  = r'D:/RCAIDE/research/boeing737_official/run/VnV/Vehicles'
SRC   = r'D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py'
AFDIR = os.path.join(WORK, 'Airfoils')
os.makedirs(os.path.join(ROOT, 'results', 'tmp'), exist_ok=True)
CACHE = os.path.join(ROOT, 'results', 'evaluator_cache.jsonl')
LEDGER= os.path.join(ROOT, 'results', 'evaluator_ledger.jsonl')

# ---------------- 冻结输入（Issue #22 B0 契约） ----------------
FROZEN = dict(
    oew_kg        = 41413.0,
    payload_kg    = 17000.0,
    fuel_start_kg = 15000.0,
    max_fuel_kg   = 20897.0,
    mtow_kg       = 79016.0,
    mzfw_kg       = 62731.0,
    cruise_alt_m  = 10668.0,
    h0_m          = 0.0,  v0_ms = 125.0,
    hf_m          = 1500.0, vf_ms = 145.0,
    reserve_kg    = 1500.0,
    max_mach      = 0.82,
    min_tas_ms    = 100.0,
    max_alt_m     = 12000.0,
    tol_range_frac= 0.005,
    tol_mass_kg   = 0.01,
    climb_rates   = (10.0, 7.0, 6.0),
    descent_rates = (8.0, 8.0, 6.0),
)

# ---------------- G14 设计变量契约 ----------------
VARS = [
    ('x1',  'root_chord_m',           7.760,    7.0,   8.5),
    ('x2',  'kink_chord_m',           3.880,    3.3,   4.5),
    ('x3',  'section2_chord_m',       1.7072,   1.4,   2.0),
    ('x4',  'tip_chord_m',            0.782,    0.65,  0.95),
    ('x5',  'span_m',                 34.32,    32.0,  36.0),
    ('x6',  'inboard_sweep_deg',      28.225,   23.0,  34.0),
    ('x7',  'outboard_sweep_deg',     25.0,     20.0,  32.0),
    ('x8',  'kink_eta',               0.324,    0.25,  0.40),
    ('x9',  'kink_twist_deg',         0.047193, -1.5,  2.0),
    ('x10', 'outboard_twist_delta_deg', 0.0,    -2.0,  1.5),
    ('x11', 'inboard_dihedral_deg',   2.5,      0.0,   5.0),
    ('x12', 'outboard_dihedral_deg',  5.5,      2.0,   8.0),
    ('x13', 'inboard_tc',             0.10,     0.09,  0.13),
    ('x14', 'outboard_tc',            0.10,     0.08,  0.12),
]
X0 = {n: b for n, _, b, _, _ in VARS}
LO = {n: lo for n, _, _, lo, _ in VARS}
HI = {n: hi for n, _, _, _, hi in VARS}
NAMES = [n for n, a, b, c, d in VARS]

# 翼型基准真实厚度（由 import_airfoil_geometry 测得，见 g0 报告）
AF_BASE_TC = {'root': 0.153742, 'yehudi': 0.125728, 'section_2': 0.100287, 'tip': 0.108006}
AF_FILES = {
    'root':      'transonic_wing_root_section_airfoil.txt',
    'yehudi':    'transonic_wing_inboard_section_airfoil.txt',
    'section_2': 'transonic_wing_outboard_section_airfoil.txt',
    'tip':       'transonic_wing_tip_section_airfoil.txt',
}

# ---------------- 几何写入 ----------------
def clip_x(x):
    return {k: float(min(HI[k], max(LO[k], float(x.get(k, X0[k]))))) for k in NAMES}


def geom_hash(x, task):
    blob = json.dumps({'x': {k: round(x[k], 10) for k in NAMES},
                       'task': task, 'frozen': FROZEN}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def write_airfoils(x, tmpdir):
    tgt = {'root': x['x13'], 'yehudi': x['x13'], 'section_2': x['x14'], 'tip': x['x14']}
    out = {}
    for seg, fn in AF_FILES.items():
        src = os.path.join(AFDIR, fn)
        scale = tgt[seg] / AF_BASE_TC[seg]
        dst = os.path.join(tmpdir, seg + '_%.6f.txt' % scale)
        raw = io.open(src, encoding='utf-8').read().splitlines()
        lines = []
        for i, ln in enumerate(raw):
            if i < 3:
                lines.append(ln); continue
            s = ln.strip()
            if not s:
                lines.append(ln); continue
            p = s.split()
            if len(p) >= 2:
                try:
                    lines.append('  %.6f  %.6f' % (float(p[0]), float(p[1]) * scale)); continue
                except ValueError:
                    pass
            lines.append(ln)
        io.open(dst, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
        out[seg] = dst
    return out


def apply_geometry(wing, x, af_paths):
    rc = x['x1']
    w = wing
    w.chords.root = rc
    s = w.segments
    s['root'].root_chord_percent       = 1.0
    s['yehudi'].root_chord_percent     = x['x2'] / rc
    s['section_2'].root_chord_percent  = x['x3'] / rc
    s['tip'].root_chord_percent        = x['x4'] / rc
    w.spans.projected = x['x5']
    s['root'].sweeps.quarter_chord     = math.radians(x['x6'])
    s['yehudi'].sweeps.quarter_chord   = math.radians(x['x7'])
    s['yehudi'].percent_span_location  = x['x8']
    s['yehudi'].twist                  = math.radians(x['x9'])
    s['section_2'].twist               = math.radians(0.00258 + x['x10'])
    s['tip'].twist                     = math.radians(0.0 + x['x10'])
    s['root'].dihedral_outboard        = math.radians(x['x11'])
    s['yehudi'].dihedral_outboard      = math.radians(x['x12'])
    s['section_2'].dihedral_outboard   = math.radians(x['x12'])
    for seg in ('root', 'yehudi', 'section_2', 'tip'):
        s[seg].thickness_to_chord = (x['x13'] if seg in ('root', 'yehudi') else x['x14'])
        if af_paths and seg in af_paths:
            s[seg].airfoil.coordinate_file = af_paths[seg]


def fix_mass(an):
    m_start = FROZEN['oew_kg'] + FROZEN['payload_kg'] + FROZEN['fuel_start_kg']
    for tag, a in an.items():
        w = a.weights
        w.settings.overwrite_operating_empty_weight = False
        w.settings.run_weights_analysis = False
        w.settings.update_fuel_mass = False
        w.settings.update_max_fuel_mass = False
        w.print_weight_analysis_report = False
        try: a.geometry.settings.update_max_fuel = False
        except Exception: pass
        mp = a.vehicle.mass_properties
        mp.operating_empty = FROZEN['oew_kg']
        mp.payload = FROZEN['payload_kg']
        mp.max_payload = FROZEN['payload_kg']
        mp.fuel = FROZEN['fuel_start_kg']
        mp.max_fuel = FROZEN['max_fuel_kg']
        mp.max_takeoff = FROZEN['mtow_kg']
        mp.max_zero_fuel = FROZEN['mzfw_kg']
        mp.takeoff = m_start
        net = a.vehicle.networks['fuel']
        for fl in net.fuel_lines.values():
            for tk in fl.fuel_tanks.values():
                tk.fuel.mass_properties.mass = FROZEN['fuel_start_kg']
    return m_start


def load_ns():
    src = io.open(SRC, encoding='utf-8').read()
    ns = {'__file__': SRC, '__name__': '__main__'}
    exec(compile(src[:src.index('# BLOCK 19')], SRC, 'exec'), ns)
    return ns


def build_env(x, af_paths, do_geometry=True):
    ns = load_ns()
    veh = ns['vehicle_setup']()
    cfgs = ns['configs_setup'](veh)
    an = ns['analyses_setup'](cfgs)
    a = an['cruise']
    apply_geometry(a.vehicle.wings['main_wing'], x, af_paths)
    if do_geometry:
        from RCAIDE.Library.Mission.Common.Pre_Process.geometry import geometry_preprocess_routine
        geometry_preprocess_routine(a)
    m_start = fix_mass(an)
    return ns, an, m_start


def tas_at(h, mach):
    import RCAIDE
    ATM = RCAIDE.Framework.Analyses.Atmospheric.US_Standard_1976()
    st = ATM.compute_values(np.array([[float(h)]]))
    return mach * float(np.ravel(st.speed_of_sound)[0])


def mk_seg(Seg, tag, kind, **kw):
    cls = Seg
    for k in kind.split('.'):
        cls = getattr(cls, k)
    sg = cls()
    sg.tag = tag
    for k, v in kw.items():
        setattr(sg, k, v)
    sg.flight_dynamics.force_x = True
    sg.flight_dynamics.force_z = True
    sg.assigned_control_variables.throttle.active = True
    sg.assigned_control_variables.throttle.assigned_propulsors = [['starboard_propulsor', 'port_propulsor']]
    sg.assigned_control_variables.pitch_angle.active = True
    return sg


def build_mission(Seg, analyses, task, cruise_km):
    import RCAIDE
    m = RCAIDE.Framework.Mission.Sequential_Segments()
    m.tag = 'fsaf_geom_mission'
    base = RCAIDE.Framework.Mission.Segments.Segment()
    base.state.numerics.solver.type = 'root_finder'
    m.base_segment = base
    hc = FROZEN['cruise_alt_m']
    mc = task['mach']
    TAS_C = tas_at(hc, mc)
    cr = FROZEN['climb_rates']
    dr = FROZEN['descent_rates']
    segs = [
        mk_seg(Seg, 'climb_1', 'Climb.Constant_Speed_Constant_Rate',
               altitude_start=FROZEN['h0_m'], altitude_end=3000.0,
               air_speed=FROZEN['v0_ms'], climb_rate=cr[0]),
        mk_seg(Seg, 'climb_2', 'Climb.Linear_Speed_Constant_Rate',
               altitude_start=3000.0, altitude_end=8000.0,
               air_speed_start=FROZEN['v0_ms'], air_speed_end=190.0, climb_rate=cr[1]),
        mk_seg(Seg, 'climb_3', 'Climb.Linear_Speed_Constant_Rate',
               altitude_start=8000.0, altitude_end=hc,
               air_speed_start=None, air_speed_end=TAS_C, climb_rate=cr[2]),
        mk_seg(Seg, 'cruise', 'Cruise.Constant_Mach_Constant_Altitude',
               altitude=hc, mach_number=mc, distance=cruise_km * 1000.0),
        mk_seg(Seg, 'descent_1', 'Descent.Linear_Speed_Constant_Rate',
               altitude_start=hc, altitude_end=8000.0,
               air_speed_start=None, air_speed_end=200.0, descent_rate=dr[0]),
        mk_seg(Seg, 'descent_2', 'Descent.Linear_Speed_Constant_Rate',
               altitude_start=8000.0, altitude_end=4000.0,
               air_speed_start=None, air_speed_end=170.0, descent_rate=dr[1]),
        mk_seg(Seg, 'descent_3', 'Descent.Linear_Speed_Constant_Rate',
               altitude_start=4000.0, altitude_end=FROZEN['hf_m'],
               air_speed_start=None, air_speed_end=FROZEN['vf_ms'], descent_rate=dr[2]),
    ]
    for s in segs:
        s.analyses.extend(analyses)
        m.append_segment(s)
    return m

def extract(res):
    out = []
    for s in res.segments:
        c = s.state.conditions
        t = np.array(c.frames.inertial.time).ravel(); n = len(t)
        g = lambda f: np.array(f).ravel()[:n]
        try: tas = np.linalg.norm(np.array(c.freestream.velocity), axis=1).ravel()[:n]
        except Exception: tas = np.zeros(n)
        try:
            tv = np.array(c.frames.body.thrust_force_vector)
            thr_force = tv[:n, 0] if tv.ndim == 2 else tv.ravel()[:n]
        except Exception: thr_force = np.zeros(n)
        try:
            thr = np.zeros(n)
            for _, p in c.energy.propulsors.items():
                try: thr = thr + g(p.throttle[:, 0])
                except Exception: pass
            thr = thr / max(1, len(list(c.energy.propulsors.keys())))
        except Exception: thr = np.zeros(n)
        try: mdot = g(c.weights.vehicle.mass_rate[:, 0])
        except Exception: mdot = np.zeros(n)
        rec = {
            'tag': s.tag, 'n': int(n),
            'converged': bool(getattr(s, 'converged', False)),
            't': g(c.frames.inertial.time[:, 0]).tolist(),
            'alt': g(c.freestream.altitude[:, 0]).tolist(),
            'tas': tas.tolist(),
            'mach': g(c.freestream.mach_number[:, 0]).tolist(),
            'range': g(c.frames.inertial.position_vector[:, 0]).tolist(),
            'mass': g(c.weights.vehicle.mass[:, 0]).tolist(),
            'mdot': mdot.tolist(),
            'throttle': thr.tolist(),
            'thrust': thr_force.tolist(),
        }
        out.append(rec)
    return out


def run_mission(x, task, af_paths=None, do_geometry=True):
    ns, an, m_start = build_env(x, af_paths, do_geometry=do_geometry)
    import RCAIDE
    Seg = RCAIDE.Framework.Mission.Segments
    analyses = an['cruise']
    target = task['range_km']
    cruise_km = target
    recs = None; n_iter = 0
    for it in range(4):
        n_iter = it + 1
        mission = build_mission(Seg, analyses, task, cruise_km)
        res = mission.evaluate()
        recs = extract(res)
        total = (recs[-1]['range'][-1] - recs[0]['range'][0]) / 1000.0
        if abs(total - target) <= FROZEN['tol_range_frac'] * max(1.0, target):
            break
        noncr = sum((r['range'][-1] - r['range'][0]) for r in recs if r['tag'] != 'cruise') / 1000.0
        cruise_km = max(10.0, target - noncr)
    w = an['cruise'].vehicle.wings['main_wing']
    summary = {
        'm_start': float(m_start),
        'm_end': float(recs[-1]['mass'][-1]),
        'fuel_total_kg': float(recs[0]['mass'][0] - recs[-1]['mass'][-1]),
        'range_km': float((recs[-1]['range'][-1] - recs[0]['range'][0]) / 1000.0),
        'time_total_s': float(recs[-1]['t'][-1] - recs[0]['t'][0]),
        'cruise_km_used': float(cruise_km),
        'n_range_iter': int(n_iter),
        'converged_all': bool(all(r['converged'] for r in recs)),
        'geom': {
            'S_ref': float(w.areas.reference), 'AR': float(w.aspect_ratio),
            'b': float(w.spans.projected), 'MAC': float(w.chords.mean_aerodynamic),
            'taper': float(w.taper), 'S_wetted': float(w.areas.wetted),
            't_c_w': float(w.thickness_to_chord),
            'ac_x': float(w.aerodynamic_center[0]),
            'LEMAC': float(getattr(w, 'LEMAC', float('nan'))),
            'seg_tc': {k: float(v.thickness_to_chord) for k, v in w.segments.items()},
        },
        'segments': [{'tag': r['tag'], 'n': r['n'], 't0': r['t'][0], 't1': r['t'][-1],
                      'alt0': r['alt'][0], 'alt1': r['alt'][-1],
                      'v0': r['tas'][0], 'v1': r['tas'][-1],
                      'mach_max': float(np.max(r['mach'])), 'mach_min': float(np.min(r['mach'])),
                      'tas_min': float(np.min(r['tas'])), 'tas_max': float(np.max(r['tas'])),
                      'mass0': r['mass'][0], 'mass1': r['mass'][-1],
                      'range0': r['range'][0], 'range1': r['range'][-1],
                      'thrust_min': float(np.min(r['thrust'])), 'thrust_max': float(np.max(r['thrust'])),
                      'throttle_min': float(np.min(r['throttle'])), 'throttle_max': float(np.max(r['throttle'])),
                      'conv': r['converged']} for r in recs],
    }
    fuel_int = 0.0
    for r in recs:
        t = np.asarray(r['t'], float); md = np.asarray(r['mdot'], float)
        if len(t) > 1:
            fuel_int += float(np.sum(0.5 * (md[1:] + md[:-1]) * np.diff(t)))
    summary['fuel_integral_kg'] = fuel_int
    return summary, recs


def evaluate_aircraft(x, task, use_cache=True, verbose=False):
    t0 = time.time()
    x = clip_x(x)
    key = geom_hash(x, task)
    rec = {'key': key, 'x': x, 'task': dict(task), 'valid': True, 'feasible': False,
           'objective_fuel_kg': None, 'failure_codes': [], 'cache_hit': False,
           'wall_s': 0.0, 'n_mission_calls': 0}
    if use_cache and os.path.exists(CACHE):
        with io.open(CACHE, encoding='utf-8') as f:
            for line in f:
                try: c = json.loads(line)
                except Exception: continue
                if c.get('key') == key:
                    rec.update(c)
                    rec['cache_hit'] = True
                    rec['wall_s'] = round(time.time() - t0, 3)
                    return rec
    if task['range_km'] <= 0:
        rec['valid'] = False; rec['failure_codes'] = ['NONPOSITIVE_RANGE']
        return rec
    if not (0.0 < task['mach'] <= FROZEN['max_mach']):
        rec['valid'] = False; rec['failure_codes'] = ['MACH_OUT_OF_ENVELOPE(%.4f)' % task['mach']]
        return rec
    m_start = FROZEN['oew_kg'] + FROZEN['payload_kg'] + FROZEN['fuel_start_kg']
    if m_start > FROZEN['mtow_kg']:
        rec['valid'] = False; rec['failure_codes'] = ['MTOW_EXCEEDED']
        return rec

    # 注意：Windows 上 tempfile.mkdtemp 会继承受限 ACL，子进程写不进；手工 makedirs 规避
    tmpdir = os.path.join(ROOT, 'results', 'tmp', 'geo_' + key + '_' + str(os.getpid()))
    os.makedirs(tmpdir, exist_ok=True)
    try:
        af_paths = write_airfoils(x, tmpdir)
        try:
            summary, recs = run_mission(x, task, af_paths)
        except Exception:
            rec['feasible'] = False
            rec['failure_codes'] = ['FAIL_EXCEPTION']
            rec['traceback'] = traceback.format_exc()[-1500:]
            rec['wall_s'] = round(time.time() - t0, 2)
            _append_ledger({k: rec[k] for k in ('key', 'task', 'feasible', 'failure_codes', 'wall_s')})
            return rec
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    codes = []
    margins = {}
    if not np.isfinite(summary['fuel_total_kg']):
        codes.append('NONFINITE_FUEL')
    if not summary['converged_all']:
        bad = [s['tag'] for s in summary['segments'] if not s['conv']]
        codes.append('NOT_CONVERGED:' + ','.join(bad))
    rerr = summary['range_km'] - task['range_km']
    margins['range_err_km'] = rerr
    if abs(rerr) > FROZEN['tol_range_frac'] * max(1.0, task['range_km']):
        codes.append('RANGE_NOT_MET(%.4f)' % rerr)
    mc = summary['m_start'] - summary['m_end'] - summary['fuel_total_kg']
    margins['mass_closure_kg'] = mc
    if abs(mc) > FROZEN['tol_mass_kg']:
        codes.append('MASS_NOT_CLOSED(%.6f)' % mc)
    fd = summary['fuel_integral_kg'] - summary['fuel_total_kg']
    margins['fuel_integral_delta_kg'] = fd
    if abs(fd) > max(1.0, 1e-3 * abs(summary['fuel_total_kg'])):
        codes.append('FUEL_INTEGRAL_MISMATCH(%.3f)' % fd)
    fuel_end = summary['m_end'] - (FROZEN['oew_kg'] + FROZEN['payload_kg'])
    margins['fuel_end_kg'] = fuel_end
    margins['reserve_kg'] = FROZEN['reserve_kg']
    margins['reserve_margin_kg'] = fuel_end - FROZEN['reserve_kg']
    if fuel_end < 0:
        codes.append('NEGATIVE_END_FUEL(%.1f)' % fuel_end)
    elif fuel_end < FROZEN['reserve_kg']:
        codes.append('RESERVE_NOT_MET(%.1f<%.1f)' % (fuel_end, FROZEN['reserve_kg']))
    viol = []
    thr_max = -9e9; thr_min = 9e9; tr_min = 9e9
    for s in summary['segments']:
        if s['mach_max'] > FROZEN['max_mach']:
            viol.append('%s:MACH=%.4f' % (s['tag'], s['mach_max']))
        if s['tas_min'] < FROZEN['min_tas_ms']:
            viol.append('%s:TAS=%.2f' % (s['tag'], s['tas_min']))
        for k in ('alt0', 'alt1'):
            if s[k] < -1e-6 or s[k] > FROZEN['max_alt_m']:
                viol.append('%s:%s=%.1f' % (s['tag'], k, s[k]))
        thr_max = max(thr_max, s['throttle_max']); thr_min = min(thr_min, s['throttle_min'])
        tr_min = min(tr_min, s['thrust_min'])
    margins['throttle_max'] = float(thr_max)
    margins['throttle_min'] = float(thr_min)
    margins['thrust_min_n'] = float(tr_min)
    if thr_max > 1.0 + 1e-9:
        codes.append('THROTTLE_OVER(%.4f)' % thr_max)
    if thr_min < -1e-9:
        codes.append('THROTTLE_NEG(%.4f)' % thr_min)
    if tr_min < -1.0:
        codes.append('NEGATIVE_THRUST(%.2f)' % tr_min)
    if viol:
        codes.append('ENVELOPE:' + ';'.join(viol[:4]))
    for r in recs:
        if np.any(np.diff(np.asarray(r['mass'], float)) > 1e-6):
            codes.append('FUEL_NOT_MONOTONE:%s' % r['tag']); break

    rec.update({
        'feasible': len(codes) == 0,
        'objective_fuel_kg': float(summary['fuel_total_kg']),
        'failure_codes': codes,
        'constraint_margins': margins,
        'summary': summary,
        'n_mission_calls': summary['n_range_iter'],
    })
    rec['wall_s'] = round(time.time() - t0, 2)
    _append_ledger({k: rec.get(k) for k in ('key', 'task', 'feasible', 'objective_fuel_kg',
                                            'failure_codes', 'wall_s', 'n_mission_calls')})
    if use_cache:
        _append_cache(rec)
    if verbose:
        print('[eval] %s feasible=%s fuel=%.3f wall=%.1fs %s' % (
            key, rec['feasible'], rec['objective_fuel_kg'] or -1, rec['wall_s'],
            ','.join(codes) if codes else 'OK'), flush=True)
    return rec


def _append_ledger(rec):
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    r = dict(rec); r['ts'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    with io.open(LEDGER, 'a', encoding='utf-8') as f:
        f.write(json.dumps(r, ensure_ascii=False) + '\n')


def _append_cache(rec):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with io.open(CACHE, 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec, ensure_ascii=False) + '\n')

def selftest():
    print('=== G1 评价器自检 ===', flush=True)
    print('Python:', sys.version.split()[0], flush=True)
    print('workdir:', WORK, flush=True)
    os.chdir(WORK)

    task = {'range_km': 926.0, 'mach': 0.785}
    t0 = time.time()
    r = evaluate_aircraft(X0, task, use_cache=False, verbose=True)
    print('--- 结果 ---')
    print('  feasible      =', r['feasible'])
    print('  fuel_kg       =', r['objective_fuel_kg'])
    print('  failure_codes =', r['failure_codes'])
    print('  wall_s        =', round(time.time() - t0, 1))
    if 'summary' in r:
        s = r['summary']; g = s['geom']
        print('  几何: S=%.4f AR=%.4f b=%.4f MAC=%.4f taper=%.5f wetted=%.3f t_c_w=%.5f' % (
            g['S_ref'], g['AR'], g['b'], g['MAC'], g['taper'], g['S_wetted'], g['t_c_w']))
        print('  段 t/c:', json.dumps(g['seg_tc']))
        print('  质量: m_start=%.3f m_end=%.3f fuel=%.3f' % (s['m_start'], s['m_end'], s['fuel_total_kg']))
        print('  航程: %.4f km (目标 %.1f)  n_iter=%d' % (s['range_km'], task['range_km'], s['n_range_iter']))
        print('  约束:', json.dumps(r['constraint_margins'], ensure_ascii=False))
        for seg in s['segments']:
            print('    %-10s conv=%s thr=[%.3f,%.3f] Mmax=%.4f Vmin=%.1f Tmin=%.1f' % (
                seg['tag'], seg['conv'], seg['throttle_min'], seg['throttle_max'],
                seg['mach_max'], seg['tas_min'], seg['thrust_min']))
    print('[对照] #21 A2 主算例油耗 = 3520.106 kg（声明 S=124.862 AR=10.18 口径）')

    print('=== 冒烟 1: x5 展长 +5% ===', flush=True)
    x2 = dict(X0); x2['x5'] = X0['x5'] * 1.05
    r2 = evaluate_aircraft(x2, task, use_cache=False, verbose=True)
    if r['objective_fuel_kg'] and r2['objective_fuel_kg']:
        print('  Δfuel = %+.3f kg (%+.4f%%)' % (
            r2['objective_fuel_kg'] - r['objective_fuel_kg'],
            100.0*(r2['objective_fuel_kg']-r['objective_fuel_kg'])/r['objective_fuel_kg']))

    print('=== 冒烟 2: x13 内翼厚度 -10% ===', flush=True)
    x3 = dict(X0); x3['x13'] = X0['x13'] * 0.90
    r3 = evaluate_aircraft(x3, task, use_cache=False, verbose=True)
    if 'summary' in r3:
        print('  seg_tc:', json.dumps(r3['summary']['geom']['seg_tc']))
    if r['objective_fuel_kg'] and r3['objective_fuel_kg']:
        print('  Δfuel = %+.3f kg (%+.4f%%)' % (
            r3['objective_fuel_kg'] - r['objective_fuel_kg'],
            100.0*(r3['objective_fuel_kg']-r['objective_fuel_kg'])/r['objective_fuel_kg']))

    print('=== 冒烟 3: x6 内翼后掠 +5% ===', flush=True)
    x4 = dict(X0); x4['x6'] = X0['x6'] * 1.05
    r4 = evaluate_aircraft(x4, task, use_cache=False, verbose=True)
    if r['objective_fuel_kg'] and r4['objective_fuel_kg']:
        print('  Δfuel = %+.3f kg (%+.4f%%)' % (
            r4['objective_fuel_kg'] - r['objective_fuel_kg'],
            100.0*(r4['objective_fuel_kg']-r['objective_fuel_kg'])/r['objective_fuel_kg']))
    print('[OK] 自检完成')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--task', default='926,0.785')
    ap.add_argument('--x', default=None, help='JSON 覆盖')
    a = ap.parse_args()
    if a.selftest:
        selftest()
    else:
        rk, mh = [float(v) for v in a.task.split(',')]
        xx = dict(X0)
        if a.x:
            xx.update(json.loads(a.x))
        print(json.dumps(evaluate_aircraft(xx, {'range_km': rk, 'mach': mh}, verbose=True),
                         ensure_ascii=False, indent=1)[:6000])