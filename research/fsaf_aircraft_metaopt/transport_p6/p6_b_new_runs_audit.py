# -*- coding: utf-8 -*-
"""P6 B-line: audit the 32 new S4_14 targeted runs N001-N032 and write p6_b_new_runs_audit.json / p6_b_new_runs.csv."""
import json, csv, glob, math, hashlib
from pathlib import Path
from datetime import datetime
P6=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6'); VAL=P6/'validation'
RUN=VAL/'p6_b_runs'
A=json.loads((VAL/'p6_b_audit.json').read_text(encoding='utf-8'))
# design tables for all N
des={}
for fn in ['p6_b_targeted.csv','p6_b_targeted_r2.csv','p6_b_targeted_r3.csv','p6_b_targeted_r4.csv']:
    with open(VAL/fn,encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f): des[row['design_id']]={k:float(row[k]) for k in row if k.startswith('x')}
meta_ref=None
rows=[]; errs=[]
for sp in sorted(glob.glob(str(RUN/'S4_14_N*'/'summary.json'))):
    doc=json.loads(Path(sp).read_text(encoding='utf-8')); rec=doc['record']; d=doc['design_id']
    pts=json.loads((Path(sp).parent/'points.json').read_text(encoding='utf-8'))
    def chk(c,m):
        if not c: errs.append('%s: %s'%(d,m))
    if meta_ref is None: meta_ref=doc['metadata']
    chk(doc['task_id']=='S4_14','task')
    chk(rec['model_version']=='transport-tutorial-v0.3','model_version')
    chk(doc['metadata']==meta_ref,'metadata')
    chk(rec['outcome']=='SOLVED' and rec['termination']=='CONVERGED','outcome/termination')
    chk(rec['feasible']==(len(rec['failure_codes'])==0),'feasible vs codes')
    chk(rec['n_mission_calls']==len(rec['history'])==len(pts),'counts')
    chk(rec['vlm_calls']==30*rec['n_mission_calls'],'vlm=30*n')
    for i,it in enumerate(pts):
        chk(abs(max(p['throttle'] for p in it)-rec['history'][i]['throttle_max'])<=1e-9,'points thr')
    for k in des[d]:
        chk(abs(rec['x'][k]-des[d][k])<=1e-12*max(1,abs(des[d][k])),'x '+k)
    chk(len(doc['peaks'])==len(rec['history']),'peaks len')
    h=rec['history'][-1]
    margins=[h['throttle_margin'],h['throttle_min'],h['stall_margin']/1.3,h['tank_margin_kg']/h['design']['fuel_kg'],
             h['mtow_margin_kg']/h['mtow_limit_kg'],h['mzfw_margin_kg']/h['mzfw_limit_kg'],h['min_thrust_N']/h['design']['static_N']]
    chk(all(math.isfinite(v) for v in margins),'margins finite')
    chk((min(margins)>=0)==rec['feasible'],'margin sign')
    rid=rec['request_id']; pq=Path(sp).parent/'points.json'
    ledger=Path(sp).parent/'baseline.jsonl.transport.jsonl'
    lr=ledger.read_text(encoding='utf-8').splitlines() if ledger.exists() else []
    chk(len(lr)==1,'ledger lines')
    chk(rec.get('cache_hit')==False and rec.get('billable')==True,'cache/billable')
    rows.append(dict(task='S4_14',design=d,round=('P6B1' if int(d[1:])<=8 else 'P6B2' if int(d[1:])<=16 else 'P6B3' if int(d[1:])<=24 else 'P6B4'),
                     feasible=rec['feasible'],fuel_kg=rec.get('objective_fuel_kg'),throttle_max=h['throttle_max'],
                     violation=max(0.0,-min(margins)),min_margin=min(margins),codes=rec['failure_codes'],
                     request_id=rid,mission_calls=rec['n_mission_calls'],vlm_calls=rec['vlm_calls'],wall_s=rec['wall_s'],
                     peak_tag=doc['peaks'][-1]['tag'],peak_alt_m=doc['peaks'][-1]['alt_m'],peak_mach=doc['peaks'][-1]['mach'],
                     burn_kg=h['burn_kg'],reserve_margin_kg=h['reserve_margin_kg'],throttle_min=h['throttle_min'],
                     stall_ratio=h['stall_ratio'],min_thrust_N=h['min_thrust_N'],
                     tank_margin_kg=h['tank_margin_kg'],mtow_margin_kg=h['mtow_margin_kg'],mzfw_margin_kg=h['mzfw_margin_kg'],
                     **{k:des[d][k] for k in ['x1','x2','x15'] and ['x1','x2','x15'] if k in des[d]}))
rows.sort(key=lambda r:r['design'])
print('new rows',len(rows),'feasible',sum(1 for r in rows if r['feasible']),'errors',len(errs))
for e in errs[:20]: print('ERR',e)
out=dict(schema='p6_b_new_runs_audit_v1',generated_at=datetime.now().astimezone().isoformat(timespec='seconds'),
         model='transport-tutorial-v0.3',n=len(rows),feasible=sum(1 for r in rows if r['feasible']),
         feasible_designs=[r['design'] for r in rows if r['feasible']],
         best=min(rows,key=lambda r:r['throttle_max'])['design'] if rows else None,
         min_throttle=round(min(r['throttle_max'] for r in rows),6) if rows else None,
         missions=sum(r['mission_calls'] for r in rows),vlm=sum(r['vlm_calls'] for r in rows),
         wall_s=round(sum(r['wall_s'] for r in rows),1),errors=errs,records=rows)
(VAL/'p6_b_new_runs_audit.json').write_text(json.dumps(out,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
with open(VAL/'p6_b_new_runs.csv','w',encoding='utf-8-sig',newline='') as f:
    cols=['task','design','round','feasible','fuel_kg','throttle_max','violation','min_margin','codes','request_id','mission_calls','vlm_calls','wall_s','peak_tag','peak_alt_m','peak_mach','burn_kg','reserve_margin_kg','throttle_min','stall_ratio','min_thrust_N','tank_margin_kg','mtow_margin_kg','mzfw_margin_kg','x1','x2','x15']
    w=csv.DictWriter(f,fieldnames=cols,extrasaction='ignore'); w.writeheader()
    for r in rows:
        q=dict(r); q['codes']=';'.join(r['codes']); w.writerow(q)
print('feasible:',out['feasible_designs'],'best',out['best'],out['min_throttle'])
print('missions',out['missions'],'vlm',out['vlm'],'wall',out['wall_s'])
