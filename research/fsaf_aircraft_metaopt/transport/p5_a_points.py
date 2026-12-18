"""P5 A-line analysis: point-level recheck documents for three re-run cases.

Reads runs/p5_a_* only and writes validation/p5_a_points_*.json.
No frozen model file is modified.
"""
import json, math
from pathlib import Path
import numpy as np

ROOT = Path('D:/RCAIDE/research/fsaf_aircraft_metaopt/transport')
RUNS, VAL = ROOT/'runs', ROOT/'validation'
G = 9.80665
TAGS = ['climb_1','climb_2','climb_3','cruise','descent_1','descent_2','descent_3']
CASES = [('p5_a_s407_x093','S4_07','X093'),
         ('p5_a_s407_x022','S4_07','X022'),
         ('p5_a_s406_x022','S4_06','X022')]


def rd(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))


def augment(pts, static_total):
    """Add derived per-point quantities without changing the raw probe values."""
    out = []
    for tag in TAGS:
        seg = [p for p in pts if p['tag'] == tag]
        alt = np.array([p['alt_m'] for p in seg], float)
        tim = np.array([p['time_s'] for p in seg], float)
        tas = np.array([p['tas_ms'] for p in seg], float)
        rc = np.gradient(alt, tim)
        for i, p in enumerate(seg):
            q = dict(p)
            fpe = p['full_per_engine_N']
            ft = float(sum(fpe)) if all(v is not None for v in fpe) else None
            m = p['mass_kg']; a = p['tas_rate_ms2']; drag = p['drag_N']; req = p['required_body_x_N']
            gam = math.asin(max(-1.0, min(1.0, rc[i] / tas[i])))
            q['climb_rate_ms'] = float(rc[i])
            q['climb_gradient'] = float(rc[i] / tas[i])
            q['gamma_deg'] = math.degrees(gam)
            q['lift_N'] = float(m * G * math.cos(gam))
            q['ld_ratio'] = float(q['lift_N'] / drag)
            q['required_per_engine_N'] = float(req / 2.0)
            q['full_total_N'] = ft
            q['margin_per_engine_N'] = float(p['margin_N'] / 2.0)
            q['thrust_balance_residual_N'] = float(req - drag - m * a - m * G * rc[i] / tas[i])
            q['thrust_lapse_ratio'] = (ft / static_total) if (ft is not None and static_total) else None
            out.append(q)
    return out


def seg_summary(aug, seg_km):
    out = []
    for tag in TAGS:
        seg = [p for p in aug if p['tag'] == tag]
        j = max(range(len(seg)), key=lambda i: seg[i]['throttle'])
        jm = min(range(len(seg)), key=lambda i: seg[i]['margin_N'])
        out.append({
            'tag': tag, 'n': len(seg), 'distance_km': float(seg_km[len(out)]),
            'time_start_s': seg[0]['time_s'], 'time_end_s': seg[-1]['time_s'],
            'duration_s': float(seg[-1]['time_s'] - seg[0]['time_s']),
            'alt_start_m': seg[0]['alt_m'], 'alt_end_m': seg[-1]['alt_m'],
            'tas_start_ms': seg[0]['tas_ms'], 'tas_end_ms': seg[-1]['tas_ms'],
            'mach_start': seg[0]['mach'], 'mach_end': seg[-1]['mach'],
            'mass_start_kg': seg[0]['mass_kg'], 'mass_end_kg': seg[-1]['mass_kg'],
            'burn_kg': float(seg[0]['mass_kg'] - seg[-1]['mass_kg']),
            'throttle_min': min(p['throttle'] for p in seg),
            'throttle_max': seg[j]['throttle'], 'i_at_throttle_max': seg[j]['i'],
            'required_N_max': max(p['required_body_x_N'] for p in seg),
            'full_total_N_min': min(p['full_total_N'] for p in seg if p['full_total_N'] is not None),
            'margin_N_min': seg[jm]['margin_N'], 'i_at_margin_min': seg[jm]['i'],
            'climb_rate_ms_start': seg[0]['climb_rate_ms'], 'climb_rate_ms_end': seg[-1]['climb_rate_ms'],
            'climb_gradient_start': seg[0]['climb_gradient'], 'climb_gradient_end': seg[-1]['climb_gradient'],
            'tas_rate_ms2_start': seg[0]['tas_rate_ms2'], 'tas_rate_ms2_end': seg[-1]['tas_rate_ms2'],
            'ld_ratio_start': seg[0]['ld_ratio'], 'ld_ratio_end': seg[-1]['ld_ratio'],
            'ld_ratio_min': min(p['ld_ratio'] for p in seg), 'ld_ratio_max': max(p['ld_ratio'] for p in seg),
            'drag_N_start': seg[0]['drag_N'], 'drag_N_end': seg[-1]['drag_N'],
        })
    return out


