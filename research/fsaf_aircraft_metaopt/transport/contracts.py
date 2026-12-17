"""Independent contract checks for the #27 dataset, boundary probes and profiles.

Reads only committed tables; imports no solver. Writes a JSON summary that a
receipt can cite instead of paraphrasing."""
import json, math, sys
from pathlib import Path
import numpy as np
from design import T, X, BOUNDS, ENVELOPE, read, values, verify
from profile4 import full_legs, ranges, rcaide_ranges

ROOT = Path(__file__).resolve().parent


def _arr(rows, keys):
    return np.array([[float(r[k]) for k in keys] for r in rows])


def check_lhs(u, n, name):
    if u.shape != (n, u.shape[1]):
        raise AssertionError((name, u.shape))
    bins = np.minimum((u * n).astype(int), n - 1)
    want = np.tile(np.arange(n)[:, None], (1, u.shape[1]))
    if not np.array_equal(np.sort(bins, axis=0), want):
        raise AssertionError(name + ': not a one-per-bin Latin hypercube')


def dataset_contract():
    verify()
    tasks = read('tasks'); wings = read('wings'); variables = read('variables')
    splits = {}
    for r in tasks:
        splits.setdefault(r['split'], []).append(r)
    out = {k: len(v) for k, v in sorted(splits.items())}
    expected = {'source': 32, 'dev': 8, 'test_id': 8, 'test_ood': 8, 'probe': 64, 'edge': 10}
    if out != expected:
        raise AssertionError(('split counts', out, expected))
    ids = [r['task_id'] for r in tasks]
    if len(set(ids)) != len(ids):
        raise AssertionError('duplicate task ids')
    t = _arr(tasks, T)
    if not np.all((t >= ENVELOPE[:, 0]) & (t <= ENVELOPE[:, 1])):
        raise AssertionError('task outside envelope')
    main = [r for r in tasks if r['split'] in ('source', 'dev', 'test_id')]
    mt = _arr(main, T)
    if not np.all((mt >= BOUNDS[:, 0]) & (mt <= BOUNDS[:, 1])):
        raise AssertionError('main-domain task outside BOUNDS')
    for r in splits['test_ood']:
        v = np.array([float(r[k]) for k in T])
        if np.all((v >= BOUNDS[:, 0]) & (v <= BOUNDS[:, 1])):
            raise AssertionError('OOD task did not leave BOUNDS: ' + r['task_id'])
    for r in splits['edge']:
        v = np.array([float(r[k]) for k in T])
        hit = (v == ENVELOPE[:, 0]) | (v == ENVELOPE[:, 1])
        if not hit.any():
            raise AssertionError(('edge probe not on any envelope endpoint', r['task_id'], v))
    if set(r['task_id'] for r in splits['probe']) & set(r['task_id'] for r in main):
        raise AssertionError('probe/main id overlap')
    for r in tasks:
        tdict = values(r, T)
        leg = list(full_legs(tdict))
        cr = next(x for x in leg if x['segment'] == 'cruise')
        cl = sum(x['distance_km'] for x in leg[:3])
        de = sum(x['distance_km'] for x in leg[4:])
        total = sum(x['distance_km'] for x in leg)
        if abs(cr['distance_km'] - tdict['cruise_range_km']) > 1e-6:
            raise AssertionError(('cruise km mismatch', r['task_id']))
        if abs(cl - float(r['climb_km'])) > 1e-6 or abs(de - float(r['descent_km'])) > 1e-6:
            raise AssertionError(('climb/descent split mismatch', r['task_id']))
        if abs(total - float(r['total_plan_km'])) > 1e-4:
            raise AssertionError(('total mismatch', r['task_id']))
        if not all(x['duration_s'] > 0 for x in leg):
            raise AssertionError(('nonpositive duration', r['task_id']))
        for a, b in zip(leg, leg[1:]):
            if abs(a['h_end_m'] - b['h_start_m']) > 1e-9 or abs(a['tas_end_ms'] - b['tas_start_ms']) > 1e-9:
                raise AssertionError(('profile discontinuity', r['task_id'], a['segment'], b['segment']))
    h8 = [r for r in tasks if abs(float(r['cruise_alt_m']) - 8000.0) < 1e-6]
    if len(h8) < 1:
        raise AssertionError(('expected at least one h=8000 edge task', len(h8)))
    # design LHS: 128 rows as 4 blocks of 32 each stratified per dimension, plus global check
    if len(wings) != 128:
        raise AssertionError('wings count')
    use = {k: sum(1 for r in wings if r['use'] == k) for k in set(r['use'] for r in wings)}
    if use.get('fit') != 96 or use.get('holdout') != 32:
        raise AssertionError(('wings split', use))
    bounds = {}
    for v in variables:
        bounds[v['id']] = (float(v['minimum']), float(v['maximum']))
    if list(bounds) != list(X) or len(bounds) != 17:
        raise AssertionError('variable order/count')
    w = _arr(wings, X)
    lo = np.array([bounds[k][0] for k in X]); hi = np.array([bounds[k][1] for k in X])
    if not np.all((w >= lo) & (w <= hi)):
        raise AssertionError('wing variable outside bounds')
    u = (w - lo) / (hi - lo)
    check_lhs(u, 128, 'wings')
    for i in range(0, 128, 32):
        check_lhs(u[i:i + 32], 32, 'wings block %d' % (i // 32))
    tb = _arr(tasks[:32], T)
    tu = (tb - BOUNDS[:, 0]) / (BOUNDS[:, 1] - BOUNDS[:, 0])
    check_lhs(tu, 32, 'source task LHS')
    for i in range(0, 32, 8):
        check_lhs(tu[i:i + 8], 8, 'source block %d' % (i // 8))
    # Mach and altitude come from task bounds, never the wing design box.
    corners = {(float(m), float(h)) for m in ENVELOPE[0] for h in ENVELOPE[3]}
    edge_t = {(float(r['cruise_mach']), float(r['cruise_alt_m'])) for r in splits['edge']}
    missing = corners - edge_t
    return dict(splits=out, tasks=len(tasks) - 10 - 64, probes=64, edges=10, wings=len(wings),
                wing_use=use, variables=len(variables), h8000_tasks=[r['task_id'] for r in h8],
                min_plan_km=min(float(r['total_plan_km']) for r in tasks),
                max_plan_km=max(float(r['total_plan_km']) for r in tasks),
                extreme_mch_alt_corners_missing=sorted([list(c) for c in missing]))


def profile_contract():
    """RCAIDE kinematic horizontal range per leg for all 130 tasks."""
    err, totals, min_dt = 0.0, [], 1e18
    for r in read('tasks'):
        t = values(r, T)
        actual = rcaide_ranges(t)
        legs = list(full_legs(t))
        if len(actual) != 7 or not all(d > 0 for d in actual):
            raise AssertionError(('RCAIDE leg range', r['task_id'], actual))
        dt = [x['duration_s'] for x in legs]
        min_dt = min(min_dt, min(dt))
        for d, leg in zip(actual, legs):
            err = max(err, abs(d - leg['distance_km']))
        totals.append(sum(actual))
    return dict(tasks=130, max_error_km=err, min_km=min(totals), max_km=max(totals), min_leg_duration_s=min_dt)


if __name__ == '__main__':
    res = dataset_contract()
    res['profiles'] = profile_contract()
    out = ROOT / 'validation' / 'dataset_contract.json'
    out.write_text(json.dumps(res, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(res, ensure_ascii=False))
