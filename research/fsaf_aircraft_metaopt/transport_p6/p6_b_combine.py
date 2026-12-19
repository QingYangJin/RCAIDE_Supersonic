# -*- coding: utf-8 -*-
"""P6 B-line: combined 16-task pool summary (428 P5 v0.3 + 32 P6-B new S4_14 = 460)."""
import json, csv
from pathlib import Path
from collections import Counter
from datetime import datetime
P6=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6'); VAL=P6/'validation'
A=json.loads((VAL/'p6_b_audit.json').read_text(encoding='utf-8'))
N=json.loads((VAL/'p6_b_new_runs_audit.json').read_text(encoding='utf-8'))
TASKS=[f'S4_{i:02}' for i in range(9,17)]
per={}
for t in TASKS:
    q=[r for r in A['records'] if r['task']==t]
    f=[r for r in q if r['feasible']]
    d=dict(n_valid=len(q),n_feasible=len(f),n_infeasible=len(q)-len(f),
           feasible_designs=[r['design'] for r in f],
           min_throttle=round(min(r['throttle_max'] for r in q),6),
           min_throttle_design=min(q,key=lambda r:r['throttle_max'])['design'],
           min_violation=round(min(r['violation'] for r in q if not r['feasible']),6) if len(f)<len(q) else 0.0,
           codes=dict(Counter(c for r in q for c in r['codes'])),
           missions=sum(r['mission_calls'] for r in q),vlm=sum(r['vlm_calls'] for r in q),wall_s=round(sum(r['wall_s'] for r in q),1),
           sources='P5 common33/gap50/L/M only')
    per[t]=d
# S4_14 with new
q14=[r for r in N['records']]
per['S4_14']=dict(n_valid=A['per_task']['S4_14']['n_valid']+len(q14),
    n_feasible=A['per_task']['S4_14']['n_feasible']+N['feasible'],
    n_infeasible=A['per_task']['S4_14']['n_infeasible']+(len(q14)-N['feasible']),
    feasible_designs=sorted(N['feasible_designs'],key=lambda d:next(r['throttle_max'] for r in q14 if r['design']==d)),
    min_throttle=round(min(min(r['throttle_max'] for r in A['records'] if r['task']=='S4_14'),min(r['throttle_max'] for r in q14)),6),
    min_throttle_design=min(q14,key=lambda r:r['throttle_max'])['design'],
    min_violation=0.0,codes=dict(A['per_task']['S4_14']['codes']),
    missions=A['per_task']['S4_14']['missions']+N['missions'],vlm=A['per_task']['S4_14']['vlm']+N['vlm'],
    wall_s=round(A['per_task']['S4_14']['wall_s']+N['wall_s'],1),
    sources='P5 common33/gap50/L/M + P6 B targeted N001-N032')
tot=dict(n_valid=sum(p['n_valid'] for p in per.values()),n_feasible=sum(p['n_feasible'] for p in per.values()),
         n_infeasible=sum(p['n_infeasible'] for p in per.values()),missions=sum(p['missions'] for p in per.values()),
         vlm=sum(p['vlm'] for p in per.values()),wall_s=round(sum(p['wall_s'] for p in per.values()),1))
out=dict(schema='p6_b_pool_summary_v1',generated_at=datetime.now().astimezone().isoformat(timespec='seconds'),
         model='transport-tutorial-v0.3',scope='S4_09-S4_16 independent candidate pools: 428 P5 v0.3 records + 32 P6-B new S4_14 targeted records (N001-N032)',
         per_task=per,totals=tot,
         note='No common-feasible requirement. New P6-B records are a targeted S4_14 stratum (p6_b_targeted), not an unbiased sample.')
(VAL/'p6_b_pool_summary.json').write_text(json.dumps(out,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
for t in TASKS: print(t,per[t]['n_valid'],per[t]['n_feasible'],per[t]['min_throttle'],per[t]['min_throttle_design'])
print('totals',tot)
print('S4_14 feasible:',per['S4_14']['feasible_designs'])