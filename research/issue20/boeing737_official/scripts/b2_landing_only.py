# -*- coding: utf-8 -*-
"""B2 Landing 单段对照实验：验证能否只跑 Landing 并复现病态，再逐项改单一条件。"""
import os, json, pickle
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)

res_full = pickle.load(open(os.path.join(HERE, 'official_results.pkl'), 'rb'))
segs_full = list(res_full.segments)
descent5, land_full = segs_full[-2], segs_full[-1]
m_end = float(np.squeeze(descent5.state.conditions.weights.vehicle.mass[-1, 0]))
t_end = float(np.squeeze(descent5.state.conditions.frames.inertial.time[-1, 0]))
print('prev末: mass=%.3f t=%.3f' % (m_end, t_end))

def build_landing_only():
    v = ns['vehicle_setup']()
    c = ns['configs_setup'](v)
    a = ns['analyses_setup'](c)
    m = ns['mission_setup'](a)
    m = ns['missions_setup'](m)
    bm = m.base_mission
    land = list(bm.segments)[-1]
    keys = list(bm.segments.keys())
    for k in keys[:-1]:
        delattr(bm.segments, k)
    print('  kept:', [s.tag for s in list(bm.segments)])
    return bm, land

def summarize(land):
    cond = land.state.conditions
    t = np.array(cond.frames.inertial.time).ravel()
    vx = np.array(cond.frames.inertial.velocity_vector)[:, 0]
    mass = np.array(cond.weights.vehicle.mass).ravel()
    d = {'t0': float(t[0]), 't1': float(t[-1]), 'dt': float(t[-1]-t[0]),
         'v0': float(vx[0]), 'v1': float(vx[-1]), 'vmin': float(vx.min()), 'vmax': float(vx.max()),
         'n_reversals': int(np.sum(np.diff(np.sign(np.diff(vx))) != 0)),
         'mass0': float(mass[0]), 'mass1': float(mass[-1]), 'fuel_kg': float(mass[0]-mass[-1]),
         'vx': vx.tolist(), 't': t.tolist()}
    return d

print('\n=== Landing-only base ===')
bm, land = build_landing_only()
# 固定质量：关闭 weights 覆盖与燃油重算，手动给 mass/fuel
for s in list(bm.segments):
    st = s.analyses.weights.settings
    st.overwrite_operating_empty_weight = False
    st.update_fuel_mass = False
    st.update_max_fuel_mass = False
    st.run_weights_analysis = False
    st.print_weight_analysis_report = False
mp = land.analyses.vehicle.mass_properties
mp.operating_empty = m_end - 1000.0   # 占位，稍后由 fuel 调整
mp.fuel = 1000.0
mp.payload = 0.0
mp.takeoff = m_end
print('  before: oew=%.1f fuel=%.1f takeoff=%.1f' % (float(mp.operating_empty), float(mp.fuel), float(mp.takeoff)))
import time
t0 = time.time()
bm.evaluate()
print('  wall=%.1f s' % (time.time()-t0))
d = summarize(land)
print('  dt=%.2f v %.2f->%.2f (%.2f~%.2f) rev=%d mass %.1f->%.1f' % (d['dt'],d['v0'],d['v1'],d['vmin'],d['vmax'],d['n_reversals'],d['mass0'],d['mass1']))
print('  vx=', np.round(d['vx'],2).tolist())
