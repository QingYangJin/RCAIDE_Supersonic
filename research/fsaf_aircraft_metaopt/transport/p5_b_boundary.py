"""B1 boundary diagnostics: S4_06/S4_07 feasible-region boundary from the 51-design supplement pool."""
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
VAL = ROOT / 'validation'
TASKS = ['S4_06', 'S4_07']


def now_iso():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def binstats(rows, field, edges, last_inclusive=True):
    out = []
    for i in range(len(edges) - 1):
        lo, hi = edges[i], edges[i + 1]
        if i == len(edges) - 2 and last_inclusive:
            z = [r for r in rows if lo <= r[field] <= hi]
        else:
            z = [r for r in rows if lo <= r[field] < hi]
        f = sum(1 for r in z if r['feasible'])
        out.append(dict(lo=lo, hi=hi, n=len(z), feasible=f, rate=round(f / len(z), 4) if z else None))
    return out


def main():
    rec = json.loads((VAL / 'p5_b_records.json').read_text(encoding='utf-8'))
    rows = [r for r in rec['rows'] if r['task'] in TASKS]
    out = dict(schema='p5_b_boundary1_v1', generated_at=now_iso(),
               scope='B1 boundary diagnostics: S4_06, S4_07 x 51-design supplement pool (new 95 + cited 7)',
               tasks={})
    for t in TASKS:
        tr = [r for r in rows if r['task'] == t]
        f = [r for r in tr if r['feasible']]
        inf = [r for r in tr if not r['feasible']]
        fs = sorted(f, key=lambda r: (r['fuel_kg'] is None, r['fuel_kg']))
        for r in fs:
            if r['fuel_kg'] is None:
                raise ValueError('feasible without fuel')
        nm = sorted([r for r in inf if r.get('throttle_max') is not None],
                    key=lambda r: r['throttle_max'])[:10]
        out['tasks'][t] = dict(
            n=len(tr), n_feasible=len(f), feasible_rate=round(len(f) / len(tr), 4),
            feasible_new=sum(1 for r in f if r['source'] == 'new_p5_b'),
            feasible_cited=sum(1 for r in f if r['source'] == 'upstream_v03_cited'),
            by_stratum={s: dict(n=sum(1 for r in tr if r['stratum'] == s),
                                feasible=sum(1 for r in tr if r['stratum'] == s and r['feasible']))
                        for s in ('focused', 'global', 'paired_x15')},
            feasible_designs=[dict(design=r['design'], source=r['source'], stratum=r['stratum'],
                                   x1=round(r['x1'], 3), x15=round(r['x15'], 5),
                                   fuel_kg=round(r['fuel_kg'], 2) if r['fuel_kg'] is not None else None,
                                   throttle_max=round(r['throttle_max'], 4) if r.get('throttle_max') is not None else None,
                                   margin_N=round(r['peak_margin_N'], 1) if r.get('peak_margin_N') is not None else None)
                              for r in fs],
            best_fuel_design=(dict(design=fs[0]['design'], fuel_kg=round(fs[0]['fuel_kg'], 2),
                                   x1=round(fs[0]['x1'], 3), x15=round(fs[0]['x15'], 5)) if fs else None),
            x15_bins=binstats(tr, 'x15', [.22, .35, .38, .39, .395, .40]),
            x1_bins=binstats(tr, 'x1', [400, 440, 480, 520, 600, 850]),
            near_miss_top=[dict(design=r['design'], source=r['source'], stratum=r['stratum'],
                                x1=round(r['x1'], 3), x15=round(r['x15'], 5),
                                throttle_max=round(r['throttle_max'], 4),
                                margin_N=round(r['peak_margin_N'], 1) if r.get('peak_margin_N') is not None else None,
                                codes=r['codes']) for r in nm],
            throttle=dict(max_feasible_throttle=round(max(r['throttle_max'] for r in f if r.get('throttle_max') is not None), 4),
                          min_infeasible_throttle=round(min(r['throttle_max'] for r in inf if r.get('throttle_max') is not None), 4),
                          feasible_range_x15=[round(min(r['x15'] for r in f), 5), round(max(r['x15'] for r in f), 5)],
                          feasible_range_x1=[round(min(r['x1'] for r in f), 3), round(max(r['x1'] for r in f), 3)]))
    out['notes'] = ['Bins are descriptive over the 51-design supplement pool; design cells are not an independent random sample.',
                    'x15 = static thrust/weight (dimensionless); x1 = wing loading kg/m2.',
                    'S4_06/S4_07 are the two hardest v0.3 source tasks (old cover pool feasible 1 and 0 of 8).',
                    'Boundary: all infeasible records fail throttle_margin; near_miss ranks by peak throttle.']
    (VAL / 'p5_b_boundary1.json').write_text(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    for t in TASKS:
        bt = out['tasks'][t]
        print(t, 'n', bt['n'], 'feas', bt['n_feasible'], 'range x15', bt['throttle']['feasible_range_x15'],
              'range x1', bt['throttle']['feasible_range_x1'])
        print(' x15 bins', [(b['lo'], b['hi'], b['n'], b['feasible']) for b in bt['x15_bins']])
        print(' x1 bins', [(b['lo'], b['hi'], b['n'], b['feasible']) for b in bt['x1_bins']])


if __name__ == '__main__':
    main()
