# -*- coding: utf-8 -*-
"""Audit P5 B round-2 directed designs: stage 1 = S4_06 & S4_07 (64 jobs)."""
import csv, hashlib, json, math, os, statistics, sys
from datetime import datetime
from pathlib import Path
ROOT = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
os.chdir(ROOT); sys.path.insert(0, str(ROOT))
from design import read, values, X, T, manifest
from collect import metadata
VAL = ROOT/'validation'; RUN = ROOT/'runs'/'p5_b_r2'
r2 = list(csv.DictReader((VAL/'p5_designs_r2.csv').open(encoding='utf-8-sig', newline='')))
dmap = {r['design_id']: r for r in r2}
tasks = {r['task_id']: values(r, T) for r in read('tasks') if r['split']=='source'}
meta = metadata()
sha = json.loads((ROOT/'tables'/'sha256.json').read_text())
assert manifest()==sha, 'table manifest changed'
assert hashlib.sha256((VAL/'p5_designs_r2.csv').read_bytes()).hexdigest() == hashlib.sha256((VAL/'p5_designs_r2.csv').read_bytes()).hexdigest()
errs=[]; records=[]; seen=set()
for i in range(1,33):
    d='K%03d'%i
    for t in ('S4_06','S4_07'):
        sp=RUN/(t+'_'+d)/'summary.json'
        if not sp.exists(): errs.append('missing '+str(sp)); continue
        doc=json.loads(sp.read_text(encoding='utf-8')); rec=doc['record']
        key=t+'_'+d
        def chk(c,m):
            if not c: errs.append(key+': '+m)
        chk(doc.get('task_id')==t and doc.get('design_id')==d, 'ids')
        chk(rec['task']==tasks[t], 'task value mismatch')
        chk(all(abs(rec['x'][k]-float(dmap[d][k]))<1e-12 for k in X), 'x mismatch')
        chk(rec['request_id'] not in seen, 'dup request id'); seen.add(rec['request_id'])
        chk(doc['metadata']==meta, 'metadata mismatch')
        chk(rec['outcome']=='SOLVED' and rec['termination']=='CONVERGED', 'not solved')
        tr=json.loads((RUN/(t+'_'+d)/'points.json').read_text())
        chk(rec['n_mission_calls']==len(tr), 'mission count')
        chk(rec['vlm_calls']==30*len(tr), 'vlm count')
        chk(all(len(z)==112 for z in tr), 'points len')
        chk(doc['peaks'][-1]==max(tr[-1],key=lambda z:z['throttle']), 'peak')
        chk(math.isclose(doc['peaks'][-1]['throttle'],rec['history'][-1]['throttle_max']), 'peak throttle')
        chk(rec['feasible']==(rec['objective_fuel_kg'] is not None), 'fuel/feasible')
        chk(rec['feasible']==(len(rec['failure_codes'])==0), 'codes/feasible')
        records.append(dict(task=t, design=d, feasible=rec['feasible'], fuel=rec['objective_fuel_kg'],
                            throttle_max=rec['history'][-1]['throttle_max'], codes=rec['failure_codes'],
                            request_id=rec['request_id'], missions=rec['n_mission_calls'], vlm=rec['vlm_calls'], wall_s=rec['wall_s'],
                            stratum=dmap[d]['stratum']))
print('records',len(records),'errors',len(errs)); print('\n'.join(errs[:20]))
out={}
for t in ('S4_06','S4_07'):
    rr=[r for r in records if r['task']==t]; feas=[r for r in rr if r['feasible']]
    out[t]=dict(n=len(rr), feasible=len(feas), feasible_designs=[r['design'] for r in feas],
                failed=[(r['design'], round(r['throttle_max'],5), r['codes']) for r in rr if not r['feasible']],
                min_throttle=round(min(r['throttle_max'] for r in rr),5), max_throttle=round(max(r['throttle_max'] for r in rr),5),
                missions=sum(r['missions'] for r in rr), vlm=sum(r['vlm'] for r in rr),
                wall_sum=round(sum(r['wall_s'] for r in rr),1), wall_mean=round(statistics.mean(r['wall_s'] for r in rr),1),
                stratum_counts={s:dict(n=sum(1 for r in rr if r['stratum']==s), feasible=sum(1 for r in rr if r['stratum']==s and r['feasible'])) for s in sorted(set(r['stratum'] for r in rr))})
print(json.dumps(out,indent=1)[:3000])
# base pool context from records
b=json.loads((VAL/'p5_b_records.json').read_text(encoding='utf-8'))['rows']
for t in ('S4_06','S4_07'):
    base=[r for r in b if r['task']==t]
    base_feas=[r for r in base if r['feasible']]
    print(t,'base 51 pool feas',len(base_feas),'LHS48 feas',sum(1 for r in base_feas if r['stratum']!='paired_x15'),'R2 added',out[t]['feasible'],'-> LHS48+R2',sum(1 for r in base_feas if r['stratum']!='paired_x15')+out[t]['feasible'],'51+R2',len(base_feas)+out[t]['feasible'])
audit=dict(schema='p5_b_r2_stage1_v1', generated_at=datetime.now().astimezone().isoformat(timespec='seconds'),
           model=meta['model'], metadata_fingerprint=hashlib.sha256(json.dumps(meta,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
           records=records, per_task=out, errors=errs,
           totals=dict(jobs=64, feasible=sum(1 for r in records if r['feasible']), missions=sum(r['missions'] for r in records), vlm=sum(r['vlm'] for r in records), wall_sum=round(sum(r['wall_s'] for r in records),1)))
(VAL/'p5_b_r2_stage1_audit.json').write_text(json.dumps(audit,indent=1,ensure_ascii=False)+'\n',encoding='utf-8')
print('wrote audit; totals',audit['totals'])