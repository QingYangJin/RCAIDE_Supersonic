# -*- coding: utf-8 -*-
"""G0 几何变量绑定与生效链探针（Issue #22 / A0）

对参考构型 x0 施加每个设计变量的单点扰动，走真实 RCAIDE 几何预处理链
（Library/Mission/Common/Pre_Process/geometry.py :: geometry_preprocess_routine），
记录派生量（S / AR / taper / MAC / 湿面积 / 油箱容积 / 气动中心 / 各段几何）的真实变化。

目的：回答 A0 的三个必答问题
  1. 源码声明基准值（b=34.32, S=124.862, AR=10.18）在真实预处理链下是否被覆盖？
  2. G14 每个变量是否真的进入气动/几何/容量链（存在无效或哑变量？）
  3. 各派生量的数值噪声水平（用于后续"变量有效性"判据）

用法：
  python g0_bindings.py --out ../results/g0_bindings.json
"""
import os, sys, io, json, math, argparse, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = r'D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py'
WORK = r'D:/RCAIDE/research/boeing737_official/run/VnV/Vehicles'

# ---------------- 变量定义（Issue #22 A0 G14 契约） ----------------
# name, 单位, 源码基准, 建议下界, 建议上界
VARS = [
    ('x1',  'root_chord_m',      7.760,   7.0,  8.5),
    ('x2',  'kink_chord_m',      3.880,   3.3,  4.5),
    ('x3',  'section2_chord_m',  1.7072,  1.4,  2.0),
    ('x4',  'tip_chord_m',       0.782,   0.65, 0.95),
    ('x5',  'span_m',            34.32,   32.0, 36.0),
    ('x6',  'inboard_sweep_deg', 28.225,  23.0, 34.0),
    ('x7',  'outboard_sweep_deg',25.0,    20.0, 32.0),
    ('x8',  'kink_eta',          0.324,   0.25, 0.40),
    ('x9',  'kink_twist_deg',    0.047193, -1.5, 2.0),
    ('x10', 'outboard_twist_delta_deg', 0.0, -2.0, 1.5),
    ('x11', 'inboard_dihedral_deg', 2.5,  0.0,  5.0),
    ('x12', 'outboard_dihedral_deg', 5.5, 2.0,  8.0),
    ('x13', 'inboard_tc',        0.10,    0.09, 0.13),
    ('x14', 'outboard_tc',       0.10,    0.08, 0.12),
]

# 源码声明基准（用于对照）
DECLARED = dict(root_chord=7.760, tip_chord=0.782, span=34.32,
                S_ref=124.862, AR=10.18, taper=0.1, wetted=225.08)


def load_ns():
    src = io.open(SRC, encoding='utf-8').read()
    prefix = src[:src.index('# BLOCK 19')]
    ns = {'__file__': SRC, '__name__': '__main__'}
    exec(compile(prefix, SRC, 'exec'), ns)
    return ns


def build_analyses(ns):
    veh = ns['vehicle_setup']()
    cfgs = ns['configs_setup'](veh)
    an = ns['analyses_setup'](cfgs)
    return an


def apply_x(wing, x):
    """把设计向量 x（dict）写入主翼，返回实际生效值字典。
    只写 A0 表里声明的 RCAIDE 绑定字段；派生量一律不直接写。"""
    uw = wing
    # x1 根弦
    uw.chords.root = x['x1']
    # x2/x3/x4 通过 root_chord_percent 表达
    rc = x['x1']
    segs = uw.segments
    segs['root'].root_chord_percent    = 1.0
    segs['yehudi'].root_chord_percent  = x['x2'] / rc
    segs['section_2'].root_chord_percent = x['x3'] / rc
    segs['tip'].root_chord_percent     = x['x4'] / rc
    # x5 展长
    uw.spans.projected = x['x5']
    # x6/x7 后掠
    segs['root'].sweeps.quarter_chord    = math.radians(x['x6'])
    segs['yehudi'].sweeps.quarter_chord  = math.radians(x['x7'])
    # x8 KINK 展向位置
    segs['yehudi'].percent_span_location = x['x8']
    # x9 KINK 扭转
    segs['yehudi'].twist = math.radians(x['x9'])
    # x10 外翼扭转增量（Section_2 / Tip 基准 0.00258deg / 0deg + 同一增量）
    segs['section_2'].twist = math.radians(0.00258 + x['x10'])
    segs['tip'].twist       = math.radians(0.0 + x['x10'])
    # x11/x12 上反
    segs['root'].dihedral_outboard    = math.radians(x['x11'])
    segs['yehudi'].dihedral_outboard  = math.radians(x['x12'])
    segs['section_2'].dihedral_outboard = math.radians(x['x12'])
    # x13/x14 厚度
    segs['root'].thickness_to_chord     = x['x13']
    segs['yehudi'].thickness_to_chord   = x['x13']
    segs['section_2'].thickness_to_chord = x['x14']
    segs['tip'].thickness_to_chord      = x['x14']
    return uw