def checks(aug, rec, last, segsum):
    pts = aug
    segs = [p['tag'] for p in pts]
    counts = {t: sum(1 for x in pts if x['tag'] == t) for t in TAGS}
    req = np.array([p['required_body_x_N'] for p in pts], float)
    full = np.array([p['full_total_N'] for p in pts], float)
    thr = np.array([p['throttle'] for p in pts], float)
    marg = np.array([p['margin_N'] for p in pts], float)
    fin = [p for p in pts if p['full_per_engine_N'] is not None]
    max_sym = max(abs(p['full_per_engine_N'][0] - p['full_per_engine_N'][1]) for p in fin) if fin else None
    same = np.array([abs(p['full_per_engine_N'][0] - p['full_per_engine_N'][1]) for p in fin])
    thr_from = req / full
    resid = np.array([p['thrust_balance_residual_N'] for p in pts], float)
    dur = [s['duration_s'] for s in segsum]
    return {
        'n_points': len(pts), 'per_segment': counts,
        'all_segments_16': all(v == 16 for v in counts.values()),
        'time_nondecreasing': bool(np.all(np.diff([p['time_s'] for p in pts]) >= 0)),
        'mass_nonincreasing': bool(np.all(np.diff([p['mass_kg'] for p in pts]) <= 0)),
        'duplicate_boundary_points': int(sum(1 for i in range(len(pts)-1) if pts[i]['time_s'] == pts[i+1]['time_s'])),
        'engine_symmetry_max_abs_N': float(same.max()) if len(same) else None,
        'throttle_equals_required_over_full_max_abs_err': float(np.max(np.abs(thrash if False else thr - thr_from))),
        'margin_equals_full_minus_required_max_abs_err_N': float(np.max(np.abs(marg - (full - req)))),
        'thrust_balance_residual_max_abs_N': float(np.max(np.abs(resid))),
        'thrust_balance_residual_max_rel': float(np.max(np.abs(resid) / req)),
        'thrust_balance_residual_by_segment_N': {t: float(np.max(np.abs(resid[[i for i,x in enumerate(pts) if x['tag']==t]]))) for t in TAGS},
        'sum_segment_km': float(sum(s['distance_km'] for s in segsum)),
        'record_actual_km': last['actual_km'],
        'cruise_segment_km': segsum[3]['distance_km'],
        'task_cruise_range_km': rec['task']['cruise_range_km'],
        'peak_matches_record': bool(abs(max(p['throttle'] for p in pts) - last['throttle_max']) < 1e-12),
        'fuel_residual_kg': last['reserve_margin_kg'],
        'fuel_residual_tolerance_kg': max(5.0, 0.001 * last['burn_kg']),
    }


