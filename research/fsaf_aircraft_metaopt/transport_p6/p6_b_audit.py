# -*- coding: utf-8 -*-
"""P6 B-line independent v0.3 audit of S4_09-S4_16 candidate pools.

Reads ONLY existing P5 v0.3 outputs (read-only):
  transport/runs/p5_16task         common33 x S4_09..S4_16
  transport/runs/p5_16task_gap     gap50    x S4_11, S4_14
  transport/runs/p5_16task_s414    L001-032 x S4_14
  transport/runs/p5_16task_s414_r2 M001-032 x S4_14
Writes p6_b_audit.json / p6_b_records.csv / p6_b_pool80_coverage.json to
transport_p6/validation. No simulation, no writes outside transport_p6.
"""
import csv, hashlib, json, math, os, statistics, sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
P6 = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6')
VAL = P6 / 'validation'
TASKS = [f'S4_{i:02}' for i in range(9, 17)]
ROUNDS = [
    ('p5_16task', 'common33', TASKS, 'p5_designs_common33.csv'),
    ('p5_16task_gap', 'gap50', ['S4_11', 'S4_14'], 'p5_designs_gap50.csv'),
    ('p5_16task_s414', 'L', ['S4_14'], 'p5_designs_s414.csv'),
    ('p5_16task_s414_r2', 'M', ['S4_14'], 'p5_designs_s414_r2.csv'),
]
DESIGN_FILES = ['p5_designs.csv', 'p5_designs_r2.csv', 'p5_designs_common33.csv',
                'p5_designs_gap50.csv', 'p5_designs_s414.csv', 'p5_designs_s414_r2.csv']
C_POOL = ['H%03d' % i for i in range(1, 33)] + ['G%03d' % i for i in range(1, 17)] + ['K%03d' % i for i in range(1, 33)]
XVARS = ['x%d' % i for i in range(1, 18)]


def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


designs = {}
conflicts = []
for fn in DESIGN_FILES:
    for row in read_csv(ROOT / 'validation' / fn):
        did = row['design_id']
        x = [float(row[k]) for k in XVARS]
        s = row.get('stratum', '')
        if did in designs:
            old = designs[did]
            if any(abs(a - b) > 1e-12 for a, b in zip(old['x'], x)):
                conflicts.append('x conflict %s in %s' % (did, fn))
            old['tables'].append(fn)
            if fn in ('p5_designs.csv', 'p5_designs_r2.csv'):
                old['stratum'] = s
                old['origin'] = fn
        else:
            designs[did] = dict(design_id=did, x=x, stratum=s, origin=fn, tables=[fn])

common33 = [r['design_id'] for r in read_csv(ROOT / 'validation' / 'p5_designs_common33.csv')]
gap50 = [r['design_id'] for r in read_csv(ROOT / 'validation' / 'p5_designs_gap50.csv')]
L_ids = [r['design_id'] for r in read_csv(ROOT / 'validation' / 'p5_designs_s414.csv')]
M_ids = [r['design_id'] for r in read_csv(ROOT / 'validation' / 'p5_designs_s414_r2.csv')]

# canonical origin tags (which design-family a design belongs to)
for d in designs:
    designs[d]['in_common33'] = d in set(common33)
    designs[d]['in_gap50'] = d in set(gap50)
    designs[d]['in_L'] = d in set(L_ids)
    designs[d]['in_M'] = d in set(M_ids)
    designs[d]['in_C80'] = d in set(C_POOL)

# tasks table
task_tables = {r['task_id']: r for r in read_csv(ROOT / 'tables' / 'tasks.csv') if r['split'] == 'source'}
task_val = {}
for t, r in task_tables.items():
    task_val[t] = {k: float(r[k]) for k in ('cruise_mach', 'cruise_range_km', 'payload_kg', 'cruise_alt_m')}

tables_sha = json.loads((ROOT / 'tables' / 'sha256.json').read_text())
manifest_now = {}
for fn in ('source_jobs.csv', 'tasks.csv', 'variables.csv', 'wings.csv'):
    manifest_now[fn] = hashlib.sha256((ROOT / 'tables' / fn).read_bytes().replace(b'\r\n', b'\n')).hexdigest()

