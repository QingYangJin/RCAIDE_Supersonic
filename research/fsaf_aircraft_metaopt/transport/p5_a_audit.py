"""P5 A-line probe audit: hashes, counts, upstream match for the new p5_a runs."""
import json, hashlib
from pathlib import Path

ROOT = Path('D:/RCAIDE/research/fsaf_aircraft_metaopt/transport')
VAL, RUNS = ROOT/'validation', ROOT/'runs'


def rd(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def row(run, task, design):
    d = rd(RUNS / run / 'summary.json'); r = d['record']
    h = r['history'][-1]; pk = d['peaks'][-1]
    p = RUNS / run / 'points.json'
    return {'run': run, 'task_id': task, 'design_id': design,
            'x15': r['x']['x15'], 'request_id': r['request_id'], 'outcome': r['outcome'],
            'feasible': r['feasible'], 'failure_codes': r['failure_codes'], 'fuel_kg': r['objective_fuel_kg'],
            'wall_s': r['wall_s'], 'n_mission_calls': r['n_mission_calls'], 'vlm_calls': r['vlm_calls'],
            'throttle_max': h['throttle_max'], 'throttle_min': h['throttle_min'],
            'peak': {'tag': pk['tag'], 'i': pk['i'], 'throttle': pk['throttle'], 'margin_N': pk['margin_N'],
                     'required_body_x_N': pk['required_body_x_N'], 'alt_m': pk['alt_m'], 'mach': pk['mach']},
            'points_sha256': sha(p), 'points_file': str(p.relative_to(ROOT)).replace('\\', '/'),
            'summary_sha256': sha(RUNS / run / 'summary.json'),
            'fuel_residual_kg': [x['reserve_margin_kg'] for x in r['history']],
            'variant': d.get('variant')}


def main():
    recheck = [row('p5_a_s407_x093', 'S4_07', 'X093'), row('p5_a_s407_x022', 'S4_07', 'X022'), row('p5_a_s406_x022', 'S4_06', 'X022')]
    variants = [row(n, 'S4_07', 'X093') for n in ('p5_a_s407_x093_tit1600', 'p5_a_s407_x093_nac205', 'p5_a_s407_x093_ncp8', 'p5_a_s407_x093_ncp24')]
    cov = rd(VAL / 'p4_coverage_v03.json')['rows']
    match = {}
    for rr in recheck:
        k = rr['task_id'] + '_' + rr['design_id']
        c = cov[k]
        match[k] = {'prev_throttle_max': c['throttle_max'], 'prev_feasible': c['feasible'],
                    'prev_fuel': c['fuel'], 'throttle_equal': abs(c['throttle_max'] - rr['throttle_max']) < 1e-12,
                    'feasible_equal': c['feasible'] == rr['feasible'],
                    'fuel_equal': (c['fuel'] is None and rr['fuel_kg'] is None) or (c['fuel'] is not None and rr['fuel_kg'] is not None and abs(c['fuel'] - rr['fuel_kg']) < 1e-9)}
    out = {'schema': 'p5-a-probe-audit-v1',
           'scope': 'P5 A-line recheck diagnostics; separate from training pool; no model change',
           'counts': {'recheck_runs': len(recheck),
                      'recheck_missions': sum(r['n_mission_calls'] for r in recheck),
                      'recheck_vlm': sum(r['vlm_calls'] for r in recheck),
                      'recheck_wall_s': sum(r['wall_s'] for r in recheck),
                      'variant_runs': len(variants),
                      'variant_missions': sum(r['n_mission_calls'] for r in variants),
                      'variant_vlm': sum(r['vlm_calls'] for r in variants),
                      'variant_wall_s': sum(r['wall_s'] for r in variants)},
           'recheck': recheck, 'variants': variants, 'upstream_match': match}
    (VAL / 'p5_a_probe_audit.json').write_text(json.dumps(out, indent=1, allow_nan=False) + '\n', encoding='utf-8')
    print('wrote p5_a_probe_audit.json', out['counts'])
    print(json.dumps(match, indent=1))


if __name__ == '__main__':
    main()