def snapshot(an):
    """跑真实几何预处理链后，抓派生量与生效字段。"""
    a = an['cruise']
    veh = a.vehicle
    w = veh.wings['main_wing']
    segs = w.segments
    snap = {
        'S_ref':            float(w.areas.reference),
        'S_projected':      float(getattr(w.areas, 'projected', 0.0) or 0.0),
        'AR':               float(w.aspect_ratio),
        'b_projected':      float(w.spans.projected),
        'b_total':          float(w.spans.total),
        'c_root':           float(w.chords.root),
        'c_tip':            float(w.chords.tip),
        'c_mac':            float(w.chords.mean_aerodynamic),
        'c_mgc':            float(getattr(w.chords, 'mean_geometric', 0.0) or 0.0),
        'taper':            float(w.taper),
        'S_wetted':         float(w.areas.wetted),
        'S_front':          float(getattr(w.areas, 'front_projected', 0.0) or 0.0),
        'sweep_qc_eff_deg': float(math.degrees(w.sweeps.quarter_chord)),
        'sweep_le_eff_deg': float(math.degrees(w.sweeps.leading_edge)) if w.sweeps.leading_edge is not None else None,
        't_c_area_w':       float(w.thickness_to_chord),
        'ac_x':             float(w.aerodynamic_center[0]),
        'ac_y':             float(w.aerodynamic_center[1]),
        'ac_z':             float(w.aerodynamic_center[2]),
        'LEMAC':            float(getattr(w, 'LEMAC', float('nan'))),
        'vehicle_ref_area': float(veh.reference_area),
        'vehicle_ref_chord':float(veh.reference_chord),
        'vehicle_ref_span': float(veh.reference_span),
        'segments': {},
    }
    for tag, s in segs.items():
        snap['segments'][tag] = {
            'pct_span':      float(s.percent_span_location),
            'root_chord_pct':float(s.root_chord_percent),
            'twist_deg':     float(math.degrees(s.twist)),
            'dihedral_deg':  float(math.degrees(s.dihedral_outboard)),
            'sweep_qc_deg':  float(math.degrees(s.sweeps.quarter_chord)) if s.sweeps.quarter_chord is not None else None,
            'sweep_le_deg':  float(math.degrees(s.sweeps.leading_edge)) if getattr(s.sweeps,'leading_edge',None) is not None else None,
            'tc':            float(s.thickness_to_chord),
            'area_ref':      float(getattr(s.areas,'reference',0.0) or 0.0),
            'area_wetted':   float(getattr(s.areas,'wetted',0.0) or 0.0),
            'origin':        [[float(v) for v in row] for row in s.origin],
        }
    # 油箱
    tanks = []
    net = veh.networks['fuel']
    for fl in net.fuel_lines.values():
        for tk in fl.fuel_tanks.values():
            tanks.append({
                'tag': str(tk.tag),
                'net_volume': float(getattr(tk.volume_properties, 'net_volume', float('nan'))),
                'gross_volume': float(getattr(tk.volume_properties, 'gross_volume', float('nan'))),
            })
    snap['tanks'] = tanks
    snap['max_fuel_volume'] = float(getattr(veh.volume_properties, 'max_fuel', float('nan')))
    return snap