errors = []
warnings = []
records = []
seen_requests = {}
seen_pairs = {}
meta_ref = None

for rfold, rname, rtasks, dfn in ROUNDS:
    expected = [(t, d) for t in rtasks for d in ([r['design_id'] for r in read_csv(ROOT / 'validation' / dfn)])]
    folder = ROOT / 'runs' / rfold
    subdirs = sorted([p.name for p in folder.iterdir() if p.is_dir() and not p.name.startswith('_')])
    exp_names = set(t + '_' + d for t, d in expected)
    for nm in subdirs:
        if nm not in exp_names:
            errors.append('unexpected run dir %s/%s' % (rfold, nm))
    for t, d in expected:
        key = t + '_' + d
        sd = folder / key
        sp, pp = sd / 'summary.json', sd / 'points.json'
        if not sp.exists():
            errors.append('missing summary %s/%s' % (rfold, key)); continue
        if not pp.exists():
            errors.append('missing points %s/%s' % (rfold, key)); continue
        doc = json.loads(sp.read_text(encoding='utf-8'))
        rec = doc['record']

        def chk(cond, msg):
            if not cond:
                errors.append('%s/%s: %s' % (rfold, key, msg))

        chk(doc.get('task_id') == t and doc.get('design_id') == d, 'doc id mismatch')
        chk(rec.get('model_version') == 'transport-tutorial-v0.3', 'model version %r' % rec.get('model_version'))
        md = doc.get('metadata', {})
        if meta_ref is None:
            meta_ref = md
        chk(md == meta_ref, 'metadata differs from reference')
        chk(md.get('model') == 'transport-tutorial-v0.3', 'metadata model')
        chk(md.get('tables') == tables_sha, 'metadata tables sha != current tables sha256.json')
        chk(md.get('tables') == manifest_now, 'current tables bytes sha mismatch manifest')
        # task values
        rtask = rec.get('task') or {}
        for k, v in task_val[t].items():
            chk(k in rtask and abs(float(rtask[k]) - v) <= 1e-12 * max(1.0, abs(v)), 'task value %s' % k)
        # x values
        rx = rec.get('x') or {}
        for i, k in enumerate(XVARS):
            chk(k in rx and abs(float(rx[k]) - designs[d]['x'][i]) <= 1e-12 * max(1.0, abs(designs[d]['x'][i])), 'x mismatch %s' % k)
        # outcome/feasibility
        chk(rec.get('outcome') == 'SOLVED', 'outcome %r' % rec.get('outcome'))
        chk(rec.get('termination') == 'CONVERGED', 'termination %r' % rec.get('termination'))
        codes = rec.get('failure_codes') or []
        feas = rec.get('feasible')
        chk(feas == (len(codes) == 0), 'feasible vs codes')
        chk(feas == (rec.get('objective_fuel_kg') is not None), 'feasible vs fuel')
        if feas:
            chk(isinstance(rec.get('objective_fuel_kg'), (int, float)) and math.isfinite(rec['objective_fuel_kg']), 'bad fuel')
        else:
            chk(rec.get('objective_fuel_kg') is None, 'infeasible with fuel')
        # counts / points structure
        pts = json.loads(pp.read_text(encoding='utf-8'))
        hist = rec.get('history') or []
        n = rec.get('n_mission_calls')
        chk(n == len(hist) == len(pts) >= 1, 'mission/iter count')
        chk(n == sum(h.get('mission_calls', 0) for h in hist), 'sum mission_calls')
        chk(rec.get('vlm_calls') == sum(h.get('vlm_calls', 0) for h in hist), 'sum vlm')
        chk(rec.get('vlm_calls') == 30 * n, 'vlm != 30*mission')
        ok_pts = all(isinstance(it, list) and len(it) > 0 for it in pts)
        chk(ok_pts, 'points not a list of lists')
        if ok_pts:
            for i, it in enumerate(pts):
                mx = max(p['throttle'] for p in it)
                chk(abs(mx - hist[i].get('throttle_max', -1)) <= 1e-9 * max(1.0, abs(mx)), 'throttle_max vs points it %d' % i)
            pk = doc.get('peaks') or []
            chk(len(pk) == len(hist), 'peaks len')
            for i in range(len(pk)):
                chk(abs(pk[i]['throttle'] - hist[i]['throttle_max']) <= 1e-9, 'peak[%d] throttle' % i)
        h = hist[-1] if hist else {}
        # throttle_margin identity
        if 'throttle_margin' in h and 'throttle_max' in h:
            chk(abs(h['throttle_margin'] - (1.0 - h['throttle_max'])) <= 1e-9, 'throttle_margin identity')
        # normalized margins (C-line 7-margin scheme, identical to p6_data.py)
        try:
            margins = [h['throttle_margin'], h['throttle_min'], h['stall_margin'] / 1.3,
                       h['tank_margin_kg'] / h['design']['fuel_kg'],
                       h['mtow_margin_kg'] / h['mtow_limit_kg'],
                       h['mzfw_margin_kg'] / h['mzfw_limit_kg'],
                       h['min_thrust_N'] / h['design']['static_N']]
            bad = not all(isinstance(v, (int, float)) and math.isfinite(v) for v in margins)
            chk(not bad, 'nonfinite margin')
            if not bad:
                vm = min(margins)
                chk((vm >= 0) == bool(feas), 'min margin sign vs feasible (%.6g)' % vm)
                violation = max(0.0, -vm)
            else:
                margins = None; violation = None
        except Exception as exc:
            chk(False, 'margin key missing: %r' % (exc,))
            margins = None; violation = None

        rid = rec.get('request_id')
        chk(isinstance(rid, str) and len(rid) > 0, 'request_id missing')
        if rid in seen_requests:
            errors.append('duplicate request_id %s (%s and %s)' % (rid, seen_requests[rid], rfold + '/' + key))
        else:
            seen_requests[rid] = rfold + '/' + key
        if (t, d) in seen_pairs:
            errors.append('duplicate task/design %s/%s' % (t, d))
        else:
            seen_pairs[(t, d)] = rfold

        code_prefix = [c.split(':')[0].strip() for c in codes]
        rec_out = dict(
            task=t, design=d, round=rname, stratum=designs[d]['stratum'],
            origin=designs[d]['origin'], x1=designs[d]['x'][0], x2=designs[d]['x'][1], x15=designs[d]['x'][14],
            in_C80=designs[d]['in_C80'], feasible=bool(feas), fuel_kg=rec.get('objective_fuel_kg'),
            throttle_max=h.get('throttle_max'), throttle_min=h.get('throttle_min'),
            violation=violation, min_margin=(min(margins) if margins else None), margins=margins,
            codes=code_prefix, raw_codes=codes, request_id=rid,
            mission_calls=n, vlm_calls=rec.get('vlm_calls'), wall_s=rec.get('wall_s'),
            tank_margin_kg=h.get('tank_margin_kg'), mtow_margin_kg=h.get('mtow_margin_kg'),
            mzfw_margin_kg=h.get('mzfw_margin_kg'),
            stall_margin=h.get('stall_margin'), stall_ratio=h.get('stall_ratio'),
            min_thrust_N=h.get('min_thrust_N'), tank_ok=h.get('tank_ok'),
            reserve_margin_kg=h.get('reserve_margin_kg'), burn_kg=h.get('burn_kg'),
            capacity_kg=h.get('capacity_kg'), peak_tag=(doc.get('peaks')[-1]['tag'] if doc.get('peaks') else None),
            peak_alt_m=(doc.get('peaks')[-1]['alt_m'] if doc.get('peaks') else None),
            peak_mach=(doc.get('peaks')[-1]['mach'] if doc.get('peaks') else None),
            peak_mass_kg=(doc.get('peaks')[-1]['mass_kg'] if doc.get('peaks') else None),
        )
        records.append(rec_out)

