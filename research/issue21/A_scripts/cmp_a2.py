# -*- coding: utf-8 -*-
import json, sys
pa, pb = sys.argv[1], sys.argv[2]
a = json.load(open(pa, encoding='utf-8'))
b = json.load(open(pb, encoding='utf-8'))
print('fuel', a['summary']['fuel_total_kg'], b['summary']['fuel_total_kg'])
print('dfuel', a['summary']['fuel_total_kg'] - b['summary']['fuel_total_kg'])
print('wall', a['summary'].get('wall_s'), b['summary'].get('wall_s'))
mx = 0.0; where=''
for sa, sb in zip(a['segments'], b['segments']):
    for k in ('t','mass','range','altitude','true_airspeed','mach','thrust','cl','cd','throttle','mass_rate'):
        d = max(abs(x-y) for x, y in zip(sa[k], sb[k]))
        if d > mx: mx = d; where = sa['tag'] + ':' + k
print('max abs diff', mx, 'at', where)