# -*- coding: utf-8 -*-
"""Final audit P5 B round-2: K001-K032 x 8 source tasks = 256 jobs."""
import csv, hashlib, json, math, os, statistics, sys
from collections import Counter
from datetime import datetime
from pathlib import Path
ROOT = Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
os.chdir(ROOT); sys.path.insert(0, str(ROOT))
from design import read, values, X, T, manifest
from collect import metadata
VAL = ROOT/'validation'; RUN = ROOT/'runs'/'p5_b_r2'
tasks = [f'S4_{i:02}' for i in range(1,9)]
r2 = list(csv.DictReader((VAL/'p5_designs_r2.csv').open(encoding='utf-8-sig', newline='')))
dmap = {r['design_id']: r for r in r2}
tvals = {r['task_id']: values(r, T) for r in read('tasks') if r['split']=='source'}
meta = metadata(); sha = json.loads((ROOT/'tables'/'sha256.json').read_text())
assert manifest()==sha, 'table manifest changed'
errs=[]; records=[]; seen=set()
for t in tasks:
  for i in range(1,33):
    d='K%03d'%i; sp=RUN/(t+'_'+d)/'summary.json'; key=t+'_'+d
    if not sp.exists(): errs.append('missing '+key); continue
    doc=json.loads(sp.read_text(encoding='utf-8')); rec=doc['record']
    def chk(c,m):
      if not c: errs.append(key+': '+m)
    chk(doc.get('task_id')==t and doc.get('design_id')==d, 'ids')
    chk(rec['task']==tvals[t], 'task value mismatch')
    chk(all(abs(rec['x'][k]-float(dmap[d][k]))<1e-12 for k in X), 'x mismatch')
    chk(rec['request_id'] not in seen, 'dup request id'); seen.add(rec['request_id'])
    chk(doc['metadata']==meta, 'metadata mismatch')
    chk(rec['outcome']=='SOLVED' and rec['termination']=='CONVERGED', 'not solved: '+rec['outcome'])
    tr=json.loads((RUN/(t+'_'+d)/'points.json').read_text())
    chk(rec['n_mission_calls']==len(tr), 'mission count')
    chk(rec['vlm_calls']==30*len(tr), 'vlm count')
    chk(all(len(z)==112 for z in tr), 'points len')
    chk(doc['peaks'][-1]==max(tr[-1],key=lambda z:z['throttle']), 'peak')
    chk(math.isclose(doc['peaks'][-1]['throttle'],rec['history'][-1]['throttle_max']), 'peak throttle')
    chk(rec['feasible']==(rec['objective_fuel_kg'] is not None), 'fuel/feasible')
    chk(rec['feasible']==(len(rec['failure_codes'])==0), 'codes/feasible')
    records.append(dict(task=t, design=d, stratum=dmap[d]['stratum'], feasible=rec['feasible'],
         fuel_kg=rec['objective_fuel_kg'], throttle_max=rec['history'][-1]['throttle_max'],
         codes=rec['failure_codes'], request_id=rec['request_id'], missions=rec['n_mission_calls'],
         vlm=rec['vlm_calls'], wall_s=rec['wall_s']))
print('records',len(records),'errors',len(errs)); print('\n'.join(errs[:20]))
base=json.loads((VAL/'p5_b_records.json').read_text(encoding='utf-8'))['rows']
per={}
for t in tasks:
  rr=[r for r in records if r['task']==t]; ff=[r for r in rr if r['feasible']]
  b=[r for r in base if r['task']==t]; bf=[r for r in b if r['feasible']]
  per[t]=dict(r2_n=len(rr), r2_feasible=len(ff), r2_feasible_designs=[r['design'] for r in ff],
    r2_failed=dict(Counter(r['design'] for r in rr if not r['feasible'])), r2_codes=dict(Counter(c for r in rr for c in r['codes'])),
    r2_throttle_min=round(min(r['throttle_max'] for r in rr),5), r2_throttle_max=round(max(r['throttle_max'] for r in rr),5),
    base51_feasible=len(bf), base_lhs48_feasible=sum(1 for r in bf if r['stratum']!='paired_x15'),
    lhs48_plus_r2=sum(1 for r in bf if r['stratum']!='paired_x15')+len(ff), pool51_plus_r2=len(bf)+len(ff),
    r2_missions=sum(r['missions'] for r in rr), r2_vlm=sum(r['vlm'] for r in rr), r2_wall_s=round(sum(r['wall_s'] for r in rr),1),
    r2_by_stratum={s:dict(n=sum(1 for r in rr if r['stratum']==s), feasible=sum(1 for r in rr if r['stratum']==s and r['feasible'])) for s in ('r2_model_guided','r2_local_perturb')})
feas=set((r['task'],r['design']) for r in records if r['feasible'])
common_k=[r['design_id'] for r in r2 if all((t,r['design_id']) in feas for t in tasks)]
base_feas=set((r['task'],r['design']) for r in base if r['feasible'])
common_base=[d for d in sorted({r['design'] for r in base}) if all((t,d) in base_feas for t in tasks)]
cnt=Counter(sum(1 for t in tasks if (t,r['design_id']) in feas) for r in r2)
tot=dict(jobs=len(records), feasible=sum(1 for r in records if r['feasible']), missions=sum(r['missions'] for r in records), vlm=sum(r['vlm'] for r in records), wall_s=round(sum(r['wall_s'] for r in records),1), wall_mean=round(statistics.mean(r['wall_s'] for r in records),2), wall_median=round(statistics.median(r['wall_s'] for r in records),2))
audit=dict(schema='p5_b_r2_audit_v1', generated_at=datetime.now().astimezone().isoformat(timespec='seconds'), model=meta['model'],
  design_sha256=hashlib.sha256((VAL/'p5_designs_r2.csv').read_bytes()).hexdigest(),
  n_designs=32, n_tasks=8, totals=tot, errors=errs, per_task=per,
  common_feasible_all8=dict(k_designs=common_k, k_count=len(common_k), base51=common_base, union_count=len(set(common_k)|set(common_base)), union=sorted(set(common_k)|set(common_base))),
  k_counts_by_tasks_feasible=dict(cnt), records=records)
(VAL/'p5_b_r2_audit.json').write_text(json.dumps(audit,indent=1,ensure_ascii=False)+'\n',encoding='utf-8')
print('totals',tot); print('common K',len(common_k),'base',common_base,'union',audit['common_feasible_all8']['union_count'])
for t in tasks: print(t, per[t]['r2_feasible'], 'LHS48+R2', per[t]['lhs48_plus_r2'], '51+R2', per[t]['pool51_plus_r2'])
print('codes all:',dict(Counter(c for r in records for c in r['codes'])))
print('failed:',[(r['task'],r['design'],round(r['throttle_max'],5),r['codes']) for r in records if not r['feasible']])