print('records', len(records), 'errors', len(errors))
for e in errors[:30]:
    print('ERR', e)

# ---------- per-task summary ----------
def summarize(rr):
    ff = [r for r in rr if r['feasible']]
    best_thr = min(rr, key=lambda r: r['throttle_max']) if rr else None
    infr = [r for r in rr if not r['feasible']]
    best_viol = min(infr, key=lambda r: r['violation']) if infr else None
    vmin = None
    if infr:
        vmin = min(r['violation'] for r in infr)
    by_stratum = {}
    for s in sorted(set(r['stratum'] for r in rr)):
        rs = [r for r in rr if r['stratum'] == s]
        by_stratum[s] = dict(n=len(rs), feasible=sum(1 for r in rs if r['feasible']),
                             min_throttle=round(min(r['throttle_max'] for r in rs), 6),
                             min_violation=round(min(r['violation'] for r in rs), 6))
    by_round = {}
    for rd in ('common33', 'gap50', 'L', 'M'):
        rs = [r for r in rr if r['round'] == rd]
        if rs:
            by_round[rd] = dict(n=len(rs), feasible=sum(1 for r in rs if r['feasible']),
                                min_throttle=round(min(r['throttle_max'] for r in rs), 6),
                                min_violation=round(min(r['violation'] for r in rs), 6))
    cc = Counter()
    for r in rr:
        for c in r['codes']:
            cc[c] += 1
    primary = Counter()
    for r in rr:
        if r['feasible']:
            primary['feasible'] += 1
        elif r['codes']:
            primary[r['codes'][0]] += 1
        else:
            primary['UNLABELED'] += 1
    top = sorted(rr, key=lambda r: r['throttle_max'])[:5]
    return dict(
        n_valid=len(rr), n_feasible=len(ff), n_infeasible=len(infr),
        feasible_designs=[r['design'] for r in ff],
        codes=dict(cc), primary_codes=dict(primary),
        min_throttle=round(best_thr['throttle_max'], 6) if best_thr else None,
        min_throttle_design=best_thr['design'] if best_thr else None,
        min_violation=round(vmin, 6) if vmin is not None else 0.0,
        min_violation_design=best_viol['design'] if best_viol else None,
        min_violation_at=(sorted(zip(
            ['throttle_margin', 'throttle_min', 'stall_margin_over_1p3', 'tank_margin_over_fuel', 'mtow_margin_over_limit', 'mzfw_margin_over_limit', 'min_thrust_over_static'],
            best_viol['margins']), key=lambda z: z[1]) if best_viol and best_viol.get('margins') else []),
        binding_margin_most_common=(Counter(
            min(zip(['throttle_margin', 'throttle_min', 'stall_margin_over_1p3', 'tank_margin_over_fuel', 'mtow_margin_over_limit', 'mzfw_margin_over_limit', 'min_thrust_over_static'], r['margins']), key=lambda z: z[1])[0]
            for r in rr if r.get('margins')).most_common(1)[0][0] if rr and rr[0].get('margins') else None),
        top5=[(r['design'], round(r['throttle_max'], 4)) for r in top],
        by_stratum=by_stratum, by_round=by_round,
        missions=sum(r['mission_calls'] for r in rr), vlm=sum(r['vlm_calls'] for r in rr),
        wall_s=round(sum(r['wall_s'] for r in rr), 1),
    )

