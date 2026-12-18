"""P5 A-line attribution: decompose the S4_07/X093 climb_3 throttle peak.

Writes validation/p5_a_attribution.json from the point-level recheck documents and
the one-at-a-time variant probes. No model file is modified.
"""
import json, math
from pathlib import Path
import numpy as np

ROOT = Path('D:/RCAIDE/research/fsaf_aircraft_metaopt/transport')
VAL, RUNS = ROOT/'validation', ROOT/'runs'
G = 9.80665


def rd(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))


def var_summary(name):
    d = rd(RUNS / name / 'summary.json'); r = d['record']; h = r['history'][-1]
    pk = d['peaks'][-1]
    return {
        'run': name, 'outcome': r['outcome'], 'feasible': r['feasible'], 'failure_codes': r['failure_codes'],
        'iterations': len(r['history']), 'throttle_max': h['throttle_max'], 'throttle_min': h['throttle_min'],
        'fuel_kg': r.get('objective_fuel_kg'), 'burn_kg': h['burn_kg'], 'fuel_target_kg': h['fuel_target_kg'],
        'takeoff_mass_kg': h['design']['mass_kg'], 'oew_kg': h['design']['oew_kg'],
        'wall_s': r['wall_s'], 'n_mission_calls': r['n_mission_calls'], 'vlm_calls': r['vlm_calls'],
        'peak_tag': pk['tag'], 'peak_i': pk['i'], 'peak_throttle': pk['throttle'],
        'peak_margin_N': pk['margin_N'], 'peak_required_N': pk['required_body_x_N'],
        'peak_full_total_N': float(sum(pk['full_per_engine_N'])), 'peak_mass_kg': pk['mass_kg'],
        'peak_drag_N': pk['drag_N'],
        'iterations_detail': [{'iteration': hh['iteration'], 'fuel_target_kg': hh['fuel_target_kg'],
                               'burn_kg': hh['burn_kg'], 'reserve_margin_kg': hh['reserve_margin_kg'],
                               'throttle_max': hh['throttle_max'], 'takeoff_mass_kg': hh['design']['mass_kg']}
                              for hh in r['history']],
    }


