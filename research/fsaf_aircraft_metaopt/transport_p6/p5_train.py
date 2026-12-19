"""P5: constrained TC-FSAF on measured source records only. CPU reference."""
import os
for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[k]='1'
import argparse,hashlib,json,math
from pathlib import Path
import numpy as np
from design import ROOT,X,XB,T,SEED,read,values,verify,manifest
from meta import load_sources,kernel
from p4_train import inner_loop,td,train

COVERAGE_SHA='0b40cb9d5401a7001ab913dedc5737a04332ec857dea07d26a967ce1214b0477'


def sha(path):
    return hashlib.sha256(path.read_bytes().replace(b'\r\n',b'\n')).hexdigest()


def pilot():
    """Pinned v0.3 RCAIDE coverage only. No reuse of the X000 or holdout labels."""
    verify()
    path=ROOT/'validation/p4_coverage_v03.json'
    if sha(path)!=COVERAGE_SHA:
        raise ValueError('Coverage snapshot mismatch')
    doc=json.loads(path.read_text())
    rows=doc['rows']
    tasks={r['task_id']:values(r,T) for r in read('tasks') if r['split']=='source' and r['batch']=='1'}
    wings={r['design_id']:values(r,X) for r in read('wings') if r['use']=='fit'}
    ids=sorted({k.split('_')[-1] for k in rows})
    if (doc['model']!='transport-tutorial-v0.3' or len(rows)!=64 or len(ids)!=8
            or len({r['request_id'] for r in rows.values()})!=64):
        raise ValueError('Unexpected pilot matrix')
    x=np.array([[wings[i][k] for k in X] for i in ids])
    data={}
    for k,t in tasks.items():
        fuel,viol=[],[]
        for i in ids:
            r=rows[k+'_'+i]
            valid=r['feasible']
            if (r['mission_calls']<1 or r['vlm_calls']!=30*r['mission_calls']
                or not math.isfinite(r['throttle_max']) or r['throttle_max']<=0
                or valid!=(r['throttle_max']<=1)
                or (valid and (r['codes'] or not 0<r['fuel']<math.inf))
                or (not valid and (r['fuel'] is not None or r['codes']!=['throttle_margin']))):
                raise ValueError(k+i)
            fuel.append(r['fuel'] if valid else np.nan)
            viol.append(max(0.,r['throttle_max']-1))
        data[k]=(t,x,np.array(fuel),np.array(viol))
    return data,COVERAGE_SHA


def full(folder,batches):
    # Run on the collector revision matching run.json, including the model and package hashes.
    data,digest=load_sources(folder,batches)
    out={}
    requests=set()
    for task,(t,x,y) in data.items():
        v=[]
        for i in range(len(x)):
            key=f'{task}_X{i+1:03}'
            row=json.loads((folder/(key+'.json')).read_bytes())
            r=row['record']
            h=r['history'][-1]
            if (row['job']['job_id']!=key or r['termination']!='CONVERGED'
                    or r['request_id'] in requests or r['feasible']!=np.isfinite(y[i])
                    or not np.array_equal([r['x'][k] for k in X],x[i])):
                raise ValueError(key)
            requests.add(r['request_id'])
            margins=[h['throttle_margin'],h['throttle_min'],h['stall_margin']/1.3,
                     h['tank_margin_kg']/h['design']['fuel_kg'],
                     h['mtow_margin_kg']/h['mtow_limit_kg'],h['mzfw_margin_kg']/h['mzfw_limit_kg'],
                     h['min_thrust_N']/h['design']['static_N']]
            if not np.isfinite(margins).all() or (min(margins)>=0)!=r['feasible']:
                raise ValueError('Inconsistent margins '+key)
            v.append(max(0.,-min(margins)))
        out[task]=(t,x,y,np.array(v))
    return out,digest