per_task = {}
for t in TASKS:
    per_task[t] = summarize([r for r in records if r['task'] == t])

# ---------- provenance / strata / round coverage ----------
pool_by_task = {}
for t in TASKS:
    rr = [r for r in records if r['task'] == t]
    ds = set(r['design'] for r in rr)
    pool_by_task[t] = dict(
        n_designs=len(ds),
        common33=sum(1 for d in ds if d in set(common33)),
        gap50=sum(1 for d in ds if d in set(gap50)),
        L=sum(1 for d in ds if d in set(L_ids)),
        M=sum(1 for d in ds if d in set(M_ids)),
        C80=sum(1 for d in ds if d in set(C_POOL)),
        paired=sum(1 for d in ds if d in ('D093', 'D022', 'M093')),
        n_pairs_expected=len(rr),
    )

# ---------- 80-design C-line pool coverage ----------
c80_rows = {}
for t in TASKS:
    have = {r['design']: r for r in records if r['task'] == t and r['in_C80']}
    miss = [d for d in C_POOL if d not in have]
    feas = sorted([d for d in have if have[d]['feasible']])
    c80_rows[t] = dict(
        expected=80, observed=len(have), missing=len(miss), missing_designs=miss,
        feasible=len(feas), feasible_designs=feas,
        observed_rounds=dict(Counter(have[d]['round'] for d in have)),
    )

