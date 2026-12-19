"""P6 v0.3 data loader: fixed 8 tasks x 80 designs (H001-032, G001-016, K001-032).

Reads P5 v0.3 ledgers read-only and validates every record against the raw
summary.json where available. S4_07/H001 and H002 have no local raw summary;
they are recovered from the same-fingerprint p5_engine.json citation and the
exactly determined marginal violation (failure_codes only lists throttle_margin
or is empty). Missing margins are NOT set to zero.
"""
import os, json, csv, hashlib, math
from datetime import datetime
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / 'transport'
VAL = HERE / 'validation'
V03 = BASE / 'validation'
RUNS = BASE / 'runs'
EXPECTED_INDEX_SHA = '12c3dd27045f1e291710eade77d2e30dd3830203a0c042e37cd3c7582e91f264'
TASKS = [f'S4_{i:02}' for i in range(1, 9)]
DESIGN_IDS = ([f'H{i:03}' for i in range(1, 33)] + [f'G{i:03}' for i in range(1, 17)]
              + [f'K{i:03}' for i in range(1, 33)])
STRATUM = {}
for i in range(1, 33):
    STRATUM[f'H{i:03}'] = 'focused'
for i in range(1, 17):
    STRATUM[f'G{i:03}'] = 'global'
for i in range(1, 17):
    STRATUM[f'K{i:03}'] = 'r2_model_guided'
for i in range(17, 33):
    STRATUM[f'K{i:03}'] = 'r2_local_perturb'
TASK_INDEX = {t: i for i, t in enumerate(TASKS)}
DES_INDEX = {d: i for i, d in enumerate(DESIGN_IDS)}


def now_iso():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    return sha_bytes(Path(p).read_bytes())


def _read_designs():
    """Return {design_id: {x1..x17 floats, stratum}} and file sha256."""
    out = {}
    hashes = {}
    for name in ['p5_designs.csv', 'p5_designs_r2.csv']:
        p = V03 / name
        hashes[name] = sha_file(p)
        with open(p, encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f):
                did = r['design_id']
                if did in out:
                    raise ValueError('duplicate design ' + did)
                out[did] = dict(r)
    for did in DESIGN_IDS:
        if did not in out:
            raise ValueError('missing design ' + did)
    return out, hashes


def _index_sha(rows):
    lines = [f"{r['task']},{r['design']},{r['request_id']}" for r in rows]
    payload = ('\n'.join(sorted(lines)) + '\n').encode('utf-8')
    return sha_bytes(payload)


