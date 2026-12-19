# -*- coding: utf-8 -*-
"""P6 B-line round-4 S4_14 designs (N025-N032): push margin & probe feasible island.
Frozen before any round-4 run. Input: 171 S4_14 v0.3 obs (147 P5 + 24 P6-B, 8 feasible)."""
import json, csv, glob
import numpy as np
from datetime import datetime
from pathlib import Path
ROOT=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
P6=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6'); VAL=P6/'validation'
def rd(p): return list(csv.DictReader(open(p,encoding='utf-8-sig',newline='')))
vrows=rd(ROOT/'tables'/'variables.csv'); names=[z['id'] for z in vrows]
lo=np.array([float(z['minimum']) for z in vrows]); hi=np.array([float(z['maximum']) for z in vrows]); span=hi-lo
xfull={}
for fn in ['p5_designs.csv','p5_designs_r2.csv','p5_designs_s414.csv','p5_designs_s414_r2.csv','p6_b_targeted.csv','p6_b_targeted_r2.csv','p6_b_targeted_r3.csv']:
    for row in rd(VAL/fn if fn.startswith('p6_b') else ROOT/'validation'/fn):
        xfull[row['design_id']]=[float(row['x%d'%i]) for i in range(1,18)]
obs={}
for p in sorted(glob.glob(str(VAL/'p6_b_runs'/'S4_14_N*'/'summary.json'))):
    j=json.loads(Path(p).read_text(encoding='utf-8')); d=j['design_id']; r=j['record']
    obs[d]=(round(r['history'][-1]['throttle_max'],5), r['feasible'])
print('n new obs',len(obs),'feasible',sum(1 for v in obs.values() if v[1]))
A=json.loads((VAL/'p6_b_audit.json').read_text(encoding='utf-8'))
for r in A['records']:
    if r['task']=='S4_14' and r['design'] not in obs: obs[r['design']]=(round(r['throttle_max'],5), r['feasible'])
print('total obs',len(obs),'feasible',sum(1 for v in obs.values() if v[1]))
# best feasible N019 (0.99593), N011
u19=np.array([(xfull['N019'][i]-lo[i])/span[i] for i in range(17)])
u11=np.array([(xfull['N011'][i]-lo[i])/span[i] for i in range(17)])
print('N019:',dict(zip(names,np.round(u19,3))))
print('feasible list:',sorted([d for d,v in obs.items() if v[1]], key=lambda d: obs[d][0]))
cands=[]
def add(cid,rule,u,note):
    u=np.clip(np.asarray(u,float),0,1)
    raw=lo+u*span
    ks=list(obs)
    d=np.sqrt(np.array([[((xfull[dd][i]-lo[i])/span[i]-u[i])**2 for i in range(17)] for dd in ks]).sum(1))
    j=int(d.argmin())
    cands.append(dict(design_id=cid,stratum='p6_b_targeted',rule=rule,x=[float(z) for z in raw],note=note,
                      nearest_design=ks[j],nearest_dist=round(float(d[j]),3),nearest_throttle=obs[ks[j]][0],
                      nearest_feasible=bool(obs[ks[j]][1])))
u=u19.copy()
# N025: combine best of N018 & N019: x14 -> 0.85
u2=u.copy(); u2[13]=0.0; add('N025','n019_x14_085',u2,'N019 + x14 0.8654->0.85 (combine best of N018/N019)')
# N026: N025 + x4 -> 0.30
u2=u2.copy(); u2[3]=(0.30-lo[3])/span[3]; add('N026','n025_x4_030',u2,'N025 + x4 0.3074->0.30')
# N027: N025 + x7->10, x11->6, x12->9
u2=u.copy(); u2[13]=0.0; u2[6]=0.0; u2[10]=1.0; u2[11]=1.0; add('N027','n025_x7_x11_x12_bounds',u2,'N025 + x7->10,x11->6,x12->9')
# robustness probes: how far can x4/x14/x16/x6/x3/x8 go from boundary while feasible (threshold ~ +0.003)
u2=u.copy(); u2[3]=(0.36-lo[3])/span[3]; add('N028','n019_x4_036',u2,'N019 with x4 -> 0.36 (probe how far x4 can move)')
u2=u.copy(); u2[13]=(0.90-lo[13])/span[13]; add('N029','n019_x14_090',u2,'N019 with x14 -> 0.90')
u2=u.copy(); u2[15]=(12.4-lo[15])/span[15]; add('N030','n019_x16_124',u2,'N019 with x16 -> 12.4')
u2=u.copy(); u2[5]=(17.0-lo[5])/span[5]; add('N031','n019_x6_17',u2,'N019 with x6 -> 17')
u2=u.copy(); u2[2]=(0.38-lo[2])/span[2]; add('N032','n019_x3_038',u2,'N019 with x3 -> 0.38')
for c in cands:
    print(c['design_id'],c['rule'],'nn',c['nearest_design'],c['nearest_dist'],c['nearest_throttle'],c['nearest_feasible'])
    print('   ',' '.join('%s=%.4g'%(names[j],c['x'][j]) for j in range(17)))
assert len(set(c['design_id'] for c in cands))==8
for c in cands:
    assert sum(1 for d in xfull.values() if max(abs(a-b_) for a,b_ in zip(d,c['x']))<1e-9)==0, c['design_id']
with open(VAL/'p6_b_targeted_r4.csv','w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f); w.writerow(['design_id','stratum']+names)
    for c in cands: w.writerow([c['design_id'],c['stratum']]+['%.11f'%z for z in c['x']])
out=dict(schema='p6_b_targeted_r4_v1',generated_at=datetime.now().astimezone().isoformat(timespec='seconds'),
         frozen_before_any_round4_run=True,input='171 S4_14 v0.3 obs (147 P5 + 24 P6-B); 8 feasible',
         feasible_before=sorted([d for d,v in obs.items() if v[1]],key=lambda d:obs[d][0]),
         candidates=cands)
(VAL/'p6_b_targeted_r4.json').write_text(json.dumps(out,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
print('written r4; feasible count',sum(1 for v in obs.values() if v[1]))