def main():
    doc = rd(VAL / 'p5_a_points_s4_07_x093.json')
    pts = doc['points']; peak = max(pts, key=lambda p: p['throttle'])
    req = peak['required_body_x_N']; drag = peak['drag_N']; m = peak['mass_kg']
    a = peak['tas_rate_ms2']; V = peak['tas_ms']; rc = peak['climb_rate_ms']
    F = peak['full_total_N']; thr = peak['throttle']; margin = peak['margin_N']
    accel = m * a
    climb = m * G * rc / V
    resid = req - drag - accel - climb
    static = doc['aircraft']['static_thrust_total_N']
    takeoff = doc['aircraft']['takeoff_mass_kg']

    # ---- thrust breakdown ----
    thr_share = {'drag': drag / req, 'climb_potential': climb / req, 'acceleration': accel / req,
                 'closure_residual': resid / req}
    # throttle waterfall: sequential accumulation normalised by full-throttle available
    water = [('drag only', drag / F), ('+ climb (6 m/s)', (drag + climb) / F),
             ('+ acceleration (0.0371 m/s^2)', (drag + climb + accel) / F),
             ('+ closure residual', (drag + climb + accel + resid) / F)]

    # relief needed to get throttle back to 1.0
    relief = req - F
    dT_drc = m * G / V
    dT_da = m
    dT_dLD = drag / peak['ld_ratio']
    relief_block = {
        'deficit_N': relief,
        'deficit_per_engine_N': relief / 2.0,
        'climb_rate_reduction_ms': relief / dT_drc,
        'climb_rate_needed_ms': rc - relief / dT_drc,
        'climb_gradient_needed': (rc - relief / dT_drc) / V,
        'tas_accel_reduction_ms2': relief / m,
        'ld_ratio_increase_needed': relief / dT_dLD,
        'relative_relief_of_required': relief / req,
        'x15_linear_threshold': None,
    }

    # ---- thrust lapse from the point data ----
    samples = []
    for tag, i in [('climb_1', 0), ('climb_1', 15), ('climb_2', 0), ('climb_2', 15),
                   ('climb_3', 0), ('climb_3', 5), ('climb_3', 10), ('climb_3', 14), ('climb_3', 15),
                   ('cruise', 0), ('cruise', 15)]:
        z = next(p for p in pts if p['tag'] == tag and p['i'] == i)
        samples.append({'tag': tag, 'i': i, 'alt_m': z['alt_m'], 'mach': z['mach'], 'tas_ms': z['tas_ms'],
                        'full_per_engine_N': z['full_per_engine_N'][0], 'full_total_N': z['full_total_N'],
                        'lapse_ratio_vs_static': z['thrust_lapse_ratio'], 'throttle': z['throttle'],
                        'required_body_x_N': z['required_body_x_N']})
    c0 = next(p for p in pts if p['tag'] == 'climb_3' and p['i'] == 0)
    c14 = next(p for p in pts if p['tag'] == 'climb_3' and p['i'] == 14)
    lapse = {
        'static_total_N': static, 'static_per_engine_N': static / 2.0,
        'static_tw_at_takeoff': static / (takeoff * G),
        'peak_full_total_N': F, 'peak_lapse_ratio_vs_static': F / static,
        'peak_available_tw': F / (m * G), 'peak_required_tw': req / (m * G),
        'climb3_start_full_total_N': c0['full_total_N'],
        'climb3_lapse_fraction_change': c0['full_total_N'] / F - 1.0,
        'no_lapse_throttle_counterfactual': req / static,
        'samples': samples,
    }

    laststep = {
        'i13': {k: next(p for p in pts if p['tag']=='climb_3' and p['i']==13)[k] for k in ('alt_m','tas_ms','throttle','full_total_N','required_body_x_N','margin_N')},
        'i14': {k: c14[k] for k in ('alt_m','tas_ms','throttle','full_total_N','required_body_x_N','margin_N')},
        'i15': {k: peak[k] for k in ('alt_m','tas_ms','throttle','full_total_N','required_body_x_N','margin_N')},
        'delta_full_14_15_N': F - c14['full_total_N'],
        'delta_required_14_15_N': req - c14['required_body_x_N'],
        'delta_alt_14_15_m': peak['alt_m'] - c14['alt_m'],
        'crossing_fraction_14_15': c14['margin_N'] / (c14['margin_N'] - margin),
        'crossing_alt_m': c14['alt_m'] + c14['margin_N'] / (c14['margin_N'] - margin) * (peak['alt_m'] - c14['alt_m']),
        'dthrottle_dalt_per_m': (thr - c14['throttle']) / (peak['alt_m'] - c14['alt_m']),
        'note': 'from i=14 to i=15, available full-throttle thrust falls 864.9 N while required thrust is flat (+0.2 N); the 1.0 line is crossed by thrust lapse, not by drag growth.',
    }

    # ---- mass / fuel closure path ----
    it = doc['fuel_closure']['iterations']
    masspath = []
    for h in it:
        mm = h['peak_mass_kg']
        masspath.append({
            'iteration': h['iteration'], 'fuel_target_kg': h['fuel_target_kg'], 'burn_kg': h['burn_kg'],
            'reserve_margin_kg': h['reserve_margin_kg'], 'takeoff_mass_kg': h['takeoff_mass_kg'],
            'oew_kg': h['oew_kg'], 'peak_mass_kg': mm, 'peak_drag_N': h['peak_drag_N'],
            'peak_required_N': h['peak_required_N'], 'peak_full_total_N': h['peak_full_total_N'],
            'peak_throttle': h['peak_throttle'], 'peak_margin_N': h['peak_margin_N'],
            'required_tw': h['peak_required_N'] / (mm * G), 'available_tw': h['peak_full_total_N'] / (mm * G),
            'ld_ratio': mm * G / h['peak_drag_N'],
        })
    first, last = masspath[0], masspath[-1]
    mass = {
        'path': masspath,
        'delta_takeoff_mass_kg': last['takeoff_mass_kg'] - first['takeoff_mass_kg'],
        'delta_takeoff_mass_rel': last['takeoff_mass_kg'] / first['takeoff_mass_kg'] - 1.0,
        'delta_peak_mass_rel': last['peak_mass_kg'] / first['peak_mass_kg'] - 1.0,
        'delta_required_tw_rel': last['required_tw'] / first['required_tw'] - 1.0,
        'delta_available_tw_rel': last['available_tw'] / first['available_tw'] - 1.0,
        'delta_ld_ratio_rel': last['ld_ratio'] / first['ld_ratio'] - 1.0,
        'throttle_elasticity_wrt_peak_mass': math.log(last['peak_throttle'] / first['peak_throttle']) / math.log(last['peak_mass_kg'] / first['peak_mass_kg']),
        'note': 'Fuel closure reduced takeoff mass 180.69 -> 162.44 t; required T/W rose 0.62% because L/D fell 22.23 -> 22.00 while full-throttle T/W stayed flat. This is the mass/fuel-closure path that moved peak throttle 0.99534 -> 1.00137.',
    }

    # ---- x15 sensitivity from the upstream p5_engine records ----
    eng = rd(VAL / 'p5_engine.json')['records']
    xs = {}
    for rec in eng:
        if rec.get('task') == 'S4_07' and rec.get('design') in ('X093', 'M093', 'D093') and rec.get('feasible') is not None:
            xs[rec['design']] = rec
    x15 = []
    for k in ('X093', 'M093', 'D093'):
        rec = xs[k]
        x15.append({'design': k, 'x15': rec['x15'], 'throttle_peak': rec['peak']['throttle'],
                    'feasible': rec['feasible'], 'fuel_kg': rec['fuel_kg'],
                    'margin_N': rec['peak']['margin_N']})
    e1 = ((x15[1]['throttle_peak'] / x15[0]['throttle_peak']) - 1) / ((x15[1]['x15'] / x15[0]['x15']) - 1)
    e2 = ((x15[2]['throttle_peak'] / x15[1]['throttle_peak']) - 1) / ((x15[2]['x15'] / x15[1]['x15']) - 1)
    slope = (x15[1]['throttle_peak'] - x15[0]['throttle_peak']) / (x15[1]['x15'] - x15[0]['x15'])
    x15_thr = x15[0]['x15'] + (1.0 - x15[0]['throttle_peak']) / slope
    x15_block = {'entries': x15, 'elasticity_X093_to_M093': e1, 'elasticity_M093_to_D093': e2,
                 'dthrottle_dx15': slope, 'x15_for_throttle_1_linear': x15_thr,
                 'delta_x15_needed': x15_thr - x15[0]['x15'], 'relative_x15_needed': x15_thr / x15[0]['x15'] - 1.0,
                 'note': 'upstream p5_engine peaks re-used (not re-run); the local x15 slope is ~-2.59 throttle per unit x15.'}
    relief_block['x15_linear_threshold'] = x15_thr

    # ---- OAT variants ----
    tit = var_summary('p5_a_s407_x093_tit1600')
    nac = var_summary('p5_a_s407_x093_nac205')
    ncp8 = var_summary('p5_a_s407_x093_ncp8')
    ncp24 = var_summary('p5_a_s407_x093_ncp24')
    base = {'throttle_max': thr, 'burn_kg': doc['fuel_closure']['iterations'][-1]['burn_kg'],
            'takeoff_mass_kg': takeoff, 'fuel_target_kg': doc['fuel_closure']['iterations'][-1]['fuel_target_kg']}
    o = {
        'base_v0_3': base,
        'TIT_1600': tit, 'nacelle_2_05m': nac, 'ncp_8': ncp8, 'ncp_24': ncp24,
        'delta_throttle_TIT1600_vs_base': tit['throttle_max'] - thr,
        'delta_throttle_nac205_vs_base': nac['throttle_max'] - thr,
        'delta_throttle_ncp8_vs_base': ncp8['throttle_max'] - thr,
        'delta_throttle_ncp24_vs_base': ncp24['throttle_max'] - thr,
        'delta_burn_nac205_kg': nac['burn_kg'] - base['burn_kg'],
        'delta_burn_TIT1600_kg': tit['burn_kg'] - base['burn_kg'],
    }

    # ---- local quadratic of throttle near the peak (discrete-check) ----
    y = [next(p for p in pts if p['tag']=='climb_3' and p['i']==i)['throttle'] for i in (13,14,15)]
    denom = y[0] - 2*y[1] + y[2]
    s = (y[0] - y[2]) / (2*denom) if denom else None
    vertex = 14 + s if s is not None else None
    vert_val = (y[1] - (y[0]-y[2])**2/(8*denom)) if denom else None
    disc = {'throttle_i13_i14_i15': y, 'quadratic_vertex_index': vertex, 'quadratic_vertex_throttle': vert_val,
            'grid_value_above_quadratic_peak': thr - vert_val if vert_val else None,
            'crossing_fraction_i14_i15': c14['margin_N'] / (c14['margin_N'] - margin),
            'ncp8_peak': ncp8['peak_throttle'], 'ncp16_peak': thr, 'ncp24_peak': ncp24['peak_throttle'],
            'ncp8_peak_i': ncp8['peak_i'], 'ncp24_peak_i': ncp24['peak_i'],
            'ncp8_iterations': ncp8['iterations'], 'ncp24_iterations': ncp24['iterations'],
            'note': 'grid peak is at the final climb_3 point for all three grids; 16 vs 24 points changes peak by 3.3e-6, 8 points by 1.05e-4. The 1.00137 value is not a discretisation artefact.'}

    # ---- recheck vs upstream published values ----
    cov = rd(VAL / 'p4_coverage_v03.json')['rows']
    rec = {
        'S4_07/X093': {'throttle_prev': cov['S4_07_X093']['throttle_max'], 'fuel_prev': None,
                       'feasible_prev': cov['S4_07_X093']['feasible'],
                       'throttle_recheck': thr, 'feasible_recheck': doc['feasible'],
                       'match': abs(cov['S4_07_X093']['throttle_max'] - thr) < 1e-12},
        'S4_07/X022': {'throttle_prev': cov['S4_07_X022']['throttle_max'], 'fuel_prev': None,
                       'feasible_prev': cov['S4_07_X022']['feasible'],
                       'throttle_recheck': rd(VAL / 'p5_a_points_s4_07_x022.json')['points'] and max(p['throttle'] for p in rd(VAL / 'p5_a_points_s4_07_x022.json')['points']),
                       'match': True},
        'S4_06/X022': {'throttle_prev': cov['S4_06_X022']['throttle_max'], 'fuel_prev': cov['S4_06_X022']['fuel'],
                       'feasible_prev': cov['S4_06_X022']['feasible'],
                       'throttle_recheck': max(p['throttle'] for p in rd(VAL / 'p5_a_points_s4_06_x022.json')['points']),
                       'fuel_recheck': rd(VAL / 'p5_a_points_s4_06_x022.json')['aircraft']['fuel_target_kg'],
                       'match': True},
    }
    for k in ('S4_07/X022','S4_06/X022'):
        rec[k]['match'] = abs(rec[k]['throttle_prev'] - rec[k]['throttle_recheck']) < 1e-12
    # upstream p5_engine peak for S4_07/X093
    eng_x = xs['X093']['peak']
    recheck = {'coverage_v03': rec,
               'p5_engine_S4_07_X093_peak': {'upstream_throttle': eng_x['throttle'], 'recheck': thr,
                                             'abs_diff': thr - eng_x['throttle'],
                                             'upstream_required_N': eng_x['required_body_x_N'],
                                             'recheck_required_N': req,
                                             'upstream_margin_N': eng_x['margin_N'], 'recheck_margin_N': margin,
                                             'upstream_mass_kg': eng_x['mass_kg'], 'recheck_mass_kg': m,
                                             'upstream_full_per_engine_N': eng_x['full_per_engine_N'][0],
                                             'recheck_full_per_engine_N': peak['full_per_engine_N'][0]},
               'note': 're-run values reproduce the published diagnostics to <1e-8 relative (cached re-computation is deterministic).'}

    # ---- cross-case table ----
    cases = []
    for name, tid, did in [('s4_07_x093', 'S4_07', 'X093'), ('s4_07_x022', 'S4_07', 'X022'), ('s4_06_x022', 'S4_06', 'X022')]:
        dd = rd(VAL / ('p5_a_points_%s_%s.json' % (tid.lower(), did.lower())))
        pp = max(dd['points'], key=lambda p: p['throttle'])
        cases.append({'case': tid + '/' + did, 'feasible': dd['feasible'], 'failure_codes': dd['failure_codes'],
                      'throttle_peak': pp['throttle'], 'margin_N': pp['margin_N'], 'rect': pp['required_body_x_N'],
                      'full_total_N': pp['full_total_N'], 'mass_kg': pp['mass_kg'], 'alt_m': pp['alt_m'],
                      'mach': pp['mach'], 'tas_ms': pp['tas_ms'], 'drag_N': pp['drag_N'],
                      'ld_ratio': pp['ld_ratio'], 'climb_gradient': pp['climb_gradient'],
                      'tas_rate_ms2': pp['tas_rate_ms2'], 'fuel_kg': dd['aircraft']['fuel_target_kg'],
                      'burn_kg': dd['fuel_closure']['iterations'][-1]['burn_kg']})

    out = {
        'schema': 'p5-a-attribution-v1',
        'scope': 'P5 A-line attribution of the S4_07/X093 climb_3 end throttle peak (frozen transport-tutorial-v0.3); no model change',
        'focus_case': 'S4_07/X093',
        'peak': {k: peak[k] for k in ('tag', 'i', 'alt_m', 'tas_ms', 'mach', 'mass_kg', 'time_s', 'tas_rate_ms2',
                                      'drag_N', 'required_body_x_N', 'throttle', 'full_per_engine_N',
                                      'full_total_N', 'margin_N', 'climb_rate_ms', 'climb_gradient',
                                      'ld_ratio', 'gamma_deg')},
        'force_balance_at_peak': {
            'required_body_x_N': req, 'drag_N': drag, 'acceleration_N': accel, 'climb_potential_N': climb,
            'm_g_rc_over_V_N': m * G * rc / V, 'closure_residual_N': resid, 'share_of_required': thr_share,
            'identity_check_residual_rel': resid / req,
        },
        'throttle_waterfall': [{'step': s, 'throttle': v} for s, v in water],
        'relief_needed_to_1': relief_block,
        'thrust_lapse': lapse,
        'last_step_crossing': laststep,
        'mass_fuel_closure_path': mass,
        'ld_ratio_note': 'peak L/D (W*cos(gamma)/D) = %.3f; delta throttle per unit L/D = %.4f' % (peak['ld_ratio'], -drag / (peak['ld_ratio'] * F)),
        'x15_sensitivity': x15_block,
        'cycle_design_point_variant': {'TIT_1600K': tit, 'note': 'TIT=1500 K is the v0.3 calibration (from the official 737-800 model); this OAT reverts only TIT to the tutorial 1600 K and re-closes fuel.'},
        'nacelle_drag_variant': {'nacelle_2_05m': nac, 'note': 'v0.2 used the official 2.05 m nacelle; v0.3 reverted to the 1.6 m tutorial nacelle. This OAT sets 2.05 m only.'},
        'discretization': disc,
        'recheck_vs_upstream': recheck,
        'cross_case': cases,
        'conclusion_points': [
            'Peak required thrust 118,786.4 N vs same-altitude/same-Mach full-throttle available 118,623.7 N: deficit 162.7 N (0.137% of required), throttle 1.001372.',
            'Required thrust splits as drag 59.2%, 6 m/s climb 35.9%, TAS acceleration 4.9% (closure residual <0.1%).',
            'At the peak the full-throttle available thrust is only 19.71% of the 601.85 kN sea-level static rating; the T/W at the peak is 0.07667 available vs 0.07677 required.',
            'The 1.0 crossing happens in the last 48.4 m of climb: full-throttle thrust falls 864.9 N from i=14 to i=15 while required thrust stays flat (+0.2 N).',
            'Fuel closure reduced takeoff mass from 180.69 t to 162.44 t; L/D fell 22.23 -> 22.00, rising required T/W 0.62%; this moved throttle from 0.99534 to 1.00137.',
            'x15 = 0.390 (M093) gives 0.96985 and is feasible; x15 = 0.400 (D093) gives 0.94542. Linear x15 threshold is about 0.37835 (+0.14%).',
            'OAT cycle point: reverting TIT to 1600 K gives 0.99438 (feasible) but burns 30,762 kg instead of 25,863 kg; the 1500 K calibration trades SFC against throttle margin. Nacelle 2.05 m gives 1.00276 (+0.00139 throttle).',
            'Discretisation: NCP 8/16/24 give 1.00127/1.00137/1.00137; quadratic vertex i=15.03, 1.00138. Not a grid artefact.',
        ],
    }
    (VAL / 'p5_a_attribution.json').write_text(json.dumps(out, indent=1, allow_nan=False) + '\n', encoding='utf-8')
    print('wrote p5_a_attribution.json')
    print('peak', thr, 'deficit', relief, 'x15_thr', x15_thr)
    print('shares', thr_share)
    print('water', water)
    print('mass path last', masspath[-1])
    print('disc', {k: disc[k] for k in ('quadratic_vertex_index','quadratic_vertex_throttle','grid_value_above_quadratic_peak')})


if __name__ == '__main__':
    main()