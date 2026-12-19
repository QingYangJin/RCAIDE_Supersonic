# -*- coding: utf-8 -*-
import json, csv, os, numpy as np
from sklearn.ensemble import RandomForestRegressor, GradientBoostingRegressor
root=r'D:/RCAIDE/research/fsaf_aircraft_metaopt/transport/'
import sys; sys.path.insert(0,root.rstrip('/'))
from design import XB
lo,hi=XB[:,0],XB[:,1]; rng_=hi-lo
a=list(csv.DictReader(open(root+'validation/p5_designs.csv',encoding='utf-8-sig')))
b=list(csv.DictReader(open(root+'validation/p5_designs_r2.csv',encoding='utf-8-sig')))
ds=a+b; ids=[d['design_id'] for d in ds]
X=np.array([[float(d['x%d'%i]) for i in range(1,18)] for d in ds]); Xn=(X-lo)/rng_
y=np.array([json.load(open((root+'runs/p5_16task/S4_14_%s/summary.json'%d) if os.path.exists(root+'runs/p5_16task/S4_14_%s/summary.json'%d) else (root+'runs/p5_16task_gap/S4_14_%s/summary.json'%d),encoding='utf-8'))['record']['history'][-1]['throttle_max'] for d in ids])
A=np.column_stack([np.ones(83),Xn]); ols=np.linalg.lstsq(A,y,rcond=None)[0]
rf=RandomForestRegressor(n_estimators=400,n_jobs=1,random_state=0,min_samples_leaf=2).fit(Xn,y)
gb=GradientBoostingRegressor(n_estimators=300,random_state=0,learning_rate=.05,max_depth=3).fit(Xn,y)
rng=np.random.default_rng(20261219)
C=rng.random((200000,17))
C[:,0]=(rng.uniform(400,470,len(C))-lo[0])/rng_[0]
C[:,14]=(rng.uniform(.375,.40,len(C))-lo[14])/rng_[14]
pO=np.column_stack([np.ones(len(C)),C])@ols; pR=rf.predict(C); pG=gb.predict(C)
dmin=np.sqrt(((C[:,None,:]-Xn[None,:,:])**2).sum(-1)).min(1)
print('OLS pred min',pO.min(),'n<1',(pO<1).sum())
# filter: OLS<1 & dmin>=.15, rank by OLS then diversity
idx=np.where((pO<1.0)&(dmin>=0.15))[0]; idx=idx[np.argsort(pO[idx])]
sel=[]
for i in idx:
    if all(np.sqrt(((C[i]-C[j])**2).sum())>=0.3 for j in sel): sel.append(i)
    if len(sel)>=16: break
print('selected by OLS',len(sel))
print(' OLS',np.round(pO[sel],3).tolist()); print(' RF',np.round(pR[sel],3).tolist()); print(' GB',np.round(pG[sel],3).tolist())
print(' x1',np.round(C[sel,0]*rng_[0]+lo[0],1).tolist()); print(' x15',np.round(C[sel,14]*rng_[14]+lo[14],3).tolist())
# local perturbations around 5 best existing designs (by y): K027 etc
best_ids=[ids[i] for i in np.argsort(y)[:5]]
print('best existing',best_ids,y[np.argsort(y)[:5]])
B=[]
for bid in best_ids:
    base=Xn[ids.index(bid)]
    for _ in range(2000):
        B.append(np.clip(base+rng.normal(0,0.06,17),0,1))
B=np.array(B); bo=np.column_stack([np.ones(len(B)),B])@ols; bR=rf.predict(B); bG=gb.predict(B)
bd=np.sqrt(((B[:,None,:]-Xn[None,:,:])**2).sum(-1)).min(1)
bi=np.where((bo<1.06)&(bd>=0.1))[0]; bi=bi[np.argsort(bo[bi])]
sel2=[]
for i in bi:
    if all(np.sqrt(((B[i]-B[j])**2).sum())>=0.25 for j in sel2): sel2.append(i)
    if len(sel2)>=16: break
print('local sel',len(sel2),'OLS min',np.round(bo[sel2].min(),3),'RF',np.round(bR[sel2].min(),3),'GB',np.round(bG[sel2].min(),3))
# build rows
def row(norm):
    return {**{'design_id':'','stratum':''},**{('x%d'%(i+1)):float(np.round(norm[i]*rng_[i]+lo[i],11)) for i in range(17)}}
rows=[]
for k in range(16):
    for tag,arr,j in [('s414_model',C,sel[k]),('s414_local',B,sel2[k])]:
        rr=row(arr[j]); rr['design_id']='L%03d'%(len(rows)+1); rr['stratum']=tag; rows.append(rr)
cols=list(rows[0].keys())
with open(root+'validation/p5_designs_s414.csv','w',newline='',encoding='utf-8') as f:
    w=csv.DictWriter(f,fieldnames=cols,lineterminator='\n'); w.writeheader(); w.writerows(rows)
print('wrote',len(rows),'designs; sample',rows[0])