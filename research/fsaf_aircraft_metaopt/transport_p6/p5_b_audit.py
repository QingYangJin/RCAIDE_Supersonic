"""Audit P5 B-line supplement-design diagnostics (p5_audit-like) and write validation/p5_b_*.json."""
import argparse, csv, hashlib, json, math, os, statistics, sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
from design import read, values, X, T, manifest
from p5_probe import proposals
from collect import metadata

VAL = ROOT / 'validation'
RUNROOT = ROOT / 'runs' / 'p5_b'
BATCH_ORDER = ['B1', 'B2', 'B3']
BATCH_TASKS = {'B1': ['S4_06', 'S4_07'], 'B2': ['S4_01', 'S4_02', 'S4_03', 'S4_04'],
               'B3': ['S4_05', 'S4_08']}
ALL_TASKS = [f'S4_{i:02}' for i in range(1, 9)]
STRATA = ['focused', 'global', 'paired_x15']
TARGET_FEASIBLE = 10


def now_iso():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def csha(o):
    return hashlib.sha256(json.dumps(o, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def qstats(vals):
    if not vals:
        return None
    a = sorted(float(v) for v in vals)
    n = len(a)
    def pct(p):
        k = (n - 1) * p
        lo = int(k); hi = min(lo + 1, n - 1)
        return a[lo] + (a[hi] - a[lo]) * (k - lo)
    return dict(n=n, sum=round(sum(a), 2), mean=round(statistics.mean(a), 2),
                median=round(statistics.median(a), 2), p90=round(pct(.9), 2), max=round(a[-1], 2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--batch', choices=BATCH_ORDER, required=True)
    ap.add_argument('--dry', action='store_true')
    a = ap.parse_args()

    plan = json.loads((VAL / 'p5_b_plan.json').read_text(encoding='utf-8'))
    jl = json.loads((VAL / 'p5_b_joblist.json').read_text(encoding='utf-8'))
    meta = metadata()
    fp = csha(meta)
    if fp != plan['metadata_fingerprint']:
        raise SystemExit('FINGERPRINT CHANGED: %s != %s' % (fp, plan['metadata_fingerprint']))
    tab = manifest()
    sha = json.loads((ROOT / 'tables' / 'sha256.json').read_text())
    if tab != sha or tab != plan['tables_manifest']:
        raise SystemExit('TABLE MANIFEST CHANGED')

    with (VAL / 'p5_designs.csv').open(encoding='utf-8-sig', newline='') as f:
        drows = list(csv.DictReader(f))
    design_ids = [r['design_id'] for r in drows]
    dstr = {r['design_id']: r['stratum'] for r in drows}
    lhs48 = [d for d in design_ids if dstr[d] != 'paired_x15']
    assert len(design_ids) == 51 and len(lhs48) == 48
    if hashlib.sha256((VAL / 'p5_designs.csv').read_bytes()).hexdigest() != plan['design_sha256']:
        raise SystemExit('p5_designs.csv changed')

    wings = {r['design_id']: values(r, X) for r in [*proposals(), *read('wings')] if r.get('use') != 'holdout'}
    tasks = {r['task_id']: values(r, T) for r in read('tasks') if r['split'] == 'source'}
    dby = {r['design_id']: r for r in drows}
    for d in design_ids:
        for k in X:
            if abs(wings[d][k] - float(dby[d][k])) > 1e-12:
                raise SystemExit('p5_designs vs proposals mismatch %s %s' % (d, k))

    job_index = {}
    for b in BATCH_ORDER:
        for j in jl['batches'][b]['jobs']:
            job_index[j['key']] = j
    assert len(job_index) == 401

    engine = json.loads((VAL / 'p5_engine.json').read_text())
    valid = [r for r in engine['records'] if r['outcome'] == 'SOLVED']
    cited = {}
    for r in valid:
        if r['design'] in design_ids:
            cited[(r['task'], r['design'])] = r
            if abs(float(r['x15']) - wings[r['design']]['x15']) > 1e-12:
                raise SystemExit('cited x15 mismatch')
        else:
            assert r['design'] == 'X093'
    assert len(cited) == 7
    cited_requests = {r['request'] for r in cited.values()}

    failures = []
    new = {}
    seen_req = {}
    for sp in sorted(RUNROOT.glob('*/summary.json')):
        key = sp.parent.name
        try:
            d = json.loads(sp.read_text(encoding='utf-8'))
            rec = d['record']
        except Exception as exc:
            failures.append(dict(key=key, error='bad summary json: %r' % exc))
            continue
        errs = []
        def chk(cond, msg):
            if not cond:
                errs.append(msg)
        if key not in job_index:
            errs.append('summary key not in job list')
            job = None
        else:
            job = job_index[key]
            chk(d.get('task_id') == job['task'], 'task_id mismatch')
            chk(d.get('design_id') == job['design'], 'design_id mismatch')
            chk(key == job['task'] + '_' + job['design'], 'key mismatch')
        t = d.get('task_id'); k = d.get('design_id')
        if t in tasks:
            chk(rec.get('task') == tasks[t], 'record.task mismatch')
        else:
            errs.append('task not source: %r' % t)
        if k in wings:
            chk(rec.get('x') == wings[k], 'record.x mismatch')
        else:
            errs.append('design not in allowed pool: %r' % k)
        chk(rec.get('model_version') == meta['model'], 'model_version mismatch')
        chk(d.get('metadata') == meta, 'metadata fingerprint mismatch')
        rid = rec.get('request_id')
        if rid in seen_req:
            errs.append('duplicate request_id with ' + seen_req[rid])
        elif rid in cited_requests:
            errs.append('request_id collides with cited upstream')
        seen_req[rid] = key
        out = rec.get('outcome')
        chk(out in ('SOLVED', 'ERROR'), 'unexpected outcome %r' % out)
        points_sha = None; ntraces = None; shape_ok = None
        if out == 'SOLVED':
            chk(rec.get('termination') == 'CONVERGED', 'termination != CONVERGED')
            pp = sp.with_name('points.json')
            chk(pp.exists(), 'missing points.json')
            traces = []
            if pp.exists():
                try:
                    traces = json.loads(pp.read_text(encoding='utf-8'))
                    points_sha = hashlib.sha256(pp.read_bytes()).hexdigest()
                except Exception as exc:
                    errs.append('bad points.json: %r' % exc)
            ntraces = len(traces)
            chk(ntraces == rec.get('n_mission_calls'), 'missions != len(traces)')
            chk(rec.get('vlm_calls') == 30 * ntraces, 'vlm != 30*traces')
            chk(all(len(z) == 112 for z in traces), 'trace length != 112')
            shape_ok = bool(traces) and all(len(Counter(z['tag'] for z in tr)) == 7 and
                          sorted(Counter(z['tag'] for z in tr).values()) == [16] * 7 for tr in traces)
            chk(shape_ok, 'trace tag structure != 7x16')
            chk(len(rec.get('history', [])) == ntraces, 'history len != traces')
            if traces and d.get('peaks'):
                peak = d['peaks'][-1]
                chk(peak == max(traces[-1], key=lambda z: z['throttle']), 'peak != max(last trace)')
                chk(math.isclose(peak['throttle'], rec['history'][-1]['throttle_max'], rel_tol=1e-9, abs_tol=1e-12),
                    'peak throttle != history throttle_max')
                chk(len(d['peaks']) == ntraces, 'peaks len != traces')
            else:
                errs.append('no traces/peaks for SOLVED')
            chk(rec.get('feasible') == (rec.get('objective_fuel_kg') is not None), 'feasible vs fuel')
            chk(rec.get('feasible') == (len(rec.get('failure_codes', [])) == 0), 'feasible vs codes')
        elif out == 'ERROR':
            chk(rec.get('termination') == 'EXCEPTION', 'ERROR termination != EXCEPTION')
        if errs:
            for e in errs:
                failures.append(dict(key=key, error=e))
        new[key] = dict(key=key, task=t, design=k, stratum=dstr.get(k), outcome=out,
                        feasible=bool(rec.get('feasible')), fuel_kg=rec.get('objective_fuel_kg'),
                        codes=rec.get('failure_codes') or [], request=rid,
                        wall_s=rec.get('wall_s'), missions=rec.get('n_mission_calls'),
                        vlm=rec.get('vlm_calls'), points_sha=points_sha, ntraces=ntraces,
                        termination=rec.get('termination'), error_type=rec.get('error_type'))

    def num(vals):
        return [float(v) for v in vals]
    pool_x1 = num([wings[d]['x1'] for d in design_ids])
    pool_x15 = num([wings[d]['x15'] for d in design_ids])
    def pmean(v): return sum(v) / len(v)
    def psd(v):
        m = pmean(v)
        return math.sqrt(sum((z - m) ** 2 for z in v) / len(v))
    px1m, px1s = pmean(pool_x1), psd(pool_x1)
    px15m, px15s = pmean(pool_x15), psd(pool_x15)
    pool_shares = {s: sum(1 for d in design_ids if dstr[d] == s) / len(design_ids) for s in STRATA}

    def cell(t, d):
        key = t + '_' + d
        if key in new:
            r = new[key]
            return dict(feasible=r['feasible'], source='new', codes=r['codes'])
        if (t, d) in cited:
            r = cited[(t, d)]
            return dict(feasible=bool(r['feasible']), source='cited', codes=r['codes'])
        return None

    def summarize(tasks_scope, jobs_scope):
        completed = sum(1 for j in jobs_scope if j['key'] in new)
        out_counts = Counter(new[j['key']]['outcome'] for j in jobs_scope if j['key'] in new)
        feasible_new = sum(1 for j in jobs_scope if new.get(j['key'], {}).get('feasible'))
        missing = [j['key'] for j in jobs_scope if j['key'] not in new]
        by_task = {}
        for t in tasks_scope:
            nt = [j for j in jobs_scope if j['task'] == t]
            done = sum(1 for j in nt if j['key'] in new)
            nf = sum(1 for j in nt if new.get(j['key'], {}).get('feasible'))
            ct = sum(1 for (tt, dd) in cited if tt == t)
            cf = sum(1 for (tt, dd), r in cited.items() if tt == t and r['feasible'])
            fl = sum(1 for d in lhs48 if cell(t, d) and cell(t, d)['feasible'])
            fp3 = sum(1 for d in design_ids if dstr[d] == 'paired_x15' and cell(t, d) and cell(t, d)['feasible'])
            ft = nf + cf
            by_task[t] = dict(expected_new=len(nt), completed_new=done, new_feasible=nf,
                              new_infeasible_solved=sum(1 for j in nt if j['key'] in new and new[j['key']]['outcome'] == 'SOLVED' and not new[j['key']]['feasible']),
                              new_error=sum(1 for j in nt if j['key'] in new and new[j['key']]['outcome'] == 'ERROR'),
                              cited_total=ct, cited_feasible=cf,
                              covered=done + ct, feasible_all51=ft,
                              feasible_rate_all51=round(ft / 51.0, 5),
                              feasible_lhs48=fl, feasible_rate_lhs48=round(fl / 48.0, 5),
                              gap_lhs48=max(0, TARGET_FEASIBLE - fl),
                              target10_lhs48=fl >= TARGET_FEASIBLE,
                              feasible_paired3=fp3,
                              strata={s: dict(n=sum(1 for d in design_ids if dstr[d] == s),
                                              new_done=sum(1 for d in design_ids if dstr[d] == s and (t + '_' + d) in new),
                                              new_feasible=sum(1 for d in design_ids if dstr[d] == s and new.get(t + '_' + d, {}).get('feasible')),
                                              cited_feasible=sum(1 for d in design_ids if dstr[d] == s and cited.get((t, d), {}).get('feasible')),
                                              feasible=sum(1 for d in design_ids if dstr[d] == s and cell(t, d) and cell(t, d)['feasible']),
                                              rate=round(sum(1 for d in design_ids if dstr[d] == s and cell(t, d) and cell(t, d)['feasible']) / max(1, sum(1 for d in design_ids if dstr[d] == s)), 5))
                                      for s in STRATA})
            F = [d for d in design_ids if cell(t, d) and cell(t, d)['feasible']]
            nF = len(F)
            if nF:
                sf = {s: sum(1 for d in F if dstr[d] == s) / nF for s in STRATA}
                tvd = 0.5 * sum(abs(sf[s] - pool_shares[s]) for s in STRATA)
                fx1 = num([wings[d]['x1'] for d in F]); fx15 = num([wings[d]['x15'] for d in F])
                smd1 = (pmean(fx1) - px1m) / px1s if px1s else None
                smd15 = (pmean(fx15) - px15m) / px15s if px15s else None
                by_task[t]['coverage_bias'] = dict(
                    n_feasible=nF, share_feasible=sf, tvd=round(tvd, 4),
                    rate_H=round(by_task[t]['strata']['focused']['rate'], 5),
                    rate_G=round(by_task[t]['strata']['global']['rate'], 5),
                    rate_H_minus_G_pp=round(100 * (by_task[t]['strata']['focused']['rate'] - by_task[t]['strata']['global']['rate']), 2),
                    smd_x1=round(smd1, 4), smd_x15=round(smd15, 4),
                    mean_x1=round(pmean(fx1), 3), mean_x15=round(pmean(fx15), 5),
                    range_x1=[round(min(fx1), 3), round(max(fx1), 3)],
                    range_x15=[round(min(fx15), 5), round(max(fx15), 5)])
            else:
                by_task[t]['coverage_bias'] = dict(n_feasible=0, tvd=None, note='no feasible design')

        by_stratum = {}
        for s in STRATA:
            dss = [d for d in design_ids if dstr[d] == s]
            nd = sum(1 for t in tasks_scope for d in dss if (t + '_' + d) in new)
            nf = sum(1 for t in tasks_scope for d in dss if new.get(t + '_' + d, {}).get('feasible'))
            cf = sum(1 for t in tasks_scope for d in dss if cited.get((t, d), {}).get('feasible'))
            by_stratum[s] = dict(n_designs=len(dss), new_done=nd, new_feasible=nf,
                                 cited_feasible=cf, feasible=nf + cf,
                                 rate=round((nf + cf) / (len(dss) * len(tasks_scope)), 5))

        if tasks_scope:
            per_d = {d: sum(1 for t in tasks_scope if cell(t, d) and cell(t, d)['feasible']) for d in design_ids}
            common = [d for d in design_ids if per_d[d] == len(tasks_scope)]
            common_lhs = [d for d in common if dstr[d] != 'paired_x15']
            byk = {str(k): sum(1 for d in design_ids if per_d[d] == k) for k in range(len(tasks_scope) + 1)}
            common_feasible = dict(tasks=tasks_scope, n_tasks=len(tasks_scope),
                                   count_all51=len(common), count_lhs48=len(common_lhs),
                                   designs=common, designs_lhs48=common_lhs, counts_by_k=byk)
        else:
            common_feasible = None

        def hist(keys):
            c = Counter()
            for k in keys:
                for z in (new.get(k, {}).get('codes') or []):
                    c[z] += 1
            return dict(c)
        bkeys = [j['key'] for j in jobs_scope]
        ckeys = [tt + '_' + dd for (tt, dd) in cited if tt in tasks_scope]
        failure_codes = dict(new_scope=hist(bkeys), cited_in_pool=hist(ckeys))

        mm = dict(new_missions=sum(new.get(j['key'], {}).get('missions') or 0 for j in jobs_scope),
                  new_vlm=sum(new.get(j['key'], {}).get('vlm') or 0 for j in jobs_scope),
                  cited_missions=sum(cited[(tt, dd)]['missions'] for (tt, dd) in cited if tt in tasks_scope),
                  cited_vlm=sum(cited[(tt, dd)]['vlm'] for (tt, dd) in cited if tt in tasks_scope))
        walls = [new[j['key']]['wall_s'] for j in jobs_scope if j['key'] in new and new[j['key']]['wall_s'] is not None]
        cwalls = [cited[(tt, dd)]['wall_s'] for (tt, dd) in cited if tt in tasks_scope]
        timing = dict(new_wall_s=qstats(walls), cited_wall_s=qstats(cwalls))

        return dict(tasks=tasks_scope, expected_new_jobs=len(jobs_scope), completed_new=completed,
                    missing=len(missing), missing_keys=missing, outcome_counts=dict(out_counts),
                    feasible_new=feasible_new, cited_in_pool=sum(1 for (tt, dd) in cited if tt in tasks_scope),
                    cited_feasible=sum(1 for (tt, dd), r in cited.items() if tt in tasks_scope and r['feasible']),
                    feasible_all51=sum(1 for t in tasks_scope for d in design_ids if cell(t, d) and cell(t, d)['feasible']),
                    covered_pairs=sum(1 for t in tasks_scope for d in design_ids if cell(t, d) is not None),
                    total_pairs=51 * len(tasks_scope),
                    by_task=by_task, by_stratum=by_stratum, common_feasible=common_feasible,
                    failure_codes=failure_codes, mission_vlm=mm, timing=timing)

    bi = BATCH_ORDER.index(a.batch)
    done_batches = BATCH_ORDER[:bi + 1]
    cum_tasks = [t for t in ALL_TASKS if any(t in BATCH_TASKS[b] for b in done_batches)]
    cum_jobs = [j for b in done_batches for j in jl['batches'][b]['jobs']]
    batch_jobs = jl['batches'][a.batch]['jobs']
    bs = summarize(BATCH_TASKS[a.batch], batch_jobs)
    cs = summarize(cum_tasks, cum_jobs)

    states = []
    for sp in sorted((RUNROOT / '_logs').glob('*/state.json')):
        st = json.loads(sp.read_text(encoding='utf-8'))
        if str(st.get('tag', '')).split('_')[0] == a.batch:
            states.append(st)
    runtime = dict(states=[dict(tag=s.get('tag'), started_at=s.get('started_at'), finished_at=s.get('finished_at'),
                             requested_workers=s.get('requested_workers'), pending_at_start=s.get('pending_at_start'),
                             completed_new=s.get('completed_new'), feasible_new=s.get('feasible_new'),
                             outcomes=s.get('outcomes'), wall_s=s.get('wall_s'),
                             memory_at_start_mb=s.get('memory_at_start_mb'), memory_min_mb=s.get('memory_min_mb'),
                             memory_median_mb=s.get('memory_median_mb'), memory_max_mb=s.get('memory_max_mb'),
                             memory_samples=s.get('memory_samples'), stop_reason=s.get('stop_reason'),
                             note=s.get('note')) for s in states])
    if states:
        runtime['first_started_at'] = min(s.get('started_at') or '' for s in states)
        runtime['last_finished_at'] = max(s.get('finished_at') or '' for s in states)
        runtime['workers_used'] = [s.get('requested_workers') for s in states]
        runtime['wall_s_total'] = round(sum(s.get('wall_s') or 0 for s in states), 1)
        mins = [s.get('memory_min_mb') for s in states if s.get('memory_min_mb') is not None]
        mx = [s.get('memory_max_mb') for s in states if s.get('memory_max_mb') is not None]
        if mins: runtime['memory_min_mb'] = min(mins)
        if mx: runtime['memory_max_mb'] = max(mx)

    audit = dict(passed=(len(failures) == 0 and cs['missing'] == 0),
                 n_new_summaries=len(new), n_expected_new_cumulative=len(cum_jobs),
                 missing_cumulative=cs['missing'], missing_batch=bs['missing'],
                 failures=failures[:200], n_failures=len(failures),
                 fingerprint=fp, metadata_matches=True, tables_manifest_unchanged=True,
                 duplicate_request_ids=len(seen_req) - len(set(seen_req)),
                 checks=['task/x vs tables+designs', 'request_id unique',
                         'SOLVED: CONVERGED, vlm=30*traces, missions=len(traces), 112 pts, peak=max(last trace)',
                         'peak throttle=history[-1].throttle_max, feasible<->fuel<->codes',
                         'points.json sha256 recorded', 'summary metadata==current fingerprint',
                         'tables manifest==sha256.json', 'designs from p5_designs only (no holdout)',
                         'tasks source only'],
                 note='p5_audit.py logic applied to new p5_b runs; cited upstream records checked for x15/model only (upstream lacks full x/points)')

    ta = dict(criterion='each covered source task >=10 feasible in LHS supplement pool H+G (48 designs); 51-pool reported separately',
              by_task={t: dict(feasible_lhs48=cs['by_task'][t]['feasible_lhs48'],
                               gap_lhs48=cs['by_task'][t]['gap_lhs48'],
                               met_lhs48=cs['by_task'][t]['target10_lhs48'],
                               feasible_all51=cs['by_task'][t]['feasible_all51'],
                               met_all51=cs['by_task'][t]['feasible_all51'] >= TARGET_FEASIBLE) for t in cum_tasks})
    ta['tasks_meeting_lhs48'] = [t for t in cum_tasks if ta['by_task'][t]['met_lhs48']]
    ta['tasks_not_meeting_lhs48'] = [t for t in cum_tasks if not ta['by_task'][t]['met_lhs48']]
    ta['all_covered_tasks_meet_lhs48'] = not ta['tasks_not_meeting_lhs48']
    ta['min_feasible_lhs48'] = min(cs['by_task'][t]['feasible_lhs48'] for t in cum_tasks)
    ta['common_feasible_all_tasks'] = cs['common_feasible']['count_all51']
    ta['common_feasible_all_tasks_lhs48'] = cs['common_feasible']['count_lhs48']

    ref = dict(old_uniform_lhs_reference=plan['old_uniform_lhs_reference'],
               note='定向补充诊断与原均匀 LHS 参照分开报告，不混池；原 LHS 参照来自 validation/p4_coverage_v03.json 的 8 个 cover 设计 × 8 任务（64 请求/39 可行）')

    out = dict(schema='p5_b_audit_v1', generated_at=now_iso(), batch=a.batch,
               batch_tasks=BATCH_TASKS[a.batch], cumulative_tasks=cum_tasks,
               plan_frozen_at=plan['frozen_at'], fingerprint=fp,
               batch_summary=bs, cumulative_summary=cs, target=ta, audit=audit,
               runtime=runtime, references=ref)

    if a.dry:
        print('DRY:', json.dumps(dict(batch=a.batch, batch_outcomes=bs['outcome_counts'],
              batch_feasible=bs['feasible_new'], cum_completed=cs['completed_new'],
              cum_missing=cs['missing'], failures=len(failures), passed=audit['passed'],
              per_task={t: (cs['by_task'][t]['feasible_lhs48'], cs['by_task'][t]['feasible_all51']) for t in cum_tasks}),
              ensure_ascii=False))
        return

    fn = 'p5_b_batch%s.json' % a.batch[1:]
    (VAL / fn).write_text(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    (VAL / 'p5_b_audit.json').write_text(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print('WROTE', fn, 'passed', audit['passed'], 'n_new', len(new), 'failures', len(failures))
    print('BATCH', json.dumps(dict(completed=bs['completed_new'], feasible=bs['feasible_new'],
          outcomes=bs['outcome_counts'], missing=bs['missing']), ensure_ascii=False))
    print('CUM', json.dumps(dict(completed=cs['completed_new'], feasible=cs['feasible_new'],
          outcomes=cs['outcome_counts'], missing=cs['missing'],
          per_task={t: cs['by_task'][t]['feasible_lhs48'] for t in cum_tasks},
          common=cs['common_feasible']['count_all51']), ensure_ascii=False))


if __name__ == '__main__':
    main()
