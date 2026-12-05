# -*- coding: utf-8 -*-
"""B2 Landing 单段修复对照实验 v2（容器用 delattr；钳位补丁挂在 segment.process.iterate 上）"""
import os, json, pickle, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, 'Boeing_737_800_official.py'), encoding='utf-8').read()
cut = src.index('# BLOCK 19')
ns = {'__file__': os.path.join(HERE, 'Boeing_737_800_official.py'), '__name__': 'b737off'}
exec(compile(src[:cut], 'b737_head', 'exec'), ns)

res_full = pickle.load(open(os.path.join(HERE, 'official_results.pkl'), 'rb'))
segs_full = list(res_full.segments)
descent5 = segs_full[-2]
m_prev = float(np.squeeze(descent5.state.conditions.weights.vehicle.mass[-1, 0]))
t_prev = float(np.squeeze(descent5.state.conditions.frames.inertial.time[-1, 0]))
print('descent_5 末: mass=%.3f t=%.3f' % (m_prev, t_prev), flush=True)

def build_landing_only():
    v = ns['vehicle_setup'](); c = ns['configs_setup'](v)
    a = ns['analyses_setup'](c); mm = ns['mission_setup'](a)
    mm = ns['missions_setup'](mm)
    bm = mm.base_mission
    keys = list(bm.segments.keys())
    for k in keys[:-1]:
        delattr(bm.segments, k)
    land = list(bm.segments)[0]
    return bm, land

def summarize(land):
    cond = land.state.conditions
    t = np.array(cond.frames.inertial.time).ravel()
    vv = np.array(cond.frames.inertial.velocity_vector)
    vx = vv[:, 0]
    mass = np.array(cond.weights.vehicle.mass).ravel()
    try:
        gz = np.array(cond.frames.inertial.ground_force_vector)[:, 2]
        gx = np.array(cond.frames.inertial.ground_force_vector)[:, 0]
    except Exception:
        gz = gx = None
    try:
        tfv = np.array(cond.frames.inertial.total_force_vector)[:, 0]
    except Exception:
        tfv = None
    try:
        thr = np.array(cond.frames.inertial.force_vector)[:, 0]
    except Exception:
        thr = None
    d = {'t0': float(t[0]), 'dt': float(t[-1] - t[0]),
         'v0': float(vx[0]), 'v1': float(vx[-1]),
         'vmin': float(vx.min()), 'vmax': float(vx.max()),
         'n_reversals': int(np.sum(np.diff(np.sign(np.diff(vx))) != 0)),
         'mass0': float(mass[0]), 'mass1': float(mass[-1]),
         'fuel_kg': float(mass[0] - mass[-1]),
         'vx': [round(float(x), 4) for x in vx],
         't_rel': [round(float(x) - float(t[0]), 3) for x in t]}
    if gz is not None:
        d['ground_z'] = [round(float(x), 1) for x in gz]
        d['ground_x'] = [round(float(x), 1) for x in gx]
        d['n_neg_N'] = int(np.sum(gz < 0))
    if tfv is not None:
        d['total_fx'] = [round(float(x), 1) for x in tfv]
    if thr is not None:
        d['thrust_x'] = [round(float(x), 1) for x in thr]
    try:
        d['elapsed_unknown'] = float(np.squeeze(land.state.unknowns.elapsed_time))
    except Exception:
        d['elapsed_unknown'] = None
    return d

def run_case(label, setup=None):
    print('\n=== case:', label, flush=True)
    t0 = time.time()
    bm, land = build_landing_only()
    for s in list(bm.segments):
        st = s.analyses.weights.settings
        st.overwrite_operating_empty_weight = False
        st.update_fuel_mass = False
        st.update_max_fuel_mass = False
        st.run_weights_analysis = False
        st.print_weight_analysis_report = False
    mp = land.analyses.vehicle.mass_properties
    mp.operating_empty = m_prev - 1000.0
    mp.fuel = 1000.0
    mp.payload = 0.0
    mp.takeoff = m_prev
    info = {}
    if setup is not None:
        info = setup(land) or {}
    try:
        bm.evaluate()
    except Exception as e:
        print('  EVAL FAILED:', repr(e)[:500], flush=True)
        return {'case': label, 'error': repr(e)[:500], 'info': info}
    d = summarize(land)
    d['case'] = label
    d['wall_s'] = round(time.time() - t0, 1)
    d['info'] = info
    print('  wall=%.1f  dt=%.2f  v %.3f->%.3f (%.3f~%.3f)  rev=%d  fuel=%.1f  N<0:%s  elapsed=%s' % (
        d['wall_s'], d['dt'], d['v0'], d['v1'], d['vmin'], d['vmax'], d['n_reversals'],
        d['fuel_kg'], d.get('n_neg_N'), d.get('elapsed_unknown')), flush=True)
    return d

rows = []
rows.append(run_case('base'))

def fix_rev(land):
    land.analyses.networks.fuel.reverse_thrust = True
    try:
        land.analyses.vehicle.networks.fuel.reverse_thrust = True
    except Exception:
        pass
    return {'reverse_thrust': bool(land.analyses.networks.fuel.reverse_thrust)}
rows.append(run_case('fix_rev', fix_rev))

def fix_nclamp(land):
    from RCAIDE.Framework.Core import orientation_product
    from RCAIDE.Library.Mission.Common.Update.forces import forces
    def clamped(segment):
        conditions = segment.state.conditions
        W = conditions.frames.inertial.gravity_force_vector[:, 2, None]
        fc = conditions.ground.friction_coefficient
        T = conditions.frames.wind.transform_to_inertial
        L = orientation_product(T, conditions.frames.wind.force_vector)[:, 2, None]
        N = np.maximum(-(W + L), 0.0)
        Ff = N * fc
        conditions.frames.inertial.ground_force_vector[:, 2] = N[:, 0]
        conditions.frames.inertial.ground_force_vector[:, 0] = Ff[:, 0]
        forces(segment)
        total = conditions.frames.inertial.total_force_vector
        gnd = conditions.frames.inertial.ground_force_vector
        conditions.frames.inertial.total_force_vector[:, :] = total + gnd
    land.process.iterate.conditions.forces_ground = clamped
    return {'clamp': 'N=max(N,0)'}
rows.append(run_case('fix_nclamp', fix_nclamp))

def fix_vtd(land):
    land.velocity_start = 72.0   # 140 kt 典型接地速度
    return {'velocity_start': 72.0}
rows.append(run_case('fix_vtd', fix_vtd))

def fix_vtd_nclamp(land):
    land.velocity_start = 72.0
    fix_nclamp(land)
    return {'velocity_start': 72.0, 'clamp': 'N=max(N,0)'}
rows.append(run_case('fix_vtd_nclamp', fix_vtd_nclamp))

json.dump(rows, open(os.path.join(HERE, 'b2_landing_fix.json'), 'w'), indent=1, ensure_ascii=False)
print('\nsaved b2_landing_fix.json', flush=True)