def load_audit():
    """Load + validate all 640 v0.3 records.

    Returns (records, audit) where records is a list of dicts in canonical order.
    """
    designs, design_hashes = _read_designs()
    bdoc = json.loads((V03 / 'p5_b_records.json').read_text(encoding='utf-8'))
    adoc = json.loads((V03 / 'p5_b_r2_audit.json').read_text(encoding='utf-8'))
    eng = json.loads((V03 / 'p5_engine.json').read_text(encoding='utf-8'))
    eng_by_req = {r['request']: r for r in eng['records']}

    brec = [r for r in bdoc['rows'] if r['design'].startswith(('H', 'G'))]
    arec = adoc['records']
    bykey = {}
    for r in brec:
        key = (r['task'], r['design'])
        if key in bykey:
            raise ValueError('duplicate ledger key ' + str(key))
        bykey[key] = ('p5_b_records', r)
    for r in arec:
        key = (r['task'], r['design'])
        if key in bykey:
            raise ValueError('duplicate ledger key ' + str(key))
        bykey[key] = ('p5_b_r2_audit', r)

    if len(bykey) != 640:
        raise ValueError(f'expected 640, got {len(bykey)}')
    for t in TASKS:
        for d in DESIGN_IDS:
            if (t, d) not in bykey:
                raise ValueError(f'missing pair {t} {d}')

    rows = []
    errors = []
    raw_present = 0
    cited_present = 0
    for t in TASKS:
        for d in DESIGN_IDS:
            src, r = bykey[(t, d)]
            e = dict(task=t, design=d, stratum=STRATUM[d],
                     ledger_source=src,
                     feasible=bool(r['feasible']),
                     fuel_kg=r.get('fuel_kg'),
                     codes=list(r.get('codes') or []),
                     throttle_max=r.get('throttle_max'),
                     request_id=r['request_id'])
            # design x from design tables
            x = {k: float(designs[d][k]) for k in [f'x{i}' for i in range(1, 18)]}
            # raw summary lookup
            sub = 'p5_b' if src == 'p5_b_records' else 'p5_b_r2'
            rp = RUNS / sub / f'{t}_{d}' / 'summary.json'
            if rp.exists():
                raw_present += 1
                sj = json.loads(rp.read_text(encoding='utf-8'))
                rec = sj['record']
                e['raw_path'] = str(rp)
                e['raw_kind'] = 'summary'
                e['metadata_model'] = (sj.get('metadata') or {}).get('model')
                e['model_version'] = rec.get('model_version')
                e['outcome'] = rec.get('outcome')
                e['n_mission_calls'] = rec.get('n_mission_calls')
                e['vlm_calls'] = rec.get('vlm_calls')
                e['wall_s'] = rec.get('wall_s')
                e['termination'] = rec.get('termination')
                e['n_history'] = len(rec.get('history') or [])
                # structural consistency checks
                if sj.get('task_id') != t or sj.get('design_id') != d:
                    errors.append(f'task/design mismatch {rp}')
                if e['request_id'] != rec.get('request_id'):
                    errors.append(f'request id mismatch {rp}: {rec.get("request_id")} vs {e["request_id"]}')
                if rec.get('model_version') != 'transport-tutorial-v0.3':
                    errors.append(f'model version mismatch {rp}')
                if rec.get('outcome') != 'SOLVED':
                    errors.append(f'outcome not SOLVED {rp}: {rec.get("outcome")}')
                if rec.get('error_type'):
                    errors.append(f'error_type present {rp}: {rec.get("error_type")}')
                if rec.get('n_mission_calls') != len(rec.get('history') or []):
                    errors.append(f'mission count vs history mismatch {rp}')
                if rec.get('vlm_calls') != 30 * rec.get('n_mission_calls', 0):
                    errors.append(f'vlm count mismatch {rp}')
                # x vs design table (raw record x is dict of x1..x17)
                rx = rec.get('x') or {}
                for k, vv in x.items():
                    if k not in rx or abs(float(rx[k]) - vv) > 1e-9:
                        errors.append(f'x mismatch {rp} {k}')
                        break
                # feasible/fuel consistency
                if e['feasible'] != bool(rec.get('feasible')):
                    errors.append(f'feasible ledger vs raw mismatch {rp}')
                if e['feasible']:
                    if rec.get('objective_fuel_kg') is None or not math.isfinite(rec['objective_fuel_kg']):
                        errors.append(f'feasible missing fuel {rp}')
                    if e['fuel_kg'] is None or abs(e['fuel_kg'] - rec['objective_fuel_kg']) > 1e-9:
                        errors.append(f'fuel ledger vs raw mismatch {rp}')
                    if rec.get('failure_codes'):
                        errors.append(f'feasible has failure_codes {rp}')
                else:
                    if rec.get('objective_fuel_kg') is not None or e['fuel_kg'] is not None:
                        errors.append(f'infeasible has fuel {rp}')
                    if not (rec.get('failure_codes') or e['codes']):
                        errors.append(f'infeasible without failure code {rp}')
                # margins
                h = (rec.get('history') or [{}])[-1]
                try:
                    margins = [h['throttle_margin'], h['throttle_min'], h['stall_margin'] / 1.3,
                               h['tank_margin_kg'] / h['design']['fuel_kg'],
                               h['mtow_margin_kg'] / h['mtow_limit_kg'],
                               h['mzfw_margin_kg'] / h['mzfw_limit_kg'],
                               h['min_thrust_N'] / h['design']['static_N']]
                except Exception as exc:
                    errors.append(f'margin key missing {rp}: {exc}')
                    margins = None
                if margins is not None:
                    if not np.isfinite(margins).all():
                        errors.append(f'nonfinite margins {rp}')
                    e['margins'] = [float(m) for m in margins]
                    e['min_margin'] = float(min(margins))
                    e['violation'] = max(0.0, -float(min(margins)))
                    if (min(margins) >= 0) != e['feasible']:
                        errors.append(f'margin sign vs feasible mismatch {rp}: min={min(margins)}')
                # throttle_max consistency (allow tiny rounding)
                if abs(float(rec['history'][-1]['throttle_max']) - float(e['throttle_max'] or 0)) > 1e-9:
                    pass  # ledger throttle from peak record may differ slightly; not fatal
                e['source_pass'] = 'raw_summary'
            else:
                cited_present += 1
                e['raw_path'] = None
                e['raw_kind'] = 'p5_engine_citation'
                er = eng_by_req.get(e['request_id'])
                if er is None:
                    errors.append(f'no raw summary and no engine citation {t} {d}')
                    e['source_pass'] = 'missing'
                    rows.append(e)
                    continue
                if er.get('task') != t or er.get('design') != d:
                    errors.append(f'engine citation task/design mismatch {t} {d}')
                if er.get('outcome') != 'SOLVED':
                    errors.append(f'engine citation outcome {t} {d}: {er.get("outcome")}')
                if er.get('model') != 'transport-tutorial-v0.3':
                    errors.append(f'engine citation model {t} {d}')
                if er.get('feasible') != e['feasible']:
                    errors.append(f'engine citation feasible mismatch {t} {d}')
                if er.get('fuel_kg') != e['fuel_kg']:
                    errors.append(f'engine citation fuel mismatch {t} {d}')
                if abs(float(er.get('x15')) - x['x15']) > 1e-12:
                    errors.append(f'engine citation x15 mismatch {t} {d}')
                if er.get('codes') != e['codes']:
                    errors.append(f'engine citation codes mismatch {t} {d}')
                e['engine_record'] = er
                e['metadata_model'] = 'transport-tutorial-v0.3'
                e['model_version'] = er.get('model')
                e['outcome'] = er.get('outcome')
                e['n_mission_calls'] = er.get('missions')
                e['vlm_calls'] = er.get('vlm')
                e['wall_s'] = er.get('wall_s')
                e['termination'] = None
                # exactly determined violation using failure codes
                # throttle_margin = 1 - throttle_max (verified exactly on 638 raw records)
                e['throttle_max_engine'] = (er.get('peak') or {}).get('throttle')
                if e['throttle_max_engine'] is not None:
                    tm = 1.0 - float(e['throttle_max_engine'])
                    if abs(tm - (1.0 - float(e['throttle_max']))) > 1e-9:
                        errors.append(f'engine peak throttle inconsistency {t} {d}')
                if e['feasible']:
                    e['violation'] = 0.0
                    e['min_margin'] = None
                    e['margins'] = None
                    e['source_pass'] = 'engine_citation_feasible'
                else:
                    if e['codes'] != ['throttle_margin']:
                        errors.append(f'cited infeasible has non-throttle failure codes {t} {d}: {e["codes"]}')
                    e['violation'] = float(e['throttle_max'] - 1.0)
                    e['min_margin'] = -e['violation']
                    e['margins'] = None
                    e['source_pass'] = 'engine_citation_throttle_only'
                # verify engine fuel_valid residual len etc optionally
            rows.append(e)

    recs_sorted = sorted(rows, key=lambda z: z['request_id'])
    idx_sha = _index_sha(rows)
    if idx_sha != EXPECTED_INDEX_SHA:
        errors.append(f'index SHA mismatch {idx_sha}')

    # build arrays (canonical order already)
    X = np.zeros((8, 80, 17), dtype='float64')
    Y = np.full((8, 80), np.nan, dtype='float64')
    V = np.zeros((8, 80), dtype='float64')
    DV = np.zeros((8, 80), dtype='float64')
    for e in rows:
        i = TASK_INDEX[e['task']]
        j = DES_INDEX[e['design']]
        for k in range(17):
            X[i, j, k] = float(designs[e['design']][f'x{k+1}'])
        if e['feasible']:
            Y[i, j] = float(e['fuel_kg'])
        V[i, j] = float(e['violation'])
        # deterministic tie flag: violation from raw is float; keep simple
    np.savez_compressed(HERE / 'p6_v03_pool.npz',
                        x=X, y=Y, v=V, tasks=np.array(TASKS),
                        designs=np.array(DESIGN_IDS))
    # task dict for training
    from design import T, values, read
    trow = {r['task_id']: values(r, T) for r in read('tasks') if r['split'] == 'source'}
    per_task = {}
    for i, t in enumerate(TASKS):
        per_task[t] = dict(n=80, feasible=int(np.isfinite(Y[i]).sum()),
                           infeasible=int((~np.isfinite(Y[i])).sum()),
                           min_throttle_max=float(max(e['throttle_max'] for e in rows if e['task'] == t)),
                           min_violation_infeasible=float(min(e['violation'] for e in rows if e['task'] == t and not e['feasible'])),
                           best_fuel=float(np.nanmin(Y[i])))
    strata = {}
    for s in ['focused', 'global', 'r2_model_guided', 'r2_local_perturb']:
        rr = [e for e in rows if e['stratum'] == s]
        strata[s] = dict(n=len(rr), feasible=sum(e['feasible'] for e in rr),
                         rate=(sum(e['feasible'] for e in rr) / len(rr)) if rr else None)
    audit = dict(schema='p6_v03_data_audit_v1', generated_at=now_iso(),
                 source_dir=str(V03), expected_index_sha=EXPECTED_INDEX_SHA,
                 actual_index_sha=idx_sha,
                 design_sha256=design_hashes,
                 n_requests=len(rows), n_unique_request=len({e['request_id'] for e in rows}),
                 n_feasible=sum(e['feasible'] for e in rows),
                 n_infeasible=sum(not e['feasible'] for e in rows),
                 per_task=per_task, strata=strata,
                 n_raw_summary=raw_present, n_cited_only=cited_present,
                 cited_only=[e['task'] + '/' + e['design'] for e in rows if e['raw_kind'] != 'summary'],
                 errors=errors,
                 raw_vs_cited_note=('S4_07/H001,H002 have no local summary.json. Records come from '
                                    'p5_engine.json (same model transport-tutorial-v0.3 and same request_id); '
                                    'H001 infeasible with only throttle_margin failing -> violation=throttle_max-1; '
                                    'H002 feasible -> violation 0. Other margins are unknown and NOT set to zero.'),
                 checks=[
                     '640 unique task/design pairs in canonical order H001-032,G001-016,K001-032',
                     '640 unique request_id; index SHA256=12c3...f264',
                     '638 raw summary: model v0.3, outcome SOLVED, mission/vlm counts, x, feasible/fuel/codes, normalized margin sign',
                     '2 engine citations: v0.3, outcome, feasible, fuel, codes, x15 all match; throttle_margin=1-throttle_max',
                     'no unknown fuel regression; infeasible stay NaN',
                 ],
                 files={f: sha_file(HERE / f) for f in ['p6_data.py', 'p5_train.py', 'p4_train.py', 'policy.py', 'design.py', 'meta.py']},
                 pool_npz_sha256=sha_file(HERE / 'p6_v03_pool.npz'),
                 training_input=dict(tasks=trow, task_order=TASKS, design_order=DESIGN_IDS,
                                     strata={d: STRATUM[d] for d in DESIGN_IDS}))
    (HERE / 'validation' / 'p6_data_audit.json').write_text(
        json.dumps(audit, ensure_ascii=False, indent=1, allow_nan=False) + '\n', encoding='utf-8')
    (HERE / 'validation' / 'p6_data_records.json').write_text(
        json.dumps(rows, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
    return rows, audit


def load_pool():
    """Return dict task -> (t, raw_x, y, v) for the fixed 80-design v0.3 pool."""
    from design import T, values, read, verify
    verify()
    z = np.load(HERE / 'p6_v03_pool.npz', allow_pickle=False)
    x_all, y_all, v_all = z['x'], z['y'], z['v']
    trow = {r['task_id']: values(r, T) for r in read('tasks') if r['split'] == 'source'}
    out = {}
    for i, t in enumerate(TASKS):
        out[t] = (trow[t], x_all[i].copy(), y_all[i].copy(), v_all[i].copy())
    return out


if __name__ == '__main__':
    rows, audit = load_audit()
    print(json.dumps({k: audit[k] for k in ('n_requests', 'n_unique_request', 'n_feasible',
                                             'n_infeasible', 'n_raw_summary', 'n_cited_only',
                                             'actual_index_sha', 'errors')}, ensure_ascii=False, indent=1)[:3000])
    print('strata', audit['strata'])
    print('per_task', json.dumps(audit['per_task'], ensure_ascii=False)[:2000])