pool80 = dict(
    definition='C-line 80-design training pool: H001-H032 + G001-G016 + K001-K032 (all 8 source tasks S4_01-S4_08)',
    per_task=c80_rows,
    totals=dict(expected=640, observed=sum(v['observed'] for v in c80_rows.values()),
                missing=sum(v['missing'] for v in c80_rows.values()),
                feasible=sum(v['feasible'] for v in c80_rows.values())),
    note='Reuse judged only on same model_version transport-tutorial-v0.3 + same task_id + same design x-vector; never infer unobserved pairs from proxies.',
)

# ---------- gap50 / L / M round audit ----------
def round_audit(rname, rtasks, ids):
    rr = [r for r in records if r['round'] == rname]
    exp = len(rtasks) * len(ids)
    got = set((r['task'], r['design']) for r in rr)
    exp_set = set((t, d) for t in rtasks for d in ids)
    by_task = {}
    for t in rtasks:
        q = [r for r in rr if r['task'] == t]
        by_task[t] = dict(n=len(q), feasible=sum(1 for r in q if r['feasible']),
                          min_throttle=round(min(r['throttle_max'] for r in q), 6) if q else None,
                          min_throttle_design=min(q, key=lambda r: r['throttle_max'])['design'] if q else None,
                          codes=dict(Counter(c for r in q for c in r['codes'])))
    return dict(expected=exp, got=len(got), missing=sorted(list(exp_set - got))[:20], extra=sorted(list(got - exp_set))[:20],
                by_task=by_task)

round_audits = {
    'gap50': round_audit('gap50', ['S4_11', 'S4_14'], gap50),
    'L': round_audit('L', ['S4_14'], L_ids),
    'M': round_audit('M', ['S4_14'], M_ids),
}

# run order by request_id timestamp (YYYYmmddTHHMMSS-PID-hash)
def rid_ts(rid):
    return rid.split('-')[0]

order_info = {}
for rname, ids in (('L', L_ids), ('M', M_ids)):
    rr = sorted([r for r in records if r['round'] == rname], key=lambda r: r['request_id'])
    order = [r['design'] for r in rr]
    order_info[rname] = dict(sorted_ids=order, equals_file_order=(order == ids),
                            first_rid=rr[0]['request_id'] if rr else None,
                            last_rid=rr[-1]['request_id'] if rr else None,
                            ts_sorted=all(rid_ts(rr[i]['request_id']) <= rid_ts(rr[i + 1]['request_id']) for i in range(len(rr) - 1)))
rr = sorted([r for r in records if r['round'] == 'gap50'], key=lambda r: r['request_id'])
order_info['gap50'] = dict(first_task=rr[0]['task'] if rr else None, last_task=rr[-1]['task'] if rr else None,
                           tasks_in_time_order=([r['task'] for r in rr][0], [r['task'] for r in rr][-1]),
                           ts_sorted=all(rid_ts(rr[i]['request_id']) <= rid_ts(rr[i + 1]['request_id']) for i in range(len(rr) - 1)),
                           all_first_s411=all(r['task'] == 'S4_11' for r in rr[:50]),
                           all_last_s414=all(r['task'] == 'S4_14' for r in rr[50:]))

# ---------- duplicates / reuse checks ----------
dups = []
bykey = defaultdict(list)
for r in records:
    bykey[(r['task'], r['design'])].append(r)
dups = [k for k, v in bykey.items() if len(v) > 1]
cross_id = Counter(r['request_id'] for r in records)
dup_req = [(k, v) for k, v in cross_id.items() if v > 1]
# repeated identical x-vectors across different design ids within a task?
xdup = defaultdict(list)
for r in records:
    # need full x; reload from designs
    pass

# ---------- per-task cumulative / evidence table ----------
for t in TASKS:
    print(t, per_task[t]['n_valid'], per_task[t]['n_feasible'], per_task[t]['min_throttle'], per_task[t]['min_throttle_design'], per_task[t]['codes'])

