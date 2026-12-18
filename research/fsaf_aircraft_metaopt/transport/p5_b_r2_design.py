# -*- coding: utf-8 -*-
"""P5 B round-2 pre-registered design table (directed, boundary-informed)."""
import csv, json, sys
import numpy as np
from sklearn.ensemble import RandomForestRegressor, GradientBoostingRegressor
root=r'D:/RCAIDE/research/fsaf_aircraft_metaopt/transport/'
sys.path.insert(0, root.rstrip('/'))
from design import VARS, XB
lo=XB[:,0]; hi=XB[:,1]
rows=list(csv.DictReader(open(root+'validation/p5_designs.csv',encoding='utf-8-sig')))
rec=json.load(open(root+'validation/p5_b_records.json',encoding='utf-8'))['rows']
X=np.array([[float(r[f'x{i}']) for i in range(1,18)] for r in rows]); Xn=(X-lo)/(hi-lo)
t6=np.array([r['throttle_max'] for r in rec if r['task']=='S4_06'])
t7=np.array([r['throttle_max'] for r in rec if r['task']=='S4_07'])
models6=[RandomForestRegressor(n_estimators=400,random_state=s,min_samples_leaf=2) for s in (0,1,2)]+[GradientBoostingRegressor(random_state=s,max_depth=2,n_estimators=200,learning_rate=.05) for s in (0,1,2)]
models7=[RandomForestRegressor(n_estimators=400,random_state=s,min_samples_leaf=2) for s in (0,1,2)]+[GradientBoostingRegressor(random_state=s,max_depth=2,n_estimators=200,learning_rate=.05) for s in (0,1,2)]
for m in models6: m.fit(Xn,t6)
for m in models7: m.fit(Xn,t7)
def pred(M): return np.mean([m.predict(Xn) for m in M],axis=0)
# candidate pool: 120k random in focused box (x1 400-520, x15 .375-.40), other dims full bounds
rng=np.random.default_rng(20261218)
ncand=120000
C=rng.random((ncand,17)); C=C*(hi-lo)+lo
C[:,0]=rng.uniform(400,520,ncand); C[:,14]=rng.uniform(.375,.40,ncand)
Cn=(C-lo)/(hi-lo)
p6=np.mean([m.predict(Cn) for m in models6],axis=0); p7=np.mean([m.predict(Cn) for m in models7],axis=0)
score=np.maximum(p6,p7) + 0.15*np.abs(p6-p7)
# filter near existing designs
dmin=np.sqrt(((Cn[:,None,:]-Xn[None,:,:])**2).sum(-1)).min(1)
ok=dmin>0.35
idx=np.where(ok)[0]; idx=idx[np.argsort(score[idx])]
# greedy diversity: min pairwise sq dist >= 0.35
sel=[]
for i in idx:
    if all(np.sqrt(((Cn[i]-Cn[j])**2).sum())>=0.35 for j in sel):
        sel.append(i)
    if len(sel)>=16: break
print('model-guided selected',len(sel)); print('their predicted', np.round(np.c_[p6[sel],p7[sel]],3).tolist())
print('x1',np.round(C[sel,0],1).tolist()); print('x15',np.round(C[sel,14],3).tolist())
# approach 2: local perturbation around feasible designs (union of S4_06/S4_07 feasibles)
feasids=sorted({r['design'] for r in rec if r['task'] in ('S4_06','S4_07') and r['feasible']})
print('feasible union',feasids)
fi=[rows.index(next(r for r in rows if r['design_id']==d)) for d in feasids]
B=[]
for i in fi:
    for _ in range(2000):
        c=X[i].copy()
        pert=rng.normal(0,0.06,17)
        c=c+pert*(hi-lo)
        c[0]=np.clip(c[0]+rng.normal(0,25),400,520)
        c[14]=np.clip(c[14]+rng.normal(0,0.006),.375,.40)
        c=np.clip(c,lo,hi)
        B.append(c)
B=np.array(B); Bn=(B-lo)/(hi-lo)
pb6=np.mean([m.predict(Bn) for m in models6],axis=0); pb7=np.mean([m.predict(Bn) for m in models7],axis=0)
bs=np.maximum(pb6,pb7)+0.15*np.abs(pb6-pb7)
bd=np.sqrt(((Bn[:,None,:]-Xn[None,:,:])**2).sum(-1)).min(1)
bo=np.argsort(bs); sel2=[]
for i in bo:
    if bd[i]<0.15: continue
    if all(np.sqrt(((Bn[i]-Bn[j])**2).sum())>=0.30 for j in sel2):
        sel2.append(i)
    if len(sel2)>=16: break
print('local selected',len(sel2)); print(np.round(np.c_[pb6[sel2],pb7[sel2]],3).tolist())
# combine: alternating model-guided / local; ids K001..K032
designs=[]
for k in range(16):
    for tag,arr,idx2 in [('model_guided',C,sel),('local_perturb',B,sel2)]:
        d=arr[idx2[k]]; designs.append(dict(design_id='K%03d'%(len(designs)+1), stratum='r2_'+tag, **{f'x{i+1}': float(np.round(d[i],11)) for i in range(17)}))
# bounds check
for d in designs:
    v=np.array([d[f'x{i}'] for i in range(1,18)]); assert np.all((v>=lo-1e-9)&(v<=hi+1e-9))
out=root+'validation/p5_designs_r2.csv'
with open(out,'w',newline='',encoding='utf-8') as f:
    w=csv.DictWriter(f,fieldnames=list(designs[0]),lineterminator='\n'); w.writeheader(); w.writerows(designs)
print('wrote', out, len(designs))
json.dump(dict(selected_model_guided=[float(x) for x in sel], selected_local=[int(x) for x in sel2]), open(r'D:/RCAIDE/_p5_r2_selection_idx.json','w'))
print('K design x1/x15:', [(d['design_id'],round(d['x1'],1),round(d['x15'],3)) for d in designs])