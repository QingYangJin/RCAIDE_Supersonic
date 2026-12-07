# -*- coding: utf-8 -*-
"""A0 probe: inspect loading path, wing segments, fuel tank volume API, atmosphere speed of sound."""
import io, os, sys, json, time
import numpy as np
import matplotlib; matplotlib.use('Agg')
HERE = r'D:/RCAIDE/research/airborne_mission'
SRC = r'D:/RCAIDE/research/boeing737_official/Boeing_737_800_official.py'
src = io.open(SRC, encoding='utf-8').read()
prefix = src[:src.index('# BLOCK 19')]
ns = {'__file__': SRC, '__name__': '__main__', '__builtins__': __builtins__}
exec(compile(prefix, SRC, 'exec'), ns)
import RCAIDE
out = {}
veh = ns['vehicle_setup']()
cfg = ns['configs_setup'](veh)
ana = ns['analyses_setup'](cfg)
out['vehicle_tag'] = veh.tag
w = veh.wings['main_wing']
out['wing_segments'] = list(w.segments.keys())
out['wing_origin'] = np.asarray(w.origin).ravel().tolist()
# fuel tank inspect
net = veh.networks['fuel_line'].fuel_lines[0] if False else None
fl = veh.networks[list(veh.networks.keys())[0]]
out['network_tag'] = fl.tag
out['fuel_lines'] = list(fl.fuel_lines.keys())
ftl = fl.fuel_lines[list(fl.fuel_lines.keys())[0]]
out['fuel_tanks'] = list(ftl.fuel_tanks.keys())
tk = ftl.fuel_tanks[list(ftl.fuel_tanks.keys())[0]]
out['tank_class'] = type(tk).__name__
out['tank_attrs'] = [a for a in dir(tk) if 'volume' in a or 'segment' in a or 'length' in a][:30]
out['tank_net_volume'] = float(getattr(tk.volume_properties,'net_volume',-1) or 0)
out['tank_lengths'] = str(getattr(tk,'lengths',None))[:200]
out['fuel_density'] = float(tk.fuel.density)
out['fuel_mass_set'] = float(tk.fuel.mass_properties.mass)
# speed of sound
out['atm'] = 'skip'
json.dump(out, open(os.path.join(HERE,'out_a0_probe.json'),'w'), indent=1, ensure_ascii=False, default=str)
print(json.dumps(out, indent=1, ensure_ascii=False, default=str)[:4000])