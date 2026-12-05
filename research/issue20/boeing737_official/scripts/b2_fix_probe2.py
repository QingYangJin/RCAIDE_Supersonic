# -*- coding: utf-8 -*-
"""B2 修复探测2：Network.reverse_thrust 实际取值 + 各 config 网络副本状态"""
import os, json
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)

v = ns['vehicle_setup']()
c = ns['configs_setup'](v)
print('=== config.networks.fuel.reverse_thrust ===')
for tag in c.keys():
    cfg = c[tag]
    nw = getattr(cfg, 'networks', None)
    if nw is None:
        print('  %-20s networks=None' % tag); continue
    fuel = nw['fuel'] if hasattr(nw,'keys') and 'fuel' in nw else getattr(nw,'fuel',None)
    rt = getattr(fuel, 'reverse_thrust', 'NA') if fuel is not None else 'NA'
    print('  %-20s fuel.reverse_thrust = %s ; networks keys=%s' % (tag, rt, list(nw.keys()) if hasattr(nw,'keys') else type(nw)))
print()
print('=== vehicle.networks.fuel.reverse_thrust =', getattr(v.networks['fuel'],'reverse_thrust','NA'))
print()
print('=== 逐 config 的 control surface / gear 状态 ===')
for tag in c.keys():
    cfg = c[tag]
    w = getattr(cfg,'wings',None)
    info = {'tag': tag}
    if w is not None and hasattr(w,'main_wing'):
        mw = w.main_wing
        cs = getattr(mw,'control_surfaces',None)
        if cs is not None:
            for nm in cs.keys():
                s = cs[nm]
                try:
                    info[nm] = float(np.squeeze(s.deflection))
                except Exception:
                    info[nm] = 'NA'
    u = getattr(cfg,'landing_gear',None)
    if u is not None and hasattr(u,'main_gear'):
        info['main_gear_down'] = str(getattr(u.main_gear,'gear_system_type','NA'))
    print(' ', info)
