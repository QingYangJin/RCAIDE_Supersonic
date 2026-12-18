"""Finalize P5 B-line artifacts: records ledger, resources, markdown report."""
import csv, hashlib, json, os, statistics, sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
VAL = ROOT / 'validation'
RUNROOT = ROOT / 'runs' / 'p5_b'


def now_iso():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def rj(p):
    return json.loads(p.read_text(encoding='utf-8'))


def main():
    plan = rj(VAL / 'p5_b_plan.json')
    jl = rj(VAL / 'p5_b_joblist.json')
    with (VAL / 'p5_designs.csv').open(encoding='utf-8-sig', newline='') as f:
        drows = list(csv.DictReader(f))
    dstr = {r['design_id']: r['stratum'] for r in drows}
    didx = {r['design_id']: i for i, r in enumerate(drows)}
    torder = [f'S4_{i:02}' for i in range(1, 9)]

    rows = []
    for sp in sorted(RUNROOT.glob('*/summary.json')):
        d = rj(sp); rec = d['record']
        pp = sp.with_name('points.json')
        rows.append(dict(task=d['task_id'], design=d['design_id'], stratum=dstr.get(d['design_id']),
                         source='new_p5_b', outcome=rec['outcome'], feasible=bool(rec['feasible']),
                         fuel_kg=rec.get('objective_fuel_kg'), codes=rec.get('failure_codes') or [],
                         request_id=rec.get('request_id'), wall_s=rec.get('wall_s'),
                         n_mission_calls=rec.get('n_mission_calls'), vlm_calls=rec.get('vlm_calls'),
                         x1=float(next(r for r in drows if r['design_id'] == d['design_id'])['x1']),
                         x15=float(next(r for r in drows if r['design_id'] == d['design_id'])['x15']),
                         throttle_max=(rec.get('history') or [{}])[-1].get('throttle_max'),
                         peak_margin_N=(d.get('peaks') or [{}])[-1].get('margin_N'),
                         peak_tag=(d.get('peaks') or [{}])[-1].get('tag'),
                         points_sha256=hashlib.sha256(pp.read_bytes()).hexdigest() if pp.exists() else None))
    engine = rj(VAL / 'p5_engine.json')
    for r in engine['records']:
        if r['outcome'] == 'SOLVED' and r['design'] in dstr:
            rows.append(dict(task=r['task'], design=r['design'], stratum=dstr[r['design']],
                             source='upstream_v03_cited', outcome=r['outcome'], feasible=bool(r['feasible']),
                             fuel_kg=r.get('fuel_kg'), codes=r.get('codes') or [],
                             request_id=r.get('request'), wall_s=r.get('wall_s'),
                             n_mission_calls=r.get('missions'), vlm_calls=r.get('vlm'),
                             x1=float(next(x for x in drows if x['design_id'] == r['design'])['x1']),
                             x15=float(next(x for x in drows if x['design_id'] == r['design'])['x15']),
                             throttle_max=(r.get('peak') or {}).get('throttle'),
                             peak_margin_N=(r.get('peak') or {}).get('margin_N'),
                             peak_tag=(r.get('peak') or {}).get('tag'),
                             points_sha256=None))
    rows.sort(key=lambda z: (torder.index(z['task']) if z['task'] in torder else 99, didx.get(z['design'], 99)))
    rec_out = dict(schema='p5_b_records_v1', generated_at=now_iso(),
                   n_new=sum(1 for r in rows if r['source'] == 'new_p5_b'),
                   n_cited=sum(1 for r in rows if r['source'] == 'upstream_v03_cited'), rows=rows)
    (VAL / 'p5_b_records.json').write_text(json.dumps(rec_out, ensure_ascii=False, indent=1, allow_nan=False) + '\n', encoding='utf-8')

    runs = []
    for sp in sorted((RUNROOT / '_logs').glob('*/state.json')):
        st = rj(sp)
        mp = sp.parent / 'memory.jsonl'
        avail = []
        if mp.exists():
            for ln in mp.read_text(encoding='utf-8').splitlines():
                try:
                    o = json.loads(ln)
                    if 'avail_mb' in o: avail.append(o['avail_mb'])
                except Exception:
                    pass
        runs.append(dict(tag=st.get('tag'), batch=st.get('batch'), note=st.get('note'),
                         started_at=st.get('started_at'), finished_at=st.get('finished_at'),
                         wall_s=st.get('wall_s'), requested_workers=st.get('requested_workers'),
                         pending_at_start=st.get('pending_at_start'), completed_new=st.get('completed_new'),
                         feasible_new=st.get('feasible_new'), outcomes=st.get('outcomes'),
                         memory_at_start_mb=st.get('memory_at_start_mb'),
                         memory_min_mb=st.get('memory_min_mb'), memory_median_mb=st.get('memory_median_mb'),
                         memory_max_mb=st.get('memory_max_mb'),
                         memory_sample_n=len(avail), memory_sample_min=min(avail) if avail else None,
                         memory_sample_max=max(avail) if avail else None, stop_reason=st.get('stop_reason')))
    res_out = dict(schema='p5_b_resources_v1', generated_at=now_iso(),
                   total_memory_mb=31796.3,
                   pre_run_get_counter=dict(avail_mb_1218=19066, avail_mb_1219=18178, avail_mb_1221=17657),
                   note='Get-Counter \\Memory\\Available MBytes used before launch; runner sampled GlobalMemoryStatusEx.avail_mb about every 10-15 s.',
                   runs=runs)
    (VAL / 'p5_b_resources.json').write_text(json.dumps(res_out, ensure_ascii=False, indent=1, allow_nan=False) + '\n', encoding='utf-8')
    print('wrote records', rec_out['n_new'], rec_out['n_cited'], 'runs', len(runs))


if __name__ == '__main__':
    main()
