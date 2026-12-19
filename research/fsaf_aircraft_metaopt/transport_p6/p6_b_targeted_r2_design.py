# -*- coding: utf-8 -*-
"""P6 B-line round-2 targeted S4_14 design (N009-N016), derived from 155 observations
(147 P5 + 8 P6 B N001-N008). Same rules as round1; frozen before any round-2 run."""
import json, csv
import numpy as np
from datetime import datetime
from pathlib import Path
ROOT=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
P6=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6'); VAL=P6/'validation'
A=json.loads((VAL/'p6_b_audit.json').read_text(encoding='utf-8'))
RR=[r for r in A['records'] if r['task']=='S4_14']
def rd(p): return list(csv.DictReader(open(p,encoding='utf-8-sig',newline='')))
xfull={}
for fn in ['p5_designs.csv','p5_designs_r2.csv','p5_designs_s414.csv','p5_designs_s414_r2.csv']:
    for row in rd(ROOT/'validation'/fn): xfull[row['design_id']]=[float(row['x%d'%i]) for i in range(1,18)]
# add the 8 P6 B round-1 results
import glob, os
r1={}
for p in sorted(glob.glob(str(VAL/'p6_b_runs'/'S4_14_N*'/'summary.json'))):
    j=json.loads(Path(p).read_text(encoding='utf-8')); r=j['record']; d=j['design_id']
    r1[d]=dict(design=d,throttle=j['record']['history'][-1]['throttle_max'],feasible=r['feasible'],
               request_id=r['request_id'],round='P6B1',stratum='p6_b_targeted')
    xfull[d]=[float(r['x']['x%d'%i]) for i in range(1,18)]
rows=[(r['design'],r['throttle_max']) for r in RR]+[(d,v['throttle']) for d,v in r1.items()]
rows.sort(key=lambda z:z[1])
vrows=rd(ROOT/'tables'/'variables.csv'); names=[z['id'] for z in vrows]
lo=np.array([float(z['minimum']) for z in vrows]); hi=np.array([float(z['maximum']) for z in vrows]); span=hi-lo
order=[d for d,_ in rows]; y=np.array([t for _,t in rows])
X=np.array([(np.array(xfull[d])-lo)/span for d in order])
N=np.arange(len(order)); print('n observations',len(order),'top12:',[(order[i],round(float(y[i]),4)) for i in range(12)])
def fit(idx):
    Xm=np.column_stack([np.ones(len(idx)),X[idx]]); return np.linalg.lstsq(Xm,y[idx],rcond=None)[0]
b20=fit(N[:20]); b40=fit(N[:40])
print('coef20',dict(zip(names,np.round(b20[1:],3))))
print('coef40',dict(zip(names,np.round(b40[1:],3))))
lo20=X[:20].min(0); hi20=X[:20].max(0); lo40=X[:40].min(0); hi40=X[:40].max(0)
# top2 point = N003 presumably
i3=order.index('N003') if 'N003' in order else 0
u3=X[i3].copy()
print('top1',order[0],'top2',order[1])
cands=[]
def add(cid,rule,u,note):
    u=np.clip(np.asarray(u,float),0,1); raw=lo+u*span
    d=np.sqrt(((X-u)**2).sum(1)); nn=int(d.argmin())
    pred20=float(b20[0]+b20[1:]@u); pred40=float(b40[0]+b40[1:]@u)
    cands.append(dict(design_id=cid,stratum='p6_b_targeted',rule=rule,x=[float(z) for z in raw],u=[float(z) for z in u],
                      pred20=round(pred20,4),pred40=round(pred40,4),nearest_dist=round(float(d[nn]),3),nearest_design=order[nn],nearest_throttle=round(float(y[nn]),4),note=note))
