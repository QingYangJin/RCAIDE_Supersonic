# -*- coding: utf-8 -*-
"""P6 B-line round-3 S4_14 designs (N017-N024) around first feasible point N011.
Frozen before any round-3 run. Input: 163 S4_14 v0.3 observations (147 P5 + 16 P6-B)."""
import json, csv, glob
import numpy as np
from datetime import datetime
from pathlib import Path
ROOT=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
P6=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6'); VAL=P6/'validation'
def rd(p): return list(csv.DictReader(open(p,encoding='utf-8-sig',newline='')))
vrows=rd(ROOT/'tables'/'variables.csv'); names=[z['id'] for z in vrows]
lo=np.array([float(z['minimum']) for z in vrows]); hi=np.array([float(z['maximum']) for z in vrows]); span=hi-lo
A=json.loads((VAL/'p6_b_audit.json').read_text(encoding='utf-8'))
RR=[r for r in A['records'] if r['task']=='S4_14']
xfull={}
for fn in ['p5_designs.csv','p5_designs_r2.csv','p5_designs_s414.csv','p5_designs_s414_r2.csv']:
    for row in rd(ROOT/'validation'/fn):
        if row['design_id'] in [r['design'] for r in RR]: xfull[row['design_id']]=[float(row['x%d'%i]) for i in range(1,18)]
obs={r['design']:r['throttle_max'] for r in RR}
for p in sorted(glob.glob(str(VAL/'p6_b_runs'/'S4_14_N*'/'summary.json'))):
    j=json.loads(Path(p).read_text(encoding='utf-8')); d=j['design_id']; r=j['record']
    xfull[d]=[float(r['x']['x%d'%i]) for i in range(1,18)]; obs[d]=r['history'][-1]['throttle_max']
print('n obs',len(obs),'best',sorted(obs.items(),key=lambda kv:kv[1])[:6])
u11=np.array([(xfull['N011'][i]-lo[i])/span[i] for i in range(17)])
print('N011 u:',dict(zip(names,np.round(u11,3))))
# fit local linear on 24 nearest points in normalized distance to N011
ds=sorted(((float(np.sqrt(((np.array([(xfull[d][i]-lo[i])/span[i] for i in range(17)])-u11)**2).sum())),d) for d in obs))
k=[d for _,d in ds[:30] if d!='N011'][:24]+['N011']
Xk=np.array([[(xfull[d][i]-lo[i])/span[i] for i in range(17)] for d in k]); yk=np.array([obs[d] for d in k])
b=np.linalg.lstsq(np.column_stack([np.ones(len(k)),Xk]),yk,rcond=None)[0]
print('local coef (30 nearest incl N011):')
for j,nm in enumerate(names): print('  %s coef %+.3f  N011=%s'%(nm,b[1+j],('%.4g'%(lo[j]+u11[j]*span[j]))))
def raw(u): return lo+np.clip(u,0,1)*span
res=[]
u=u11.copy()
def add(cid,rule,u2,note):
    u2=np.clip(u2,0,1)
    assert not np.allclose(u2,u11), cid
    res.append(dict(design_id=cid,stratum='p6_b_targeted',rule=rule,x=[float(z) for z in raw(u2)],note=note))
# N017: push x4 to min (0.30)
u2=u.copy(); u2[3]=0.0; add('N017','n011_x4_min',u2,'N011 with x4 0.3074 -> 0.30 (bound min)')
# N018: push x14 to min 0.85
u2=u.copy(); u2[13]=0.0; add('N018','n011_x14_min',u2,'N011 with x14 0.8654 -> 0.85 (bound min)')
# N019: push x16 to max 13.0
u2=u.copy(); u2[15]=1.0; add('N019','n011_x16_max',u2,'N011 with x16 12.80 -> 13.0 (bound max)')
# N020: push x7->10, x11->6, x12->9
u2=u.copy(); u2[6]=0.0; u2[10]=1.0; u2[11]=1.0; add('N020','n011_x7_x11_x12_bounds',u2,'N011 with x7->10, x11->6, x12->9')
# N021: all remaining free vars at their local preferred bound: x4 0.30,x7 10,x11 6,x12 9,x14 .85,x16 13
u2=u.copy(); u2[3]=0.0; u2[6]=0.0; u2[10]=1.0; u2[11]=1.0; u2[13]=0.0; u2[15]=1.0
add('N021','n011_all_free_to_bounds',u2,'N011 with x4=.30,x7=10,x11=6,x12=9,x14=.85,x16=13')
# N022: local probe: N011 but x6 15->18
u2=u.copy(); u2[5]=(18.0-lo[5])/span[5]; add('N022','n011_x6_18',u2,'N011 with x6 15->18 (x6 sensitivity)')
# N023: local probe: N011 but x3 0.35->0.40
u2=u.copy(); u2[2]=(0.40-lo[2])/span[2]; add('N023','n011_x3_040',u2,'N011 with x3 0.35->0.40 (x3 sensitivity)')
# N024: local probe: N011 with x16 12.8->11.5, x14 .8654->1.0 (are these still feasible?)
u2=u.copy(); u2[15]=(11.5-lo[15])/span[15]; u2[13]=(1.0-lo[13])/span[13]; add('N024','n011_x16_115_x14_10',u2,'N011 with x16 12.8->11.5 and x14 .8654->1.0 (robustness check)')
for c in res:
    ks=list(obs)
    d=np.sqrt(np.array([[((xfull[dd][i]-lo[i])/span[i]-(c['x'][i]-lo[i])/span[i])**2 for i in range(17)] for dd in ks]).sum(1))
    j=int(d.argmin()); c['nearest_design']=ks[j]; c['nearest_dist']=round(float(d[j]),3); c['nearest_throttle']=round(obs[ks[j]],4)
    pred=float(b[0]+b[1:]@np.array([(c['x'][i]-lo[i])/span[i] for i in range(17)]))
    c['local_linear_pred']=round(pred,4)
    print(c['design_id'],c['rule'],'pred %.4f'%pred,'nn',c['nearest_design'],c['nearest_dist'],c['nearest_throttle'])
    print('   ',' '.join('%s=%.4g'%(names[j],c['x'][j]) for j in range(17)))
assert len(set(c['design_id'] for c in res))==8
for c in res:
    assert sum(1 for d in xfull.values() if max(abs(a-b_) for a,b_ in zip(d,c['x']))<1e-9)==0
with open(VAL/'p6_b_targeted_r3.csv','w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f); w.writerow(['design_id','stratum']+names)
    for c in res: w.writerow([c['design_id'],c['stratum']]+['%.11f'%z for z in c['x']])
out=dict(schema='p6_b_targeted_r3_v1',generated_at=datetime.now().astimezone().isoformat(timespec='seconds'),
         frozen_before_any_round3_run=True,input='163 S4_14 v0.3 obs (147 P5 + 16 P6-B); first feasible N011',
         first_feasible=dict(design='N011',throttle_max=0.9966707830590167,fuel_kg=11831.225939502227),
         local_coef=dict(zip(names,[round(float(z),5) for z in b[1:]])),
         candidates=res)
(VAL/'p6_b_targeted_r3.json').write_text(json.dumps(out,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
print('written r3')