def main():
    for run, task_id, design_id in CASES:
        d = rd(RUNS / run / 'summary.json')
        hist = rd(RUNS / run / 'points.json')
        rec = d['record']
        last = rec['history'][-1]
        des = last['design']
        x = rec['x']; task = rec['task']
        static_total = des['static_N']
        aug = augment(hist[-1], static_total)
        segsum = seg_summary(aug, last['segment_km'])
        iters = []
        for k, h in enumerate(rec['history']):
            pk = d['peaks'][k]
            iters.append({
                'iteration': h['iteration'], 'fuel_target_kg': h['fuel_target_kg'],
                'burn_kg': h['burn_kg'], 'reserve_kg': h['reserve_kg'],
                'reserve_margin_kg': h['reserve_margin_kg'], 'residual_tolerance_kg': max(5.0, 0.001*h['burn_kg']),
                'throttle_max': h['throttle_max'], 'throttle_min': h['throttle_min'],
                'takeoff_mass_kg': h['design']['mass_kg'], 'oew_kg': h['design']['oew_kg'],
                'tank_margin_kg': h['tank_margin_kg'], 'stall_ratio': h['stall_ratio'],
                'peak_tag': pk['tag'], 'peak_i': pk['i'], 'peak_throttle': pk['throttle'],
                'peak_margin_N': pk['margin_N'], 'peak_required_N': pk['required_body_x_N'],
                'peak_full_total_N': float(sum(pk['full_per_engine_N'])) if pk['full_per_engine_N'] else None,
                'peak_mass_kg': pk['mass_kg'], 'peak_drag_N': pk['drag_N'],
            })
        doc = {
            'schema': 'p5-a-points-v1',
            'scope': 'P5 A-line point-level recheck; frozen model transport-tutorial-v0.3; frozen mission tuple/profile; no model edit',
            'generated': '2026-12-18',
            'task_id': task_id, 'design_id': design_id,
            'model_version': rec['model_version'], 'request_id': rec['request_id'],
            'outcome': rec['outcome'], 'feasible': rec['feasible'],
            'failure_codes': rec['failure_codes'], 'termination': rec['termination'],
            'wall_s': rec['wall_s'], 'n_mission_calls': rec['n_mission_calls'], 'vlm_calls': rec['vlm_calls'],
            'task': task, 'design': x,
            'aircraft': {
                'takeoff_mass_kg': des['mass_kg'], 'oew_kg': des['oew_kg'],
                'payload_kg': task['payload_kg'], 'fuel_target_kg': h['fuel_target_kg'],
                'area_m2': des['area_m2'], 'span_m': des['span_m'], 'mac_m': des['mac_m'],
                'fuselage_m': des['fuselage_m'], 'diameter_m': des['diameter_m'],
                'htail_m2': des['htail_m2'], 'vtail_m2': des['vtail_m2'],
                'static_thrust_total_N': static_total, 'static_thrust_per_engine_N': des['engine_N'],
                'mtow_limit_kg': last.get('mtow_limit_kg'), 'mzfw_limit_kg': last.get('mzfw_limit_kg'),
                'mtow_margin_kg': last.get('mtow_margin_kg'), 'mzfw_margin_kg': last.get('mzfw_margin_kg'),
                'zfw_kg': last.get('zfw_kg'), 'tank_capacity_kg': last['capacity_kg'],
                'tank_margin_kg': last['tank_margin_kg'], 'stall_ratio': last['stall_ratio'],
                'min_thrust_N': last['min_thrust_N'],
            },
            'fuel_closure': {
                'accepted_iteration': len(rec['history']),
                'accepted_residual_kg': last['reserve_margin_kg'],
                'residual_tolerance_kg': max(5.0, 0.001*last['burn_kg']),
                'iterations': iters,
            },
            'segment_summary': segsum,
            'points': aug,
            'checks': checks(aug, rec, last, segsum),
        }
        out = VAL / ('p5_a_points_%s_%s.json' % (task_id.lower(), design_id.lower()))
        out.write_text(json.dumps(doc, indent=1, allow_nan=False) + '\n', encoding='utf-8')
        print('wrote', out.name, 'npoints', len(aug), 'thr', last['throttle_max'], 'feasible', rec['feasible'])
        print(' checks:', json.dumps(doc['checks'])[:800])


if __name__ == '__main__':
    main()