# ---------- assemble ----------
audit = dict(
    schema='p6_b_audit_v1',
    generated_at=datetime.now().astimezone().isoformat(timespec='seconds'),
    model='transport-tutorial-v0.3',
    scope='independent audit of existing v0.3 S4_09-S4_16 runs only (no new simulation)',
    inputs=dict(
        rounds=[dict(folder=r[0], label=r[1], tasks=r[2], designs=r[3]) for r in ROUNDS],
        tables_sha256=tables_sha,
        features_sha256={fn: sha_file(ROOT / 'validation' / fn) for fn in DESIGN_FILES},
    ),
    totals=dict(
        n_records=len(records), n_unique_request=len(cross_id),
        n_unique_task_design=len(bykey),
        n_valid=sum(1 for r in records if r['codes'] is not None),
        n_feasible=sum(1 for r in records if r['feasible']),
        n_infeasible=sum(1 for r in records if not r['feasible']),
        codes=dict(Counter(c for r in records for c in r['codes'])),
        primary_codes=dict(Counter(('feasible' if r['feasible'] else (r['codes'][0] if r['codes'] else 'UNLABELED')) for r in records)),
        missions=sum(r['mission_calls'] for r in records),
        vlm=sum(r['vlm_calls'] for r in records),
        wall_s=round(sum(r['wall_s'] for r in records), 1),
    ),
    per_task=per_task,
    pool_by_task=pool_by_task,
    round_audits=round_audits,
    order_info=order_info,
    pool80_coverage=pool80,
    checks=dict(
        n_errors=len(errors), errors=errors[:200],
        duplicate_task_design=len(dups),
        duplicate_request_ids=len(dup_req),
        metadata_reference_model=meta_ref.get('model') if meta_ref else None,
        metadata_all_equal=bool(meta_ref is not None),
    ),
    notes=[
        'Violation = max(0, -min(7 normalized margins)) with the same 7 margins as P6 C-line p6_data.py: throttle_margin, throttle_min, stall_margin/1.3, tank_margin_kg/design.fuel_kg, mtow_margin_kg/mtow_limit_kg, mzfw_margin_kg/mzfw_limit_kg, min_thrust_N/design.static_N.',
        'Feasible count is exact from record.feasible == (len(failure_codes)==0); no proxy prediction is counted as truth.',
        'Strata are the design-generation strata; not unbiased feasibility rates.',
        'Lower normalized violation and lower peak throttle are both reported; violation=0 for feasible.',
    ],
    records=records,
)

VAL.mkdir(parents=True, exist_ok=True)
(VAL / 'p6_b_audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
(VAL / 'p6_b_pool80_coverage.json').write_text(json.dumps(pool80, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')

# records csv
cols = ['task', 'design', 'round', 'stratum', 'origin', 'x1', 'x2', 'x15', 'in_C80', 'feasible', 'fuel_kg',
        'throttle_max', 'throttle_min', 'violation', 'min_margin', 'codes', 'request_id',
        'mission_calls', 'vlm_calls', 'wall_s', 'tank_margin_kg', 'mtow_margin_kg', 'mzfw_margin_kg',
        'stall_margin', 'stall_ratio', 'min_thrust_N', 'tank_ok', 'reserve_margin_kg', 'burn_kg',
        'capacity_kg', 'peak_tag', 'peak_alt_m', 'peak_mach', 'peak_mass_kg']
with open(VAL / 'p6_b_records.csv', 'w', encoding='utf-8-sig', newline='') as f:
    w = csv.DictWriter(f, fieldnames=cols, extrasaction='ignore')
    w.writeheader()
    for r in sorted(records, key=lambda z: (z['task'], z['round'], z['design'])):
        rr = dict(r); rr['codes'] = ';'.join(r['codes'])
        w.writerow(rr)

print('DONE errors', len(errors), 'n', len(records), 'feasible', audit['totals']['n_feasible'])
print('keys', json.dumps(audit['totals']['codes'], ensure_ascii=False))
for t in TASKS:
    print(' ', t, 'valid', per_task[t]['n_valid'], 'feas', per_task[t]['n_feasible'], 'C80obs', c80_rows[t]['observed'], 'C80feas', c80_rows[t]['feasible'])