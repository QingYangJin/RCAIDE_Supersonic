# -*- coding: utf-8 -*-
"""A1 补充核查：燃料供给绑定、载荷分项字段、扰动有效性。输出 out/a1_supply.json"""
import os, sys, json, time
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import a2_mission as M

def main():
    t0 = time.time()
    ns = M.build_vehicle()
    import RCAIDE
    veh = ns['vehicle_setup']()
    cfgs = ns['configs_setup'](veh)
    an = ns['analyses_setup'](cfgs)
    M.fix_mass_chain(an)
    out = {'n_configs': len(an), 'configs': {}}
    # 1) 燃料供给链：fuel_line -> assigned_propulsors -> propulsor 存在性
    a = an['cruise']
    net = a.vehicle.networks['fuel']
    fls = []
    for fln, fl in net.fuel_lines.items():
        grp = list(getattr(fl, 'assigned_propulsors', []) or [])
        flat = [p for g in grp for p in (g if isinstance(g, (list, tuple)) else [g])]
        fls.append({'tag': fln, 'active': bool(getattr(fl, 'active', True)),
                    'assigned_propulsors': grp,
                    'resolved_propulsors': [p for p in flat if p in net.propulsors],
                    'dangling': [p for p in flat if p not in net.propulsors],
                    'n_tanks': len(getattr(fl, 'fuel_tanks', {}) or {})})
    out['fuel_lines'] = fls
    out['propulsors'] = [{'tag': pn, 'active': bool(getattr(pr, 'active', True)),
                          'has_fuel_line_attr': hasattr(pr, 'fuel_line')} for pn, pr in net.propulsors.items()]
    # 2) 载荷分项字段（Weights 分析输入）
    wa = a.weights
    flds = {}
    for k in ('aircraft_type', 'number_of_passengers', 'cargo', 'max_payload', 'max_cargo'):
        for obj, nm in ((wa, 'weights'), (getattr(a.vehicle, 'mass_properties', None), 'mp')):
            if obj is not None and hasattr(obj, k):
                flds['%s.%s' % (nm, k)] = getattr(obj, k)
    out['payload_fields'] = flds
    out['mp_after_fix'] = {k: float(getattr(a.vehicle.mass_properties, k)) for k in
                           ('operating_empty','payload','max_payload','fuel','max_fuel','takeoff','max_takeoff','max_zero_fuel')}
    # 3) 油箱几何与容量（每 config）
    for tag, aa in an.items():
        n2 = aa.vehicle.networks['fuel']
        tk0 = list(list(n2.fuel_lines.values())[0].fuel_tanks.values())[0]
        mp = aa.vehicle.mass_properties
        out['configs'][tag] = {
            'net_volume': float(tk0.volume_properties.net_volume),
            'density': float(tk0.fuel.density),
            'capacity_kg': float(tk0.volume_properties.net_volume) * float(tk0.fuel.density),
            'tank_fuel_mass': float(tk0.fuel.mass_properties.mass),
            'mp_fuel': float(mp.fuel), 'mp_max_fuel': float(mp.max_fuel),
            'mp_takeoff': float(mp.takeoff),
            'geom': [float(tk0.lengths.external), float(tk0.widths.external), float(tk0.heights.external)],
        }
    # 4) 扰动有效性：payload 与 fuel 是否分别进入 mass_properties（静态层面）
    probes = []
    for name, pl, fu in (('base', 17000.0, 15000.0), ('payload_down', 10000.0, 15000.0),
                         ('fuel_down', 17000.0, 8000.0), ('both_down', 10000.0, 8000.0)):
        mp = an['cruise'].vehicle.mass_properties
        mp.payload = pl; mp.max_payload = pl; mp.fuel = fu
        mp.takeoff = mp.operating_empty + pl + fu
        probes.append({'case': name, 'payload': pl, 'fuel': fu,
                       'm_start': float(mp.takeoff), 'zfW': float(mp.operating_empty + pl)})
    out['disturb_probe'] = probes
    out['disturb_note'] = 'takeoff 显式给定 => 质量链只由 m_start 驱动；payload 与 fuel 分项对动力学等价，仅通过 m_start 与 ZFW/容量约束起作用'
    out['wall_s'] = round(time.time() - t0, 2)
    p = os.path.join(HERE, 'out', 'a1_supply.json')
    json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1)[:4000])

if __name__ == '__main__':
    main()