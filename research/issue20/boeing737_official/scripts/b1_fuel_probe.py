# -*- coding: utf-8 -*-
"""B1 探测：vehicle.networks 结构 / fuel_tank 位置 / compute_fuel_mass 行为。"""
import os, json
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)

veh = ns['vehicle_setup']()
mp = veh.mass_properties
print('=== vehicle_setup 后 mass_properties ===')
for k in ('max_takeoff','takeoff','operating_empty','payload','fuel','max_fuel','max_zero_fuel','max_payload','min_payload'):
    print('  %-18s = %r' % (k, mp.get(k, '<absent>')))

print()
print('=== vehicle.networks ===')
print('  type:', type(veh.networks).__name__, 'len:', len(veh.networks))
for i, net in enumerate(veh.networks):
    print('  [%d] tag=%s type=%s' % (i, net.tag, type(net).__name__))
    print('      keys:', list(net.keys()))
    if hasattr(net, 'fuel_lines'):
        print('      fuel_lines:', len(net.fuel_lines), [fl.tag for fl in net.fuel_lines])
        for j, fl in enumerate(net.fuel_lines):
            print('        fl[%d] keys=%s' % (j, list(fl.keys())))
            print('        fl[%d] fuel_tanks: %d' % (j, len(fl.fuel_tanks)))
            for k, ft in enumerate(fl.fuel_tanks):
                print('          tank[%d] tag=%s' % (k, ft.tag))
                print('            keys:', list(ft.keys())[:15])
                print('            volume_properties.net_volume =', ft.volume_properties.get('net_volume'))
                print('            fuel.mass_properties.mass =', ft.fuel.mass_properties.get('mass'))
                print('            fuel.density =', ft.fuel.get('density'))
    if hasattr(net, 'busses'):
        print('      busses:', len(net.busses))
        for b in net.busses:
            print('        bus tag=%s fuel_tanks=%d' % (b.tag, len(b.fuel_tanks)))
print()
print('=== vehicle.volume_properties ===')
print('  ', {k: getattr(veh.volume_properties, k) for k in list(veh.volume_properties.keys())})
