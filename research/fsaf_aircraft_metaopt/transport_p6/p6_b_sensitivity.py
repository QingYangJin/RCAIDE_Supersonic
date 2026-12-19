# -*- coding: utf-8 -*-
"""OLS / local sensitivity of S4_14 throttle_max from the 147 v0.3 observations (numpy only)."""
import json, csv, math
import numpy as np
ROOT=r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport'
import sys
sys.path.insert(0, ROOT)
A=json.load(open(r'D:\RCAIDE\research\fsaf_aircraft_metaopt\transport_p6\validation\p6_b_audit.json',encoding='utf-8'))
RR=[r for r in A['records'] if r['task']=='S4_14']
def read_csv(p): return list(csv.DictReader(open(p,encoding='utf-8-sig',newline='')))
x={}
for fn in ['p5_designs.csv','p5_designs_r2.csv','p5_designs_s414.csv','p5_designs_s414_r2.csv']:
    for row in read_csv(ROOT+'/validation/'+fn): x[row['design_id']]=[float(row['x%d'%i]) for i in range(1,18)]
v=read_csv(ROOT+'/tables/variables.csv'); lo=np.array([float(z['minimum']) for z in v]); hi=np.array([float(z['maximum']) for z in v]); span=hi-lo
order=[z['design'] for z in sorted(RR,key=lambda z:z['throttle_max'])]
X=np.array([(np.array(x[d])-lo)/span for d in order]); y=np.array([next(r['throttle_max'] for r in RR if r['design']==d) for d in order])

def ols(Xm, y):
    beta,res,rank,sv=np.linalg.lstsq(Xm,y,rcond=None)
    pred=Xm@beta; resid=y-pred; n,p=Xm.shape
    sse=float(resid@resid); sst=float(((y-y.mean())**2).sum())
    r2=1-sse/sst
    return beta, r2, float(np.sqrt(sse/max(1,n-p)))

names=['x%d'%i for i in range(1,18)]
for label, idx in [('all147',np.arange(len(order))), ('top40',np.arange(40)), ('top20',np.arange(20))]:
    Xi=X[idx]; yi=y[idx]
    Xm=np.column_stack([np.ones(len(idx)),Xi])
    beta,r2,rmse=ols(Xm,yi)
    print('==',label,'n',len(idx),'r2 %.4f rmse %.4f'%(r2,rmse))
    for nm,b in sorted(zip(names,beta[1:]), key=lambda z:z[1]):
        print('   %s %+.4f'%(nm,b))

# quadratic model on all 147: y ~ 1 + x + x^2 (diagonal) ; check gradient at M018
Xq=np.column_stack([np.ones(len(order)), X, X**2])
beta,r2,rmse=ols(Xq,y)
print('quad diag r2 %.4f rmse %.4f'%(r2,rmse))
i18=order.index('M018')
g=beta[1:18]+2*beta[18:]*X[i18]
print('gradient at M018 (d throttle / d unit):')
for nm,gg in sorted(zip(names,g), key=lambda z:z[1]): print('   %s %+.4f'%(nm,gg))
print('M018 normalized coords:', dict(zip(names,np.round(X[i18],3))))
# local polynomial fit on top 40
Xd=np.column_stack([np.ones(40),X[:40],X[:40]**2]); bd,_,_=np.linalg.lstsq(Xd,y[:40],rcond=None)
print('top40 quadratic expected value at M018: %.4f actual %.4f'%(float(np.array([1,*X[i18],*(X[i18]**2)])@bd), y[i18]))
# residual extremes
Xm=np.column_stack([np.ones(len(order)),X]); b,_,_=np.linalg.lstsq(Xm,y,rcond=None); pr=Xm@b
print('linear all147 residual best/worst:')
for k in np.argsort(pr-y)[:8]: print('  ',order[k],round(y[k],4),'pred',round(pr[k],4),'resid',round(y[k]-pr[k],4))
for k in np.argsort(pr-y)[-5:]: print('  ',order[k],round(y[k],4),'pred',round(pr[k],4),'resid',round(y[k]-pr[k],4))

# how far top design coords are from bounds in units of span, normalized among top10
print('top10 coord min/max normalized:')
T10=X[:10]
for j,nm in enumerate(names):
    print('  %s min %.3f max %.3f'%(nm,T10[:,j].min(),T10[:,j].max()))
