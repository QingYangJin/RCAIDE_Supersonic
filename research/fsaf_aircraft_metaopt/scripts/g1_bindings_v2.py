# -*- coding: utf-8 -*-
"""G1 几何生效通道探针（g2 定义，Issue #23 第 2.1/2.2 节）。

对每个设计变量做 ±10% 范围宽度扰动，走真实 RCAIDE 几何预处理链，
统计翼级派生量 + 段级字段中发生变化的通道数。

这是 G7 逐级门禁「字段生效」与「几何重建」两项的证据来源。
不跑 mission，纯几何，快。
"""
import os, sys, io, json, math, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..'))
RES = os.path.join(ROOT, 'results')
sys.path.insert(0, HERE)
import g2_evaluator as G

WING_FIELDS = ('S_ref', 'AR', 'MAC', 'MGC', 'c_tip', 'taper', 'S_wetted', 'S_front',
               'b_total', 'ac_x', 'ac_z', 'LEMAC', 'sweep_qc_eff_deg', 'sweep_le_eff_deg',
               't_c_w')
SEG_FIELDS = ('twist_deg', 'dihedral_deg', 'pct_span', 'root_chord_pct',
              'sweep_qc_deg', 'sweep_le_deg', 'tc', 'area_ref', 'area_wetted')


def snapshot(x):
    af = G.make_airfoils(x)
    ns, an = G.build_env(x, af)
    a = an['cruise']
    w = a.vehicle.wings['main_wing']
    s = {'wing': {
        'S_ref': float(w.areas.reference), 'AR': float(w.aspect_ratio),
        'MAC': float(w.chords.mean_aerodynamic),
        'MGC': float(getattr(w.chords, 'mean_geometric', 0.0) or 0.0),
        'c_tip': float(w.chords.tip), 'taper': float(w.taper),
        'S_wetted': float(w.areas.wetted),
        'S_front': float(getattr(w.areas, 'front_projected', 0.0) or 0.0),
        'b_total': float(w.spans.total),
        'ac_x': float(w.aerodynamic_center[0]), 'ac_z': float(w.aerodynamic_center[2]),
        'LEMAC': float(getattr(w, 'LEMAC', float('nan'))),
        'sweep_qc_eff_deg': float(math.degrees(w.sweeps.quarter_chord)),
        'sweep_le_eff_deg': float(math.degrees(w.sweeps.leading_edge)) if w.sweeps.leading_edge is not None else float('nan'),
        't_c_w': float(w.thickness_to_chord),
    }, 'seg': {}}
    for tag, sg in w.segments.items():
        s['seg'][tag] = {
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
    return s


def diff(a, b, rel=1e-9):
    out = []
    for k in WING_FIELDS:
        va, vb = a['wing'].get(k), b['wing'].get(k)
        if va is None or vb is None:
            continue
        if not (math.isfinite(va) and math.isfinite(vb)):
            continue
        if abs(va - vb) > rel * max(1.0, abs(va), abs(vb)):
            out.append('wing.' + k)
    for tag in a['seg']:
        for k in SEG_FIELDS:
            va, vb = a['seg'][tag].get(k), b['seg'][tag].get(k)
            if va is None or vb is None:
                continue
            if not (math.isfinite(va) and math.isfinite(vb)):
                continue
            if abs(va - vb) > rel * max(1.0, abs(va), abs(vb)):
                out.append('%s.%s' % (tag, k))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--frac', type=float, default=0.10)
    ap.add_argument('--out', default=os.path.join(RES, 'g1_bindings_v2.json'))
    a = ap.parse_args()
    os.chdir(G.WORK)
    s0 = snapshot(G.X0)
    res = {'x0': s0, 'vars': {}}
    print('=== G1 几何生效通道探针（g2 定义）===', flush=True)
    print('x0: S=%.4f AR=%.4f MAC=%.4f wetted=%.3f b_total=%.4f' % (
        s0['wing']['S_ref'], s0['wing']['AR'], s0['wing']['MAC'],
        s0['wing']['S_wetted'], s0['wing']['b_total']), flush=True)
    for tag, sg in s0['seg'].items():
        print('   %-10s twist=%+9.5f dih=%+8.4f pct=%.5f rc%%=%.5f tc=%.5f' % (
            tag, sg['twist_deg'], sg['dihedral_deg'], sg['pct_span'],
            sg['root_chord_pct'], sg['tc']), flush=True)
    for name, unit, b0, lo, hi in G.VARS:
        d = (hi - lo) * a.frac
        sp = snapshot(dict(G.X0, **{name: b0 + d}))
        sm = snapshot(dict(G.X0, **{name: b0 - d}))
        ch = diff(sp, sm)
        wing_ch = [c for c in ch if c.startswith('wing.')]
        seg_ch = [c for c in ch if not c.startswith('wing.')]
        res['vars'][name] = {'unit': unit, 'delta': d,
                             'channels': ch, 'n_channels': len(ch),
                             'n_wing': len(wing_ch), 'n_seg': len(seg_ch),
                             'effective': len(ch) > 0}
        print('%-5s %-26s 通道 %2d（翼级 %2d / 段级 %2d） %s' % (
            name, unit, len(ch), len(wing_ch), len(seg_ch),
            '有效' if ch else '**哑变量**'), flush=True)
        for c in ch[:10]:
            print('        %s' % c, flush=True)
        if len(ch) > 10:
            print('        ... 共 %d' % len(ch), flush=True)
    io.open(a.out, 'w', encoding='utf-8').write(
        json.dumps(res, ensure_ascii=False, indent=1, default=str))
    print(chr(10) + '[OK]', a.out, flush=True)


if __name__ == '__main__':
    main()
