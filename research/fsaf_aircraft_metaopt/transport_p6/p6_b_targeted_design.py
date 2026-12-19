# -*- coding: utf-8 -*-
"""P6 B-line: a-priori frozen targeted S4_14 supplement set (N001-N008).

Rules are data-driven but fixed BEFORE any new simulation:
 - use only the 147 existing S4_14 v0.3 records from p6_b_audit.json
 - normalized design space u=(x-lo)/span in [0,1]^17 (bounds tables/variables.csv)
 - top20 / top40 = 20 / 40 lowest throttle_max designs
 - lin20, lin40: least-squares fit throttle_max ~ 1 + u on top20 / top40
Writes validation/p6_b_targeted.csv, p6_b_targeted.json, p6_b_targeted_plan.md.
"""
import json, csv, hashlib
import numpy as np
from datetime import datetime
from pathlib import Path
ROOT=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport')
P6=Path(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6'); VAL=P6/'validation'
A=json.loads((VAL/'p6_b_audit.json').read_text(encoding='utf-8'))
RR=[r for r in A['records'] if r['task']=='S4_14']
assert len(RR)==147

def rd(p): return list(csv.DictReader(open(p,encoding='utf-8-sig',newline='')))
xfull={}
for fn in ['p5_designs.csv','p5_designs_r2.csv','p5_designs_s414.csv','p5_designs_s414_r2.csv']:
    for row in rd(ROOT/'validation'/fn): xfull[row['design_id']]=[float(row['x%d'%i]) for i in range(1,18)]
vrows=rd(ROOT/'tables'/'variables.csv'); names=[z['id'] for z in vrows]
lo=np.array([float(z['minimum']) for z in vrows]); hi=np.array([float(z['maximum']) for z in vrows]); span=hi-lo
assert names==['x%d'%i for i in range(1,18)]
order=[z['design'] for z in sorted(RR,key=lambda z:z['throttle_max'])]
X=np.array([(np.array(xfull[d])-lo)/span for d in order]); y=np.array([next(r['throttle_max'] for r in RR if r['design']==d) for d in order])
N=np.arange(len(order))
def fit(idx):
    Xm=np.column_stack([np.ones(len(idx)),X[idx]]); b=np.linalg.lstsq(Xm,y[idx],rcond=None)[0]; return b
b20=fit(N[:20]); b40=fit(N[:40])
pred20=lambda u: float(b20[0]+b20[1:]@u); pred40=lambda u: float(b40[0]+b40[1:]@u)
lo20=X[:20].min(0); hi20=X[:20].max(0); lo40=X[:40].min(0); hi40=X[:40].max(0)
def clip(u): return np.clip(u,0,1)
def nearest(u):
    d=np.sqrt(((X-u)**2).sum(1)); i=int(d.argmin()); return float(d[i]), order[i], float(y[i])

cands=[]
def add(cid,rule,u,pred,note):
    u=clip(np.asarray(u,dtype=float)); raw=lo+u*span
    dd,dn,dy=nearest(u)
    cands.append(dict(design_id=cid,stratum='p6_b_targeted',rule=rule,x=[float(z) for z in raw],u=[float(z) for z in u],
                      pred=pred,nearest_dist=dd,nearest_design=dn,nearest_throttle=dy,note=note))

# N001 basin centre
add('N001','centroid_top20',X[:20].mean(0),pred20(X[:20].mean(0)),'mean normalized coordinate of top20')
# N002 lin20 box optimum
u2=np.where(b20[1:]<0,hi20,lo20); u2[14]=1.0  # x15 at max (all top20 are ~1.0; its coefficient is collinear)
add('N002','lin20_box',u2,pred20(u2),'linear fit on top20, each coordinate to its top20-box endpoint by coefficient sign; x15=0.40')
# N003 lin40 restricted: x6,x8,x9,x10,x16,x1,x2,x15,x3,x13,x17 stay in top20 box; rest top40 box
restrict={0,1,2,5,7,8,9,12,14,15,16}  # indices of x1,x2,x3,x6,x8,x9,x10,x13,x15,x16,x17
u3=np.where(b40[1:]<0,hi40,lo40)
for j in restrict: u3[j]=hi20[j] if b40[1+j]<0 else lo20[j]
add('N003','lin40_box_restricted',u3,pred40(u3),'linear fit on top40; 11 variables constrained to top20 box, x4,x5,x7,x11,x12,x14 to top40 box')
# N004 M018 push the four lower-bound slack vars to top20 minima
i18=order.index('M018'); u18=X[i18].copy()
u4=u18.copy()
for j,nm in [(2,'x3'),(4,'x5'),(12,'x13'),(16,'x17')]:
    u4[j]=lo20[j] if b20[1+j]>0 else hi20[j]
add('N004','m018_slack_push',u4,pred20(u4),'M018 with x3,x5,x13,x17 at top20-box best endpoint')
# N005 M018 with remaining positive-coef coords at top20 bounds (x4,x7,x11,x12)
u5=u18.copy()
for j in [3,6,10,11]:
    u5[j]=lo20[j] if b20[1+j]>0 else hi20[j]
add('N005','m018_rest_push',u5,pred20(u5),'M018 with x4,x7,x11,x12 at top20-box best endpoint')
# N006 M018 x6 at top20 median
u6=u18.copy(); u6[5]=float(np.median(X[:20,5]))
add('N006','m018_x6_median',u6,pred20(u6),'M018 with x6 set to top20 median (%.3f)'%(lo[5]+u6[5]*span[5]))
# N007 quadratic diagonal optimum (all147)
Xq=np.column_stack([np.ones(len(X)),X,X**2]); bq=np.linalg.lstsq(Xq,y,rcond=None)[0]
uq=np.clip(X[i18].copy(),0,1)
for _ in range(2000):
    g=bq[1:18]+2*bq[18:]*uq; uq=np.clip(uq-0.02*g,0,1)
add('N007','quad_diag_opt',uq,float(bq[0]+bq[1:18]@uq+bq[18:]@(uq**2)),'diagonal quadratic fit on all147, coordinate-descent to bounds (extrapolative)')
# N008 M018 x3 & x8 to top20 minima
u8=u18.copy(); u8[2]=lo20[2]; u8[7]=lo20[7]
add('N008','m018_x3_x8_low',u8,pred20(u8),'M018 with x3,x8 at top20-box minimum')

ids=[c['design_id'] for c in cands]
assert len(set(ids))==len(ids)==8
for c in cands:
    assert sum(1 for d in xfull.values() if max(abs(a-b) for a,b in zip(d,c['x']))<1e-9)==0, 'duplicate '+c['design_id']
    assert all(-1e-9<=((c['x'][j]-lo[j])/span[j])<=1+1e-9 for j in range(17))

with open(VAL/'p6_b_targeted.csv','w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f); w.writerow(['design_id','stratum']+names)
    for c in cands: w.writerow([c['design_id'],c['stratum']]+['%.11f'%z for z in c['x']])
meta=dict(schema='p6_b_targeted_v1',generated_at=datetime.now().astimezone().isoformat(timespec='seconds'),
          frozen_before_any_new_run=True, input='p6_b_audit.json (147 S4_14 records)',
          fitted_on='S4_14 only, 147 existing v0.3 records',
          model_fits=dict(lin20_r2=float(1-((y[:20]-np.column_stack([np.ones(20),X[:20]])@b20)**2).sum()/((y[:20]-y[:20].mean())**2).sum()),
                          lin40_r2=float(1-((y[:40]-np.column_stack([np.ones(40),X[:40]])@b40)**2).sum()/((y[:40]-y[:40].mean())**2).sum())),
          candidates=cands, bounds=dict(lo=lo.tolist(),hi=hi.tolist()))
(VAL/'p6_b_targeted.json').write_text(json.dumps(meta,ensure_ascii=False,indent=1)+'\n',encoding='utf-8')
for c in cands:
    print(c['design_id'],c['rule'],'pred %.4f'%c['pred'],'nearest %.3f (%s %.4f)'%(c['nearest_dist'],c['nearest_design'],c['nearest_throttle']))
    print('   ', ' '.join('%s=%.4g'%(names[j],c['x'][j]) for j in range(17)))
print('written', len(cands))