# N009: lin20 box optimum on the 155 data (top20 box)
u=np.where(b20[1:]<0,hi20,lo20); u[14]=1.0
add('N009','lin20_box_v2',u,'linear fit on new top20; each coord to its top20-box endpoint; x15=0.40')
# N010: lin40 box optimum, x15=1
u=np.where(b40[1:]<0,hi40,lo40); u[14]=1.0
add('N010','lin40_box_v2',u,'linear fit on new top40; each coord to its top40-box endpoint; x15=0.40')
# N011: N003 with x7->top40 min (13.6 -> likely lower bound 10 if top40 min). push x7 to global bound if coef>0
u=u3.copy()
for j in range(17):
    if b40[1+j]>0: u[j]=0.0
    elif b40[1+j]<0: u[j]=1.0
# mix: take coordinate-wise best of N003, going toward global bound for those with |coef40|>0.02 only
u=u3.copy()
for j in range(17):
    if abs(b40[1+j])>0.02:
        u[j]=0.0 if b40[1+j]>0 else 1.0
u[14]=1.0
add('N011','n003_strong_coef_push',u,'N003 with |coef40|>0.02 coords pushed to global bounds; x15=0.40')
# N012: N003 with x4,x14,x16,x3 at global bounds (small moves)
u=u3.copy(); u[3]=0.0; u[13]=0.0; u[15]=1.0; u[2]=0.0
u[14]=1.0
add('N012','n003_small_push',u,'N003 with x4,x14,x3 -> lower bound (0.30/0.85/0.35), x16 -> 13.0')
# N013: N003 with x7->10, x11->6, x12->9
u=u3.copy(); u[6]=0.0; u[10]=1.0; u[11]=1.0; u[14]=1.0
add('N013','n003_x7_x11_x12_push',u,'N003 with x7->10, x11->6, x12->9')
# N014: top20 centroid
u=X[:20].mean(0)
add('N014','centroid_top20_v2',u,'new top20 centroid')
# N015: quadratic diagonal optimum on 155
Xq=np.column_stack([np.ones(len(X)),X,X**2]); bq=np.linalg.lstsq(Xq,y,rcond=None)[0]
uq=np.clip(u3.copy(),0,1)
for _ in range(2000):
    g=bq[1:18]+2*bq[18:]*uq; uq=np.clip(uq-0.02*g,0,1)
add('N015','quad_diag_opt_v2',uq,'diagonal quadratic on 155 data, coord descent')
# N016: halfway N003 -> N011
add('N016','half_n003_n011',0.5*(u3+np.array([c['u'] for c in cands])[2]),'midpoint N003 and N011')
for c in cands:
    print(c['design_id'],c['rule'],'p20 %.4f p40 %.4f'%(c['pred20'],c['pred40']),'nn',c['nearest_dist'],c['nearest_design'],c['nearest_throttle'])
    print('   ',' '.join('%s=%.4g'%(names[j],c['x'][j]) for j in range(17)))
ids=[c['design_id'] for c in cands]
assert len(set(ids))==8
for c in cands:
    assert all(-1e-9<=((c['x'][j]-lo[j])/span[j])<=1+1e-9 for j in range(17))
    assert sum(1 for d in xfull.values() if max(abs(a-b) for a,b in zip(d,c['x']))<1e-9)==0,'dup '+c['design_id']
with open(VAL/'p6_b_targeted_r2.csv','w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f); w.writerow(['design_id','stratum']+names)
    for c in cands: w.writerow([c['design_id'],c['stratum']]+['%.11f'%z for z in c['x']])
meta=dict(schema='p6_b_targeted_r2_v1',generated_at=datetime.now().astimezone().isoformat(timespec='seconds'),
          frozen_before_any_round2_run=True,input='147 P5 + 8 P6 B round-1 (N001-N008) S4_14 v0.3 records',
          candidates=cands,top12_before=[(order[i],round(float(y[i]),4)) for i in range(12)],
          note='round-1 result: N003=1.03164 is new best; 0/8 feasible; all peaks climb_3')
(VAL/'p6_b_targeted_r2.json').write_text(json.dumps(meta,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
print('written r2',len(cands))
