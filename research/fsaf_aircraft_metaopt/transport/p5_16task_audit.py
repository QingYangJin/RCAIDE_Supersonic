# -*- coding: utf-8 -*-
"""Audit P5 16-task extension probe: common33 x S4_09-S4_16 = 264 jobs."""
import csv, hashlib, json, math, os, statistics, sys
from collections import Counter
from datetime import datetime
from pathlib import Path
ROOT=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
os.chdir(ROOT); sys.path.insert(0,str(ROOT))
from design import read, values, X, T, manifest
from collect import metadata
VAL=ROOT/'validation'; RUN=ROOT/'runs'/'p5_16task'
tasks=[f'S4_{i:02}' for i in range(9,17)]
ds=list(csv.DictReader((VAL/'p5_designs_common33.csv').open(encoding='utf-8-sig',newline='')))
dmap={r['design_id']:r for r in ds}
tv={r['task_id']:values(r,T) for r in read('tasks') if r['split']=='source'}
meta=metadata(); sha=json.loads((ROOT/'tables'/'sha256.json').read_text())
assert manifest()==sha,'manifest changed'
errs=[]; records=[]; seen=set()
for t in tasks:
  for d in dmap:
    sp=RUN/(t+'_'+d)/'summary.json'; key=t+'_'+d
    if not sp.exists(): errs.append('missing '+key); continue
    doc=json.loads(sp.read_text(encoding='utf-8')); rec=doc['record']
    def chk(c,m):
      if not c: errs.append(key+': '+m)
    chk(doc.get('task_id')==t and doc.get('design_id')==d,'ids')
    chk(rec['task']==tv[t],'task value')
    chk(all(abs(rec['x'][k]-float(dmap[d][k]))<1e-12 for k in X),'x mismatch')
    chk(rec['request_id'] not in seen,'dup'); seen.add(rec['request_id'])
    chk(doc['metadata']==meta,'metadata')
    chk(rec['outcome']=='SOLVED' and rec['termination']=='CONVERGED','solved')
    tr=json.loads((RUN/(t+'_'+d)/'points.json').read_text())
    chk(rec['n_mission_calls']==len(tr),'missions'); chk(rec['vlm_calls']==30*len(tr),'vlm')
    chk(all(len(z)==112 for z in tr),'points len')
    chk(doc['peaks'][-1]==max(tr[-1],key=lambda z:z['throttle']),'peak')
    chk(math.isclose(doc['peaks'][-1]['throttle'],rec['history'][-1]['throttle_max']),'peak thr')
    chk(rec['feasible']==(rec['objective_fuel_kg'] is not None),'fuel')
    chk(rec['feasible']==(len(rec['failure_codes'])==0),'codes')
    records.append(dict(task=t,design=d,feasible=rec['feasible'],fuel_kg=rec['objective_fuel_kg'],
      throttle_max=rec['history'][-1]['throttle_max'],codes=rec['failure_codes'],request_id=rec['request_id'],
      mission_calls=rec['n_mission_calls'],vlm_calls=rec['vlm_calls'],wall_s=rec['wall_s'],
      tank_margin_kg=rec['history'][-1].get('tank_margin_kg'),mtow_margin_kg=rec['history'][-1].get('mtow_margin_kg'),mzfw_margin_kg=rec['history'][-1].get('mzfw_margin_kg')))
print('records',len(records),'errors',len(errs)); print('\n'.join(errs[:20]))
# previous 8-task feasibility for the same 33 designs
prev=json.loads((VAL/'p5_b_r2_audit.json').read_text(encoding='utf-8'))['records']
prevb=json.loads((VAL/'p5_b_records.json').read_text(encoding='utf-8'))['rows']
feas8={}
for r in prev: feas8[(r['task'],r['design'])]=r['feasible']
for r in prevb: feas8[(r['task'],r['design'])]=r['feasible']
per={}
for t in tasks:
    rr=[r for r in records if r['task']==t]; ff=[r for r in rr if r['feasible']]
    per[t]=dict(n=len(rr),feasible=len(ff),feasible_designs=[r['design'] for r in ff],
      failed_designs=[r['design'] for r in rr if not r['feasible']],
      codes=dict(Counter(c.split(':')[0] for r in rr for c in r['codes'])),
      throttle_min=round(min(r['throttle_max'] for r in rr),4), throttle_max=round(max(r['throttle_max'] for r in rr),4),
      missions=sum(r['mission_calls'] for r in rr), vlm=sum(r['vlm_calls'] for r in rr), wall_s=round(sum(r['wall_s'] for r in rr),1))
c8=[d for d in dmap if all(feas8.get((t,d),False) for t in [f'S4_{i:02}' for i in range(1,9)])]
c16=[d for d in dmap if all(feas8.get((t,d),False) for t in [f'S4_{i:02}' for i in range(1,9)]) and all(r['feasible'] for r in records if r['design']==d)]
tot=dict(jobs=len(records),feasible=sum(1 for r in records if r['feasible']),missions=sum(r['mission_calls'] for r in records),vlm=sum(r['vlm_calls'] for r in records),wall_s=round(sum(r['wall_s'] for r in records),1),wall_mean=round(statistics.mean(r['wall_s'] for r in records),2),wall_median=round(statistics.median(r['wall_s'] for r in records),2))
audit=dict(schema='p5_16task_audit_v1',generated_at=datetime.now().astimezone().isoformat(timespec='seconds'),
  model=meta['model'],designs_sha256=hashlib.sha256((VAL/'p5_designs_common33.csv').read_bytes()).hexdigest(),
  n_designs=len(dmap),n_tasks=len(tasks),totals=tot,errors=errs,per_task=per,
  common8_among33=dict(count=len(c8),designs=c8),
  common16=dict(count=len(c16),designs=c16),
  note='16-task extension probe uses the 33 all-8-common designs (strongly selected); not an unbiased feasibility rate.',
  records=records)
(VAL/'p5_16task_audit.json').write_text(json.dumps(audit,indent=1,ensure_ascii=False)+'\n',encoding='utf-8')
print('totals',tot); print('common8',len(c8),'common16',len(c16))
for t in tasks: print(t,per[t]['feasible'],'/33','codes',per[t]['codes'])