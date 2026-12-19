# -*- coding: utf-8 -*-
import json, csv, os, numpy as np
from sklearn.ensemble import RandomForestRegressor, GradientBoostingRegressor
root=r'D:/RCAIDE/research/fsaf_aircraft_metaopt/transport/'
import sys; sys.path.insert(0,root.rstrip('/'))
from design import XB
lo,hi=XB[:,0],XB[:,1]; rng_=hi-lo
def load_all():
    ids=[]; Xs=[]; ys=[]
    for f in ['p5_designs.csv','p5_designs_r2.csv']:
        for d in csv.DictReader(open(root+'validation/'+f,encoding='utf-8-sig')):
            did=d['design_id']
            for folder in ['p5_16task','p5_16task_gap']:
                p=root+'runs/%s/S4_14_%s/summary.json'%(folder,did)
                if os.path.exists(p):
                    ids.append(did); Xs.append([float(d['x%d'%i]) for i in range(1,18)]); ys.append(json.load(open(p,encoding='utf-8'))['record']['history'][-1]['throttle_max']); break
    for d in csv.DictReader(open(root+'validation/p5_designs_s414.csv',encoding='utf-8-sig')):
        p=root+'runs/p5_16task_s414/S4_14_%s/summary.json'%d['design_id']
        ids.append(d['design_id']); Xs.append([float(d['x%d'%i]) for i in range(1,18)]); ys.append(json.load(open(p,encoding='utf-8'))['record']['history'][-1]['throttle_max'])
    return ids,np.array(Xs),np.array(ys)
ids,X,y=load_all(); Xn=(X-lo)/rng_
A=np.column_stack([np.ones(len(Xn)),Xn]); ols=np.linalg.lstsq(A,y,rcond=None)[0]
rf=RandomForestRegressor(n_estimators=400,n_jobs=1,random_state=0,min_samples_leaf=2).fit(Xn,y)
gb=GradientBoostingRegressor(n_estimators=300,random_state=0,learning_rate=.05,max_depth=3).fit(Xn,y)
rng=np.random.default_rng(777)
C=rng.random((200000,17)); C[:,0]=(rng.uniform(400,450,len(C))-lo[0])/rng_[0]; C[:,14]=(rng.uniform(.385,.4,len(C))-lo[14])/rng_[14]
pO=np.column_stack([np.ones(len(C)),C])@ols
dmin=np.sqrt(((C[:,None,:]-Xn[None,:,:])**2).sum(-1)).min(1)
idx=np.where((pO<1.05)&(dmin>=0.05))[0]; idx=idx[np.argsort(pO[idx])]
sel=[]
for i in idx:
    if all(np.sqrt(((C[i]-C[j])**2).sum())>=0.15 for j in sel): sel.append(i)
    if len(sel)>=16: break
print('model guided',len(sel),'OLS min',round(pO[sel].min(),3),'median',round(np.median(pO[sel]),3))
# local around top 5 existing
top_ids=[ids[i] for i in np.argsort(y)[:5]]; print(top_ids)
B=[]
for tid in top_ids:
    base=Xn[ids.index(tid)]
    for _ in range(2000): B.append(np.clip(base+rng.normal(0,0.035,17),0,1))
B=np.array(B); bo=np.column_stack([np.ones(len(B)),B])@ols
bd=np.sqrt(((B[:,None,:]-Xn[None,:,:])**2).sum(-1)).min(1)
bi=np.where((bo<1.02)&(bd>=0.05))[0]; bi=bi[np.argsort(bo[bi])]
sel2=[]
for i in bi:
    if all(np.sqrt(((B[i]-B[j])**2).sum())>=0.2 for j in sel2): sel2.append(i)
    if len(sel2)>=16: break
print('local',len(sel2),'OLS min',round(bo[sel2].min(),3) if sel2 else None)
def row(norm): return {**{'design_id':'','stratum':''},**{('x%d'%(i+1)):float(np.round(norm[i]*rng_[i]+lo[i],11)) for i in range(17)}}
rows=[]
for k in range(16):
    for tag,arr,j in [('s414r2_model',C,sel[k]),('s414r2_local',B,sel2[k])]:
        rr=row(arr[j]); rr['design_id']='M%03d'%(len(rows)+1); rr['stratum']=tag; rows.append(rr)
with open(root+'validation/p5_designs_s414_r2.csv','w',newline='',encoding='utf-8') as f:
    w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n'); w.writeheader(); w.writerows(rows)
print('wrote 32 M designs')