def run_once(ns, x, do_geometry=True):
    """干净重构型 -> 写 x -> 跑几何预处理 -> 快照。"""
    an = build_analyses(ns)
    a = an['cruise']
    w = a.vehicle.wings['main_wing']
    apply_x(w, x)
    # 注意：configs 是 deepcopy 的，需要同步到 cruise 的 vehicle
    if do_geometry:
        import RCAIDE
        from RCAIDE.Library.Mission.Common.Pre_Process.geometry import geometry_preprocess_routine
        geometry_preprocess_routine(a)
    return snapshot(an)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(HERE, '..', 'results', 'g0_bindings.json'))
    ap.add_argument('--perturb-frac', type=float, default=0.10,
                    help='单点扰动幅度（相对范围宽度的比例）')
    args = ap.parse_args()
    out = os.path.abspath(args.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)

    os.chdir(WORK)
    ns = load_ns()

    LOG = []
    def log(*a):
        s = ' '.join(str(t) for t in a)
        LOG.append(s)
        print(s, flush=True)

    log('===== G0 几何变量绑定与生效链探针 =====')
    log('RCAIDE 源:', SRC)

    # ---- 0. 参考构型 x0 ----
    x0 = {name: base for name, _, base, _, _ in VARS}
    log('\n--- x0（源码基准，未跑几何链）---')
    try:
        raw0 = run_once(ns, x0, do_geometry=False)
        log('  S_ref=%.6f AR=%.6f b=%.6f c_root=%.6f c_tip=%.6f wetted=%.6f' % (
            raw0['S_ref'], raw0['AR'], raw0['b_projected'], raw0['c_root'], raw0['c_tip'], raw0['S_wetted']))
        log('  [自洽性] b^2/S = %.6f  (声明 AR=%.4f)' % (raw0['b_projected']**2 / raw0['S_ref'], raw0['AR']))
    except Exception:
        log('  EXC', traceback.format_exc()[-1500:])
        raw0 = None

    log('\n--- x0（走真实几何预处理链 geometry_preprocess_routine）---')
    try:
        g0 = run_once(ns, x0, do_geometry=True)
        log('  S_ref=%.6f AR=%.6f b=%.6f c_root=%.6f c_tip=%.6f' % (
            g0['S_ref'], g0['AR'], g0['b_projected'], g0['c_root'], g0['c_tip']))
        log('  MAC=%.6f MGC=%.6f taper=%.6f wetted=%.6f front=%.6f' % (
            g0['c_mac'], g0['c_mgc'], g0['taper'], g0['S_wetted'], g0['S_front']))
        log('  sweep_qc_eff=%.4f deg  sweep_le_eff=%.4f deg  t_c=%.6f' % (
            g0['sweep_qc_eff_deg'], g0['sweep_le_eff_deg'] or float('nan'), g0['t_c_area_w']))
        log('  AC=(%.6f, %.6f, %.6f)  LEMAC=%.6f' % (g0['ac_x'], g0['ac_y'], g0['ac_z'], g0['LEMAC']))
        log('  vehicle: ref_area=%.6f ref_chord=%.6f ref_span=%.6f' % (
            g0['vehicle_ref_area'], g0['vehicle_ref_chord'], g0['vehicle_ref_span']))
        log('  tanks: %s' % json.dumps(g0['tanks'], ensure_ascii=False))
        log('  max_fuel_volume=%.6f m3' % g0['max_fuel_volume'])
        log('  [自洽性] b^2/S = %.6f vs AR=%.6f' % (g0['b_projected']**2 / g0['S_ref'], g0['AR']))
        log('  [关键] 声明 S=%.6f -> 实际 S=%.6f (Δ=%+.4f%%)' % (
            DECLARED['S_ref'], g0['S_ref'], 100.0*(g0['S_ref']-DECLARED['S_ref'])/DECLARED['S_ref']))
        log('  [关键] 声明 AR=%.4f -> 实际 AR=%.4f' % (DECLARED['AR'], g0['AR']))
        for tag, s in g0['segments'].items():
            log('    seg %-10s pct=%.4f rc%%=%.5f twist=%+.4f dih=%+.4f swqc=%+.4f tc=%.4f Sref=%.4f Swet=%.4f' % (
                tag, s['pct_span'], s['root_chord_pct'], s['twist_deg'], s['dihedral_deg'],
                s['sweep_qc_deg'] or float('nan'), s['tc'], s['area_ref'], s['area_wetted']))
    except Exception:
        log('  EXC', traceback.format_exc()[-3000:])
        g0 = None

    # ---- 1. 每个变量单点扰动 ----
    results = {'x0': {'raw': raw0, 'geom': g0}, 'vars': {}, 'meta': {
        'src': SRC, 'work': WORK, 'perturb_frac': args.perturb_frac,
        'declared': DECLARED,
        'env': {'python': sys.version, 'executable': sys.executable},
    }}
    log('\n===== 单点扰动生效链 =====')
    KEY_METRICS = ['S_ref', 'AR', 'c_mac', 'c_tip', 'taper', 'S_wetted', 'sweep_qc_eff_deg',
                   'sweep_le_eff_deg', 't_c_area_w', 'ac_x', 'b_total', 'max_fuel_volume', 'LEMAC']
    for name, unit, base, lo, hi in VARS:
        width = hi - lo
        delta = width * args.perturb_frac
        entry = {'unit': unit, 'base': base, 'lo': lo, 'hi': hi, 'delta': delta, 'runs': {}}
        for sgn, xv in (('+', base + delta), ('-', base - delta)):
            x = dict(x0)
            x[name] = xv
            try:
                snap = run_once(ns, x, do_geometry=True)
                entry['runs'][sgn] = snap
            except Exception:
                entry['runs'][sgn] = {'error': traceback.format_exc()[-1200:]}
        # 计算敏感性
        if g0 is not None and '+' in entry['runs'] and '-' in entry['runs']:
            sp, sm = entry['runs']['+'], entry['runs']['-']
            if 'error' not in sp and 'error' not in sm:
                sens = {}
                for k in KEY_METRICS:
                    vp, vm = sp.get(k), sm.get(k)
                    if isinstance(vp, (int, float)) and isinstance(vm, (int, float)) and vp == vp and vm == vm:
                        sens[k] = {'plus': vp, 'minus': vm, 'abs_change': abs(vp - vm),
                                   'rel_change': abs(vp - vm) / abs(g0[k]) if g0.get(k) else None}
                entry['sensitivity'] = sens
                # 判定有效性：任一关键派生量相对变化 > 1e-6
                eff = [k for k, v in sens.items() if (v['rel_change'] or 0) > 1e-6]
                entry['effective_metrics'] = eff
                entry['effective'] = len(eff) > 0
        results['vars'][name] = entry
        if 'sensitivity' in entry:
            s = entry['sensitivity']
            log('%-4s %-26s eff=%s  ' % (name, unit, 'YES' if entry.get('effective') else '**NO**'))
            for k in ['S_ref', 'AR', 'c_mac', 'S_wetted', 'sweep_qc_eff_deg', 'max_fuel_volume']:
                if k in s:
                    log('        %-18s base=%12.6f  d=%+.3e  rel=%.3e' % (
                        k, g0[k], s[k]['plus'] - s[k]['minus'], s[k]['rel_change'] or 0.0))
        else:
            log('%-4s %-26s RUN FAILED' % (name, unit))

    # ---- 2. 分组子空间 ----
    log('\n===== 嵌套子空间定义 =====')
    for gn, vs in [('G8', ['x%d' % i for i in range(1, 9)]),
                   ('G10', ['x%d' % i for i in range(1, 11)]),
                   ('G12', ['x%d' % i for i in range(1, 13)]),
                   ('G14', ['x%d' % i for i in range(1, 15)])]:
        eff = [v for v in vs if results['vars'].get(v, {}).get('effective')]
        log('  %-4s d=%2d  有效变量 %d/%d: %s' % (gn, len(vs), len(eff), len(vs), ','.join(eff)))

    results['subspaces'] = {
        g: {'vars': ['x%d' % i for i in range(1, n+1)],
            'effective': [v for v in ['x%d' % i for i in range(1, n+1)]
                          if results['vars'].get(v, {}).get('effective')]}
        for g, n in [('G8', 8), ('G10', 10), ('G12', 12), ('G14', 14)]
    }

    io.open(out, 'w', encoding='utf-8').write(json.dumps(results, ensure_ascii=False, indent=1))
    log('\n[OK] 写入 %s' % out)
    io.open(out.replace('.json', '.log'), 'w', encoding='utf-8').write('\n'.join(LOG) + '\n')


if __name__ == '__main__':
    main()
