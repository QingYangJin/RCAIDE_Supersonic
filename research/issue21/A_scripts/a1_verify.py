# -*- coding: utf-8 -*-
"""A1: verify the specified-weight path actually takes effect at every layer.

Output: out/a1_verify.json
"""
import os, sys, json, time, importlib
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import a2_mission as M

OUT = os.path.join(HERE, 'out', 'a1_verify.json')


def tank_info(a):
    net = a.vehicle.networks['fuel']
    lines = list(net.fuel_lines.values())
    fl = lines[0]
    tanks = list(fl.fuel_tanks.values())
    info = []
    for tk in tanks:
        nv = float(tk.volume_properties.net_volume)
        dens = float(tk.fuel.density) if (tk.fuel is not None and getattr(tk.fuel, 'density', None) is not None) else 0.0
        mass = float(tk.fuel.mass_properties.mass)
        geo = [float(tk.lengths.external), float(tk.widths.external), float(tk.heights.external)]
        info.append({'tag': getattr(tk, 'tag', '?'), 'net_volume': nv, 'density': dens,
                     'mass': mass, 'derived_capacity_kg': nv * dens,
                     'geom_lwh_external': geo, 'wall_thickness': float(tk.wall_thickness),
                     'has_internal_volume_attr': hasattr(tk, 'internal_volume'),
                     'internal_volume_used_by_any_method': False})
    return {'n_fuel_lines': len(lines), 'n_tanks': len(tanks), 'tanks': info}


def prop_info(a):
    net = a.vehicle.networks['fuel']
    out = []
    for pn, pr in net.propulsors.items():
        d = {'tag': pn}
        try:
            d['fuel_line'] = getattr(pr, 'fuel_line', None).tag if getattr(pr, 'fuel_line', None) is not None else None
        except Exception:
            d['fuel_line'] = None
        for attr in ('reverse_thrust', 'thrust_sizing_factor'):
            if hasattr(pr, attr):
                d[attr] = bool(getattr(pr, attr)) if attr == 'reverse_thrust' else float(getattr(pr, attr))
        out.append(d)
    return out


def snap(a):
    mp = a.vehicle.mass_properties
    st = a.weights.settings
    d = {
        'settings': {
            'overwrite_operating_empty_weight': bool(st.overwrite_operating_empty_weight),
            'run_weights_analysis': bool(st.run_weights_analysis),
            'update_fuel_mass': bool(st.update_fuel_mass),
            'update_max_fuel_mass': bool(st.update_max_fuel_mass),
            'iterate_mtow': bool(getattr(st, 'iterate_mtow', False)),
        },
        'mass': {k: (None if getattr(mp, k, None) is None else float(getattr(mp, k)))
                 for k in ('operating_empty', 'payload', 'max_payload', 'fuel', 'max_fuel',
                           'takeoff', 'max_takeoff', 'max_zero_fuel')},
        'tank': tank_info(a),
        'propulsors': prop_info(a),
    }
    return d


def main():
    t0 = time.time()
    ns = M.build_vehicle()
    import RCAIDE
    veh = ns['vehicle_setup']()
    cfgs = ns['configs_setup'](veh)
    an = ns['analyses_setup'](cfgs)
    print('[A1] built in %.1fs' % (time.time() - t0), flush=True)
    tags = list(an.keys())
    print('[A1] analyses keys =', tags, flush=True)
    before = {t: snap(an[t]) for t in tags}
    veh_before = {'oew': float(veh.mass_properties.operating_empty),
                  'fuel': float(veh.mass_properties.fuel),
                  'payload': float(veh.mass_properties.payload),
                  'takeoff': None if veh.mass_properties.takeoff is None else float(veh.mass_properties.takeoff)}
    m_start = M.fix_mass_chain(an)
    print('[A1] fix_mass_chain -> m_start=%.3f' % m_start, flush=True)
    after = {t: snap(an[t]) for t in tags}
    # identity check: mission actually uses analysis.vehicle, not the vehicle_setup object
    ident = {'veh_is_base_cfg': bool(veh is cfgs['base']),
             'analysis_vehicle_is_cfg': bool(an['cruise'].vehicle is cfgs['cruise'])}
    # cross checks
    chk = []
    def add(name, val, ok, note=''):
        chk.append({'name': name, 'value': val, 'ok': bool(ok), 'note': note})
    mp = an['cruise'].vehicle.mass_properties
    add('sum_components_eq_takeoff', mp.operating_empty + mp.payload + mp.fuel, abs(mp.operating_empty + mp.payload + mp.fuel - mp.takeoff) < 1e-6, 'OEW+payload+fuel vs takeoff')
    add('takeoff_eq_spec', mp.takeoff, abs(mp.takeoff - m_start) < 1e-6, 'vs frozen contract')
    add('mzfw_le_takeoff', mp.max_zero_fuel, mp.max_zero_fuel <= mp.takeoff + 1e-6, 'MZFW <= takeoff')
    add('oew_plus_maxfuel_le_mtow', mp.operating_empty + mp.max_fuel, mp.operating_empty + mp.max_fuel <= mp.max_takeoff + 1e-6, 'OEW+max_fuel <= MTOW')
    add('fuel_le_max_fuel', mp.fuel, mp.fuel <= mp.max_fuel + 1e-6, 'start fuel <= capacity')
    tk0 = after['cruise']['tank']['tanks'][0]
    add('tank_capacity_ge_fuel', tk0['derived_capacity_kg'], tk0['derived_capacity_kg'] >= mp.fuel - 1e-6, 'net_volume*density >= fuel')
    add('tank_mass_eq_fuel', tk0['mass'], abs(tk0['mass'] - mp.fuel) < 1e-6, 'tank fuel mass == vehicle fuel')
    add('fuel_positive', mp.fuel, mp.fuel >= 0.0, 'no negative fuel')
    # residual fuel at end of A2 case
    res = None
    # 优先用最终油箱几何下的 A2 复跑结果（v2），退回 v1
    p2 = os.path.join(HERE, 'out', 'a2_results_v2.json')
    if not os.path.exists(p2):
        p2 = os.path.join(HERE, 'out', 'a2_results.json')
    res_src = os.path.basename(p2) if os.path.exists(p2) else None
    if os.path.exists(p2):
        d2 = json.load(open(p2, encoding='utf-8'))
        fuel_used = d2['summary']['fuel_total_kg']
        res = {'source': res_src, 'fuel_used_kg': fuel_used, 'fuel_end_kg': mp.fuel - fuel_used,
               'end_fuel_nonneg': (mp.fuel - fuel_used) >= 0.0,
               'end_fuel_within_capacity': (mp.fuel - fuel_used) <= mp.max_fuel}
        add('end_fuel_nonneg', res['fuel_end_kg'], res['end_fuel_nonneg'], 'fuel_start - fuel_used')
    out = {'m_start': m_start, 'tags': tags, 'veh_before': veh_before, 'before': before,
           'after': after, 'identity': ident, 'checks': chk,
           'verdict': 'OK' if all(c['ok'] for c in chk) else 'FAIL', 'a2_refuel': res,
           'wall_s': round(time.time() - t0, 2)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('[A1] verdict =', out['verdict'], 'checks =', len(chk), flush=True)
    for c in chk:
        print('  %-30s %-14s ok=%s %s' % (c['name'], str(c['value'])[:14], c['ok'], c['note']), flush=True)
    print('[A1] wrote', OUT, '%.1fs' % (time.time() - t0), flush=True)


if __name__ == '__main__':
    main()