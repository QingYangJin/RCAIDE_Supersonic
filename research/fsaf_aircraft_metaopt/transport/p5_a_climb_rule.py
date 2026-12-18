"""P5 A-line climb-rule comparison: fixed 10/7/6 m/s profile vs residual-thrust rule.

Pointwise counterfactual built from the frozen v0.3 fixed-profile point data.
Writes validation/p5_a_climb_rule.json. No frozen model file is modified.
"""
import json, math
from pathlib import Path
import numpy as np

ROOT = Path('D:/RCAIDE/research/fsaf_aircraft_metaopt/transport')
VAL = ROOT/'validation'
G = 9.80665
CLIMB = ['climb_1', 'climb_2', 'climb_3']
CAP = 0.98
RCMAX = 10.0
GRADMIN = 0.024
MAX_CLIMB_TIME_S = 1800.0


def rd(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))


def case_rule(doc, cap=CAP, rcmax=RCMAX, gradmin=GRADMIN):
    pts = doc['points']
    fixed = {'climb_time_s': None, 'climb_km': None, 'total_time_s': None, 'total_km': None,
             'throttle_max': max(p['throttle'] for p in pts),
             'min_climb_gradient': None, 'climb_burn_kg': None,
             'feasible': doc['feasible'], 'failure_codes': doc['failure_codes']}
    ss = doc['segment_summary']
    fixed['climb_time_s'] = sum(s['duration_s'] for s in ss[:3])
    fixed['climb_km'] = sum(s['distance_km'] for s in ss[:3])
    fixed['total_time_s'] = pts[-1]['time_s']
    fixed['total_km'] = sum(s['distance_km'] for s in ss)
    fixed['min_climb_gradient'] = min(p['climb_gradient'] for p in pts if p['tag'] in CLIMB)
    fixed['climb_burn_kg'] = pts[0]['mass_kg'] - pts[47]['mass_kg']

    out = {'case': doc['task_id'] + '/' + doc['design_id'], 'fixed': fixed,
           'segments': {}, 'rc_ms_by_tag': {}, 'rc_reg_ms_by_tag': {},
           'floor_violations': [], 'cap_hits': 0, 'rc_max_hits': 0}
    t_new = 0.0; km_new = 0.0; fuel_new = 0.0; gradmin_obs = 1.0
    for tag in CLIMB:
        seg = [p for p in pts if p['tag'] == tag]
        h = np.array([p['alt_m'] for p in seg], float)
        tt = np.array([p['time_s'] for p in seg], float)
        v = np.array([p['tas_ms'] for p in seg], float)
        m = np.array([p['mass_kg'] for p in seg], float)
        d = np.array([p['drag_N'] for p in seg], float)
        f = np.array([p['full_total_N'] for p in seg], float)
        dvdh = (v[-1] - v[0]) / (h[-1] - h[0]) if h[-1] > h[0] else 0.0
        rc_reg = (cap * f - d) / (m * G / v + m * dvdh)
        rc_min = gradmin * v
        rc = np.minimum(rcmax, np.maximum(rc_min, rc_reg))
        theta = (d + (m * G / v + m * dvdh) * rc) / f
        out.setdefault('theta_max', 0.0)
        out['theta_max'] = max(out['theta_max'], float(theta.max()))
        for i in range(len(seg)):
            if rc_reg[i] < rc_min[i] - 1e-12:
                out['floor_violations'].append({'tag': tag, 'i': i, 'rc_reg': float(rc_reg[i]),
                                                 'rc_min': float(rc_min[i]), 'gradient': float(rc_reg[i] / v[i])})
            if abs(rc[i] - rcmax) < 1e-12: out['rc_max_hits'] += 1
            if abs(rc[i] - rc_reg[i]) < 1e-12: out['cap_hits'] += 1
        dt = np.zeros(len(seg)); dkm = 0.0
        for i in range(len(seg) - 1):
            dt[i] = 2.0 * (h[i + 1] - h[i]) / (rc[i] + rc[i + 1])
            dkm += 0.5 * (v[i] + v[i + 1]) * dt[i] / 1000.0
        dur_new = float(dt[:-1].sum())
        # approximate fuel: linear mass-flow from the fixed solution, applied to new duration
        mdot = -np.diff(m) / np.diff(tt)
        out['segments'][tag] = {'fixed_duration_s': float(tt[-1] - tt[0]), 'rule_duration_s': dur_new,
                                'fixed_km': float(doc['segment_summary'][CLIMB.index(tag)]['distance_km']), 'rule_km': float(dkm),
                                'rc_min_ms': float(rc.min()), 'rc_max_ms': float(rc.max()),
                                'gradient_min': float((rc / v).min()),
                                'rc_reg_min_ms': float(rc_reg.min()), 'rc_reg_max_ms': float(rc_reg.max()),
                                'dv_dh': float(dvdh)}
        out['rc_ms_by_tag'][tag] = [round(float(x), 6) for x in rc]
        out['rc_reg_ms_by_tag'][tag] = [round(float(x), 6) for x in rc_reg]
        t_new += dur_new; km_new += dkm; gradmin_obs = min(gradmin_obs, float((rc / v).min()))
        fuel_new += float(np.sum(mdot * dt[:-1])) if len(mdot) else 0.0
    out['rule'] = {'throttle_cap': cap, 'rc_max_ms': rcmax, 'min_gradient': gradmin,
                   'climb_time_s': t_new, 'climb_km': km_new,
                   'total_time_s': fixed['total_time_s'] - fixed['climb_time_s'] + t_new,
                   'total_km': fixed['total_km'] - fixed['climb_km'] + km_new,
                   'min_gradient_observed': gradmin_obs, 'theta_max': out['theta_max'],
                   'floor_pass': len(out['floor_violations']) == 0,
                   'time_pass': t_new <= MAX_CLIMB_TIME_S,
                   'approx_climb_burn_kg': fuel_new,
                   'approx_burn_kg': doc['fuel_closure']['iterations'][-1]['burn_kg'] - fixed['climb_burn_kg'] + fuel_new,
                   'pass': (len(out['floor_violations']) == 0 and t_new <= MAX_CLIMB_TIME_S)}
    out['delta'] = {'climb_time_s': t_new - fixed['climb_time_s'],
                    'climb_km': km_new - fixed['climb_km'],
                    'total_time_s': out['rule']['total_time_s'] - fixed['total_time_s'],
                    'total_km': out['rule']['total_km'] - fixed['total_km'],
                    'total_time_pct': 100.0 * (out['rule']['total_time_s'] / fixed['total_time_s'] - 1.0),
                    'total_km_pct': 100.0 * (out['rule']['total_km'] / fixed['total_km'] - 1.0)}
    return out


