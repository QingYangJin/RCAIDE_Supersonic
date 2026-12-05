# -*- coding: utf-8 -*-
"""B2：从已 pickle 的官方 results 提取 Landing 逐点诊断（不再重跑 mission）。"""
import os, json
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
import pickle
r = pickle.load(open(os.path.join(HERE, 'official_results.pkl'), 'rb'))
segs = list(r.segments)
out = {'n_segments': len(segs), 'segments': []}
for seg in segs:
    c = seg.conditions
    ine = c['frames']['inertial']
    fs = c['freestream']; w = c['weights']['vehicle']; en = c['energy']
    def flat(d, k):
        try:
            if k not in d: return None
            return np.asarray(d[k], dtype=float).ravel().tolist()
        except Exception:
            return None
    rec = {
        'tag': str(seg.tag),
        'time': flat(ine, 'time'),
        'vx': None, 'vz': None, 'vy': None,
        'ax': None,
        'Fx': None, 'Fz': None,
        'mass': flat(w, 'mass'),
        'mass_rate': flat(w, 'mass_rate'),
        'altitude': flat(fs, 'altitude'),
        'tas': flat(fs, 'velocity'),
        'mach': flat(fs, 'mach_number'),
        'range_km': flat(ine, 'aircraft_range'),
        'friction': flat(c['ground'], 'friction_coefficient') if 'ground' in c else None,
        'ground_force': flat(ine, 'ground_force_vector'),
        'climb_rate': flat(ine, 'climb_rate'),
    }
    try:
        vv = np.asarray(ine['velocity_vector'], dtype=float).reshape(-1, 3)
        rec['vx'] = vv[:, 0].tolist(); rec['vy'] = vv[:, 1].tolist(); rec['vz'] = vv[:, 2].tolist()
    except Exception: pass
    try:
        aa = np.asarray(ine['acceleration_vector'], dtype=float).reshape(-1, 3)
        rec['ax'] = aa[:, 0].tolist()
    except Exception: pass
    try:
        ff = np.asarray(ine['total_force_vector'], dtype=float).reshape(-1, 3)
        rec['Fx'] = ff[:, 0].tolist(); rec['Fz'] = ff[:, 2].tolist()
    except Exception: pass
    for k, dd in (('throttle', en), ('thrust_force_vector', en), ('fuel_consumption', en),
                  ('cumulative_fuel_consumption', en), ('power', en)):
        rec[k] = flat(dd, k)
    # unknowns / residuals
    try:
        rec['un_ground_velocity'] = np.asarray(seg.state.unknowns['ground_velocity'], dtype=float).ravel().tolist()
    except Exception: rec['un_ground_velocity'] = None
    try:
        rec['un_elapsed_time'] = np.asarray(seg.state.unknowns['elapsed_time'], dtype=float).ravel().tolist()
    except Exception: rec['un_elapsed_time'] = None
    try:
        rr = seg.state.residuals
        rec['res_force_x'] = np.asarray(rr['force_x'], dtype=float).ravel().tolist()
    except Exception: rec['res_force_x'] = None
    try:
        rec['res_final_velocity_error'] = np.asarray(seg.state.residuals['final_velocity_error'], dtype=float).ravel().tolist()
    except Exception: rec['res_final_velocity_error'] = None
    out['segments'].append(rec)
json.dump(out, open(os.path.join(HERE, 'b2_allseg_diag.json'), 'w'), indent=1)
print('saved b2_allseg_diag.json; segments', len(out['segments']))

L = out['segments'][-1]
print('Landing: n', len(L['time']), 'un_elapsed', L.get('un_elapsed_time'), 'res_fve', L.get('res_final_velocity_error'))
print('vx', [round(x, 3) for x in (L['vx'] or [])])
print('ground_velocity unk', [round(x, 3) for x in (L['un_ground_velocity'] or [])])
print('friction', L['friction'])
