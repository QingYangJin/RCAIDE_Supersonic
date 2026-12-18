"""Freeze P5 B-line pre-registered batch plan and job list (before any diagnostic run)."""
import csv, hashlib, json, os, sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
from collect import metadata
from design import manifest, read


def csha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def main():
    now = datetime.now().astimezone().isoformat(timespec='seconds')
    meta = metadata()
    fp = csha(meta)
    tab = manifest()
    sha = json.loads((ROOT / 'tables' / 'sha256.json').read_text())
    assert tab == sha, 'table manifest mismatch'

    with (ROOT / 'validation' / 'p5_designs.csv').open(encoding='utf-8-sig', newline='') as f:
        drow = list(csv.DictReader(f))
    design_order = [r['design_id'] for r in drow]
    dmap = {r['design_id']: r for r in drow}
    assert len(drow) == 51 and len(dmap) == 51
    strata = Counter(r['stratum'] for r in drow)
    assert strata == {'focused': 32, 'global': 16, 'paired_x15': 3}, strata

    source_all = [r['task_id'] for r in read('tasks') if r['split'] == 'source']
    assert len(source_all) == 32, len(source_all)
    source = [f'S4_{i:02}' for i in range(1, 9)]
    assert set(source) <= set(source_all)

    engine = json.loads((ROOT / 'validation' / 'p5_engine.json').read_text())
    valid = [r for r in engine['records'] if r['outcome'] == 'SOLVED']
    assert len(valid) == 8, len(valid)
    reused, outside = [], []
    for r in valid:
        assert r['model'] == meta['model'], (r['task'], r['design'], r['model'])
        if r['design'] in dmap:
            assert abs(float(dmap[r['design']]['x15']) - r['x15']) < 1e-12
            reused.append({k: r.get(k) for k in ('task', 'design', 'request', 'outcome', 'feasible', 'fuel_kg', 'codes', 'wall_s', 'missions', 'vlm', 'x15')})
        else:
            outside.append({k: r.get(k) for k in ('task', 'design', 'request', 'outcome', 'feasible', 'fuel_kg', 'codes', 'wall_s', 'missions', 'vlm', 'x15')})
    assert len(reused) == 7 and len(outside) == 1 and outside[0]['design'] == 'X093'
    reused_keys = {f"{r['task']}_{r['design']}" for r in reused}

    batch_tasks = {
        'B1': ['S4_06', 'S4_07'],
        'B2': ['S4_01', 'S4_02', 'S4_03', 'S4_04'],
        'B3': ['S4_05', 'S4_08'],
    }
    alljobs = []
    batches = {}
    seq = 0
    for b in ('B1', 'B2', 'B3'):
        tasks = batch_tasks[b]
        jobs = []
        for d in design_order:
            for t in tasks:
                key = f'{t}_{d}'
                if key in reused_keys:
                    continue
                seq += 1
                jobs.append(dict(seq=seq, key=key, task=t, design=d,
                                 stratum=dmap[d]['stratum'], out_dir=f'runs/p5_b/{key}'))
        batches[b] = dict(tasks=tasks, n_new=len(jobs), first_key=jobs[0]['key'] if jobs else None,
                          last_key=jobs[-1]['key'] if jobs else None, jobs=jobs)
        alljobs += jobs
    assert [batches[b]['n_new'] for b in ('B1', 'B2', 'B3')] == [95, 204, 102], [batches[b]['n_new'] for b in ('B1', 'B2', 'B3')]
    assert seq == 401 and len({j['key'] for j in alljobs}) == 401
    assert not (set(j['key'] for j in alljobs) & reused_keys)

    joblist = dict(frozen_at=now, design_file='validation/p5_designs.csv',
                   design_sha256=hashlib.sha256((ROOT / 'validation' / 'p5_designs.csv').read_bytes()).hexdigest(),
                   design_order=design_order, source_tasks=source,
                   design_strata=dict(strata), reused_upstream_in_pool=reused,
                   upstream_out_of_pool=outside, batches=batches, total_new_jobs=seq,
                   pilot=batches['B1']['jobs'][0]['key'])

    cov = json.loads((ROOT / 'validation' / 'p4_coverage_v03.json').read_text())
    cov_by_task = {t: int(cov['by_task'].get(t, 0)) for t in source}
    assert cov_by_task == {'S4_01': 7, 'S4_02': 7, 'S4_03': 6, 'S4_04': 4, 'S4_05': 8, 'S4_06': 1, 'S4_07': 0, 'S4_08': 6}
    plan = dict(frozen_at=now, workdir=str(ROOT), python=sys.executable,
                metadata_fingerprint=fp, metadata=meta, tables_manifest=tab,
                design_file='validation/p5_designs.csv',
                design_sha256=joblist['design_sha256'], n_designs=51,
                design_strata=dict(strata), source_tasks=source,
                upstream_reuse=dict(n_valid=len(valid), in_pool=len(reused), out_of_pool=len(outside),
                                    reused_keys=sorted(reused_keys), note='p5_engine.json valid=SOLVED; x15 matched; full x not recorded upstream'),
                batch_order=['B1', 'B2', 'B3'],
                batch_job_counts={b: batches[b]['n_new'] for b in ('B1', 'B2', 'B3')},
                total_new_jobs=seq, total_covered_after_all=51 * 8,
                target_min_feasible_per_task_lhs48=10,
                old_uniform_lhs_reference=dict(source='validation/p4_coverage_v03.json', designs=8, requests=64,
                                               feasible=int(cov['feasible']), by_task=cov_by_task,
                                               note='cited only; not mixed into targeted diagnostics'),
                stop_rules=dict(memory_low_mb=7000, memory_pause_mb=4000, job_timeout_s=900,
                                stop_if_b1_both_tasks_zero_feasible=True),
                definitions=dict(common_feasible='|{d: for all t in S feasible(t,d)}|',
                                 target_scope='LHS supplements H+G (48 designs); 51-pool secondary',
                                 tvd='0.5*sum_s |share_feasible(s)-share_pool(s)|',
                                 smd='(mean_feasible-mean_pool)/sd_pool (population sd over 51 designs)',
                                 failure_codes='verbatim record failure_codes histogram; ERROR and SOLVED-infeasible separate'),
                pilot=joblist['pilot'])

    for name, obj in [('p5_b_joblist.json', joblist), ('p5_b_plan.json', plan)]:
        with (ROOT / 'validation' / name).open('w', encoding='utf-8') as f:
            f.write(json.dumps(obj, ensure_ascii=False, indent=2) + '\n')
    print('frozen_at', now)
    print('fingerprint', fp)
    print('batch counts', plan['batch_job_counts'], 'total', seq)
    print('pilot', joblist['pilot'])
    print('reused', sorted(reused_keys))


if __name__ == '__main__':
    main()