def main():
    docs = [rd(VAL / n) for n in ('p5_a_points_s4_07_x093.json', 'p5_a_points_s4_07_x022.json', 'p5_a_points_s4_06_x022.json')]
    cases = [case_rule(d) for d in docs]

    scan = []
    for cap in (0.90, 0.95, 0.98, 0.99, 1.00):
        row = {'throttle_cap': cap, 'cases': {}}
        for d in docs:
            c = case_rule(d, cap=cap)
            row['cases'][c['case']] = {'floor_violations': len(c['floor_violations']),
                                       'min_gradient_observed': c['rule']['min_gradient_observed'],
                                       'climb_time_s': c['rule']['climb_time_s'],
                                       'climb_km': c['rule']['climb_km'],
                                       'pass': c['rule']['pass']}
        scan.append(row)

    out = {
        'schema': 'p5-a-climb-rule-v1',
        'scope': 'PROPOSAL / pointwise counterfactual only; built from frozen v0.3 fixed-profile recheck points; not a new frozen model and not a re-solved RCAIDE mission',
        'fixed_profile': {
            'climb_1': {'altitude_m': [0, 3000], 'tas_ms': [125, 125], 'climb_rate_ms': 10.0},
            'climb_2': {'altitude_m': [3000, 8000], 'tas_ms': [125, 190], 'climb_rate_ms': 7.0},
            'climb_3': {'altitude_m': [8000, 'cruise_alt'], 'tas_ms': [190, 'cruise_tas'], 'climb_rate_ms': 6.0},
            'cruise_distance': 'task cruise_range_km unchanged',
            'source': 'profile4.legs / structure unchanged from frozen transport-tutorial-v0.3',
        },
        'rule_definition': {
            'name': 'R-EXCESS-0.98',
            'one_sentence': 'At every climb control point set the climb rate from residual thrust at a 0.98 throttle cap, clipped to [2.4% gradient floor, 10 m/s], with the fixed-profile TAS-vs-altitude schedule; fail the design if the floor cannot be met or total climb time exceeds 1800 s.',
            'throttle_cap': CAP,
            'max_climb_rate_ms': RCMAX,
            'min_climb_gradient': GRADMIN,
            'max_total_climb_time_s': MAX_CLIMB_TIME_S,
            'acceleration_condition': 'Keep the fixed profile vertical-speed schedule? No: keep the fixed TAS-vs-altitude mapping V(h); acceleration a=(dV/dh)*rc scales with the achieved climb rate (climb_1: 0; climb_2: 65 m/s over 5000 m; climb_3: (cruise_TAS-190) over (cruise_alt-8000 m)). At the gradient floor, no additional acceleration is attempted; if the floor cannot be met, the design fails the rule.',
            'minimum_climb_performance_basis': 'CS-25.121(b)/25.123 require 1.2% one-engine-inoperative gradient for two-engine aeroplanes. This study has no OEI model, so 2.4% = 2x that public lower bound is used as a uniform all-engine research screening floor. It is an assumption, not a certification interpretation.',
            'max_time_basis': 'research guard 1800 s (30 min) total climb; fixed profile takes 1752.24 s (S4_07) and 1722.94 s (S4_06), i.e. already near this guard. The guard forbids buying margin by climbing arbitrarily slowly.',
            'uniform_parameters': 'all three cases and all tasks use the same constants; no per-task tuning and no changes to the 4-D task tuple or cruise distance',
            'equation': 'rc_i = clip((cap*F_full_i - D_i) / (m_i*g/V_i + m_i*dVdh_seg), gradmin*V_i, rcmax);  T_req(rc)=D_i + m_i*g*rc/V_i + m_i*dVdh_seg*rc',
            'integration': 'trapezoid in altitude over the 16 fixed-profile altitude stations: dt=2*dh/(rc_i+rc_i+1), dkm=0.5*(V_i+V_i+1)*dt/1000',
            'fuel_note': 'fuel is an approximation: fixed-profile point mass-flow (-dm/dt) applied to the new segment durations; the mass/engine-size/fuel closure is NOT re-solved. Requires a new profile code version and full RCAIDE re-solve before claiming feasibility.',
        },
        'cases': cases,
        'throttle_cap_scan': scan,
        'limits': [
            'Pointwise counterfactual on the frozen fixed-profile state history: drag and full-throttle thrust are those evaluated at the fixed-profile V(h), mass and altitude; not a new nonlinear trajectory.',
            'No re-closure of fuel/mass; the approximate burn change is reported separately and is not used to claim feasibility.',
            'Minimum-gradient 2.4% and 1800 s climb-time cap are research assumptions, not airworthiness findings; no OEI, no certification.',
            'The rule does not change the 4-D task tuple: cruise distance stays exactly cruise_range_km; only total air range and time change and are reported separately.',
            'Throttle cap 0.98 is an engineering margin choice; cap 0.90/0.95 fail the 2.4% floor on S4_07/X022 and S4_06/X022 (see scan).',
        ],
        'headline': {
            'S4_07/X093': {'fixed_climb_time_s': cases[0]['fixed']['climb_time_s'], 'rule_climb_time_s': cases[0]['rule']['climb_time_s'],
                           'fixed_total_km': cases[0]['fixed']['total_km'], 'rule_total_km': cases[0]['rule']['total_km'],
                           'fixed_total_time_s': cases[0]['fixed']['total_time_s'], 'rule_total_time_s': cases[0]['rule']['total_time_s'],
                           'rule_pass': cases[0]['rule']['pass'], 'min_gradient_observed': cases[0]['rule']['min_gradient_observed']},
        },
    }
    (VAL / 'p5_a_climb_rule.json').write_text(json.dumps(out, indent=1, allow_nan=False) + '\n', encoding='utf-8')
    print('wrote p5_a_climb_rule.json')
    for c in cases:
        print(c['case'], 'fixed', round(c['fixed']['climb_time_s'],1), round(c['fixed']['climb_km'],1),
              'rule', round(c['rule']['climb_time_s'],1), round(c['rule']['climb_km'],1),
              'total', round(c['rule']['total_time_s'],1), round(c['rule']['total_km'],1),
              'pass', c['rule']['pass'], 'floorviol', len(c['floor_violations']),
              'mingrad', round(c['rule']['min_gradient_observed']*100, 3), 'fuel_approx', round(c['rule']['approx_burn_kg'],1))
    for row in scan:
        print('cap', row['throttle_cap'], {k: (v['floor_violations'], round(v['min_gradient_observed']*100,2), round(v['climb_time_s'],1), v['pass']) for k,v in row['cases'].items()})


if __name__ == '__main__':
    main()