def state(x,y,v,seen,pool,budget):
    # Only observed prefix may supply labels. The kernel smoother is a soft
    # feasibility estimate with beta prior, not a calibrated probability.
    ok=np.isfinite(y[seen])
    w=kernel(x[seen],x[pool])
    p=(.5+ok@w)/(1+w.sum(0))
    if ok.any():
        ids=np.asarray(seen)[ok]
        f=y[ids]
        unit=max(np.ptp(f),.05*np.median(f),1e-6)
        score=(f[0]-f)/unit
    else:
        ids=np.asarray(seen)
        score=-np.log1p(10*v[ids])
    K=kernel(x[ids],x[ids])+1e-5*np.eye(len(ids))
    cross=kernel(x[ids],x[pool])
    weights=np.linalg.solve(K,cross)
    mu=score.mean()+(score-score.mean())@weights
    sigma=np.sqrt(np.maximum(1-(weights*cross).sum(0),0.))
    return np.column_stack((mu,sigma,np.full(len(pool),score.max()),
                            np.full(len(pool),len(seen)/budget),p)).astype('float32')


def reward(y,v,seen,j):
    obs=y[seen]
    f=obs[np.isfinite(obs)]
    if np.isfinite(y[j]):
        if not len(f):
            return 1.
        return float(max(0.,(f.min()-y[j])/max(.05*f.min(),1.)))
    if len(f):
        return -.1-min(.9,float(v[j]))
    return float(np.tanh(np.log1p(10*v[seen].min())-np.log1p(10*v[j])))


def rollout(net,target,item,seed,steps,adapted=True):
    task,raw,y,v=item
    n=len(raw)
    if n not in (8,96):
        raise ValueError('Unknown design pool')
    start,cut,budget=(2,4,6) if n==8 else (32,48,64)
    x=(raw-XB[:,0])/np.ptp(XB,axis=1)
    order=np.random.default_rng(seed).permutation(n).tolist()
    seen,pool=order[:start],order[start:]
    support,query=[],[]
    current=state(x,y,v,seen,pool,budget)
    fast=None
    while len(seen)<budget:
        if len(seen)==cut:
            fast=(inner_loop(net,target,support,task,steps) if adapted else net.theta.detach())
        a=0 if fast is None else int(net.scores(current,task,fast).argmax())
        j=pool.pop(a)
        r=reward(y,v,seen,j)
        seen.append(j)
        done=len(seen)==budget
        nxt=np.zeros((1,5),dtype='f') if done else state(x,y,v,seen,pool,budget)
        (support if fast is None else query).append((current,a,r,nxt,done))
        current=nxt
    return support,query,fast,seen


def one_task(net,target,item,seed,inner_steps):
    task,_,y,v=item
    support,query,fast,seen=rollout(net,target,item,seed,inner_steps)
    chase=(net.theta-fast).square().sum()/net.particles
    q=td(net,target,fast,query,task)[0].mean()
    good=[i for i,j in enumerate(seen) if np.isfinite(y[j])]
    info=dict(seed=seed,charged=len(seen),unique=len(set(seen)),order=seen,
              first_feasible=good[0]+1 if good else None,feasible=len(good),
              min_violation=float(v[seen].min()),
              best_kg=float(np.nanmin(y[seen])) if good else None,
              chaser=chase.detach().item(),query_td=q.detach().item())
    return chase+q,info


if __name__=='__main__':
    p=argparse.ArgumentParser()
    choice=p.add_mutually_exclusive_group(required=True)
    choice.add_argument('--pilot',action='store_true')
    choice.add_argument('--source',type=Path)
    p.add_argument('--theta710',type=Path)
    p.add_argument('--model',choices=('tc','fsaf'),default='tc')
    p.add_argument('--batches',type=int,choices=range(1,5),default=1)
    p.add_argument('--steps',type=int,default=1)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    if a.steps<1 or (a.source and not a.theta710) or (a.pilot and a.batches!=1):
        p.error('Full training requires theta710. Pilot uses batch 1 only. Steps must be positive.')
    data,digest=pilot() if a.pilot else full(a.source,a.batches)
    cfg=dict(mode='aircraft_coverage_v03' if a.pilot else 'aircraft_full',model=a.model,
             source_sha=digest,tables=manifest(),seed=SEED,inner=5,features=5,
             tasks=list(data),init='scratch' if not a.theta710 else hashlib.sha256(a.theta710.read_bytes()).hexdigest(),
             files={k:sha(ROOT/k) for k in ['policy.py','p4_train.py','p5_train.py','meta.py','design.py']})
    train(data,cfg,a.output,a.steps,a.theta710,features=5,task_fn=one_task)
