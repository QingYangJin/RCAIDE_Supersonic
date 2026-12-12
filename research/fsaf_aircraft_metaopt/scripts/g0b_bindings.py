# -*- coding: utf-8 -*-
"""G0b 几何变量绑定复核：补测段级字段（twist / dihedral / span location / origin）。

G0 首轮把 x9/x10（扭转）与 x11/x12（上反）判为"无效/仅通过 b_total 生效"，
是因为判据只看翼级派生量。扭转与上反是 VLM 气动变量，作用在 segment 级，
必须逐段核验。本脚本把判据扩展到段级字段。
"""
import os, sys, io, json, math, argparse, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = r'D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py'
WORK = r'D:/RCAIDE/research/boeing737_official/run/VnV/Vehicles'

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

WING_METRICS = ['S_ref', 'AR', 'c_mac', 'c_mgc', 'c_tip', 'taper', 'S_wetted', 'S_front',
                'b_total', 'ac_x', 'ac_z', 'LEMAC', 'sweep_qc_eff_deg', 'sweep_le_eff_deg',
                't_c_area_w', 'max_fuel_volume']
SEG_METRICS = ['twist_deg', 'dihedral_deg', 'pct_span', 'root_chord_pct', 'sweep_qc_deg',
               'sweep_le_deg', 'tc', 'area_ref', 'area_wetted']


def load_ns():
    src = io.open(SRC, encoding='utf-8').read()
    prefix = src[:src.index('# BLOCK 19')]
    ns = {'__file__': SRC, '__name__': '__main__'}
    exec(compile(prefix, SRC, 'exec'), ns)
    return ns


def apply_x(w, x):
    rc = x['x1']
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
    s['root'].thickness_to_chord       = x['x13']
    s['yehudi'].thickness_to_chord     = x['x13']
    s['section_2'].thickness_to_chord  = x['x14']
    s['tip'].thickness_to_chord        = x['x14']


def snapshot(ns, x):
    veh = ns['vehicle_setup']()
    cfgs = ns['configs_setup'](veh)
    an = ns['analyses_setup'](cfgs)
    a = an['cruise']
    w = a.vehicle.wings['main_wing']
    apply_x(w, x)
    from RCAIDE.Library.Mission.Common.Pre_Process.geometry import geometry_preprocess_routine
    geometry_preprocess_routine(a)
    w = a.vehicle.wings['main_wing']
    snap = {k: float(v) for k, v in {
        'S_ref': w.areas.reference, 'AR': w.aspect_ratio,
        'c_mac': w.chords.mean_aerodynamic,
        'c_mgc': getattr(w.chords, 'mean_geometric', 0.0) or 0.0,
        'c_tip': w.chords.tip, 'taper': w.taper,
        'S_wetted': w.areas.wetted,
        'S_front': getattr(w.areas, 'front_projected', 0.0) or 0.0,
        'b_total': w.spans.total,
        'ac_x': w.aerodynamic_center[0], 'ac_z': w.aerodynamic_center[2],
        'LEMAC': getattr(w, 'LEMAC', float('nan')),
        'sweep_qc_eff_deg': math.degrees(w.sweeps.quarter_chord),
        'sweep_le_eff_deg': math.degrees(w.sweeps.leading_edge) if w.sweeps.leading_edge is not None else float('nan'),
        't_c_area_w': w.thickness_to_chord,
        'max_fuel_volume': float(getattr(a.vehicle.volume_properties, 'max_fuel', float('nan'))),
    }.items()}
    snap['segments'] = {}
    for tag, sg in w.segments.items():
        snap['segments'][tag] = {
            'twist_deg': float(math.degrees(sg.twist)),
            'dihedral_deg': float(math.degrees(sg.dihedral_outboard)),
            'pct_span': float(sg.percent_span_location),
            'root_chord_pct': float(sg.root_chord_percent),
            'sweep_qc_deg': float(math.degrees(sg.sweeps.quarter_chord)) if sg.sweeps.quarter_chord is not None else float('nan'),
            'sweep_le_deg': float(math.degrees(sg.sweeps.leading_edge)) if getattr(sg.sweeps, 'leading_edge', None) is not None else float('nan'),
            'tc': float(sg.thickness_to_chord),
            'area_ref': float(getattr(sg.areas, 'reference', 0.0) or 0.0),
            'area_wetted': float(getattr(sg.areas, 'wetted', 0.0) or 0.0),
        }
    return snap


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(HERE, '..', 'results', 'g0b_bindings.json'))
    ap.add_argument('--frac', type=float, default=0.10)
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    os.chdir(WORK)
    ns = load_ns()

    LOG = []
    def log(*t):
        s = ' '.join(str(i) for i in t); LOG.append(s); print(s, flush=True)

    x0 = {n: b for n, _, b, _, _ in VARS}
    log('===== G0b 段级字段复核 =====')
    g0 = snapshot(ns, x0)
    log('x0: S=%.6f AR=%.6f MAC=%.6f wetted=%.6f b_total=%.6f maxfuel_vol=%.6e' % (
        g0['S_ref'], g0['AR'], g0['c_mac'], g0['S_wetted'], g0['b_total'], g0['max_fuel_volume']))
    for tag, s in g0['segments'].items():
        log('   %-10s twist=%+9.5f dih=%+8.4f pct=%.5f rc%%=%.5f swqc=%+9.4f swle=%+9.4f tc=%.5f' % (
            tag, s['twist_deg'], s['dihedral_deg'], s['pct_span'], s['root_chord_pct'],
            s['sweep_qc_deg'], s['sweep_le_deg'], s['tc']))

    res = {'x0': g0, 'vars': {}}
    log('\n===== 逐变量（翼级 + 段级）=====')
    for name, unit, base, lo, hi in VARS:
        d = (hi - lo) * a.frac
        ent = {'unit': unit, 'base': base, 'lo': lo, 'hi': hi, 'delta': d}
        snaps = {}
        for sgn, xv in (('+', base + d), ('-', base - d)):
            xx = dict(x0); xx[name] = xv
            try:
                snaps[sgn] = snapshot(ns, xx)
            except Exception:
                snaps[sgn] = {'error': traceback.format_exc()[-800:]}
        sp, sm = snaps.get('+'), snaps.get('-')
        if sp and sm and 'error' not in sp and 'error' not in sm:
            wing_sens, seg_sens, eff = {}, {}, []
            for k in WING_METRICS:
                vp, vm, v0 = sp.get(k), sm.get(k), g0.get(k)
                if all(isinstance(v, float) and v == v for v in (vp, vm, v0)):
                    ch = abs(vp - vm)
                    rel = ch / abs(v0) if v0 else ch
                    wing_sens[k] = {'plus': vp, 'minus': vm, 'base': v0, 'abs_change': ch, 'rel': rel}
                    if rel > 1e-7:
                        eff.append('wing.' + k)
            for tag in g0['segments']:
                for k in SEG_METRICS:
                    vp = sp['segments'][tag].get(k); vm = sm['segments'][tag].get(k); v0 = g0['segments'][tag].get(k)
                    if all(isinstance(v, float) and v == v for v in (vp, vm, v0)):
                        ch = abs(vp - vm)
                        rel = ch / abs(v0) if v0 else ch
                        if rel > 1e-7:
                            seg_sens.setdefault(tag, {})[k] = {'plus': vp, 'minus': vm, 'base': v0, 'abs_change': ch, 'rel': rel}
                            eff.append('%s.%s' % (tag, k))
            ent.update({'wing_sens': wing_sens, 'seg_sens': seg_sens,
                        'effective_channels': eff, 'effective': len(eff) > 0})
        ent['snaps'] = snaps
        res['vars'][name] = ent
        if ent.get('effective'):
            log('%-4s %-26s 生效通道 %d 个' % (name, unit, len(ent['effective_channels'])))
            for c in ent['effective_channels'][:8]:
                log('        %s' % c)
            if len(ent['effective_channels']) > 8:
                log('        ... 共 %d' % len(ent['effective_channels']))
        elif 'error' in str(ent.get('snaps')):
            log('%-4s %-26s **运行失败**' % (name, unit))
        else:
            log('%-4s %-26s **无任何生效通道（哑变量）**' % (name, unit))

    # 汇总
    log('\n===== 子空间有效性 =====')
    subspaces = {}
    for gname, n in [('G8', 8), ('G10', 10), ('G12', 12), ('G14', 14)]:
        vs = ['x%d' % i for i in range(1, n + 1)]
        eff = [v for v in vs if res['vars'].get(v, {}).get('effective')]
        dead = [v for v in vs if not res['vars'].get(v, {}).get('effective')]
        subspaces[gname] = {'d': n, 'vars': vs, 'effective': eff, 'dead': dead}
        log('  %-4s d=%2d 有效=%2d 哑=%2d  %s' % (gname, n, len(eff), len(dead), '哑变量:' + ','.join(dead) if dead else ''))
    res['subspaces'] = subspaces
    io.open(out, 'w', encoding='utf-8').write(json.dumps(res, ensure_ascii=False, indent=1))
    io.open(out.replace('.json', '.log'), 'w', encoding='utf-8').write('\n'.join(LOG) + '\n')
    log('\n[OK] %s' % out)


if __name__ == '__main__':
    main()
