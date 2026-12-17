"""Finite-pool source episodes. Never replace missing fuel labels with simulator guesses."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[key]='1'
import argparse,hashlib,json
from pathlib import Path
import numpy as np
import torch
from scipy.spatial.distance import cdist
from scipy.linalg import cho_factor,cho_solve
from design import X,T,XB,SEED,VERSION,read,values,verify
from collect import MODEL,metadata
from policy import Ensemble,adapt,chaser


def load_sources(folder,batches):
    verify()
    meta=json.loads((folder/'run.json').read_text())
    if meta!=metadata():
        raise ValueError('Collector version mismatch')
    groups={}
    digest=hashlib.sha256()
    for row in read('source_jobs'):
        if row['use']!='fit' or row['split']!='source' or int(row['batch'])>batches:
            continue
        path=folder/(row['job_id']+'.json')
        raw=path.read_bytes()
        digest.update(raw)
        d=json.loads(raw)
        r=d['record']
        if (d['job']!=row or r['task']!=values(row,T) or r['x']!=values(row,X)
                or r['model_version']!=MODEL or r['outcome']!='SOLVED'
                or r['n_mission_calls']<1 or r['vlm_calls']!=30*r['n_mission_calls']
                or len(r['history'])!=r['n_mission_calls'] or r['cache_hit']
                or not r['billable'] or not all(h['mission_calls']==1 and h['vlm_calls']==30
                and h['segment_converged']==[True]*7 for h in r['history'])):
            raise ValueError('Invalid measurement '+str(path))
        y=r['objective_fuel_kg']
        if r['feasible']:
            if y is None or not np.isfinite(y) or y<=0 or r['failure_codes'] or y!=r['history'][-1]['burn_kg']:
                raise ValueError('Invalid feasible record')
        elif y is not None or not r['failure_codes']:
            raise ValueError('Invalid infeasible record')
        task,xs,ys=groups.setdefault(row['task_id'],(r['task'],[],[]))
        xs.append([r['x'][k] for k in X])
        ys.append(y if y is not None else np.nan)
    if len(groups)!=8*batches or any(len(x)!=96 for _,x,_ in groups.values()):
        raise ValueError('Incomplete batch')
    return {k:(t,np.array(x),np.array(y)) for k,(t,x,y) in groups.items()},digest.hexdigest()


def kernel(x,z):
    r=np.sqrt(5)*cdist(x,z)/(.3*np.sqrt(x.shape[1]))
    return (1+r+r*r/3)*np.exp(-r)


def gp_state(x,y,seen,idx,ref,scale,budget):
    valid=[j for j in seen if np.isfinite(y[j])]
    obs=y[valid]
    h=x[valid]
    cross=kernel(h,x[idx])
    L=cho_factor(kernel(h,h)+1.01e-6*np.eye(len(h)))
    weights=cho_solve(L,cross)
    mu=obs.mean()+(obs-obs.mean())@weights
    sig=(obs.std() or 1.)*np.sqrt(np.maximum(1-(cross*weights).sum(0),0))
    return np.column_stack(((ref-mu)/scale,sig/scale,
                            np.full(len(idx),(ref-min(obs))/scale),
                            np.full(len(idx),len(seen)/budget))).astype('float32')


def episode(model,task,raw_x,y,seed,budget=64,adapted=True,inner=None):
    # Each new state is built strictly from the charged prefix.
    x=(raw_x-XB[:,0])/np.ptp(XB,axis=1)
    if not 48<budget<=len(x):
        raise ValueError('Need an autonomous query and enough source data')
    order=np.random.default_rng(seed).permutation(len(x)).tolist()
    seen,pool=order[:32],order[32:]
    init=y[seen]
    init=init[np.isfinite(init)]
    if len(init)<2:
        raise ValueError('Too few feasible initial points')
    ref=np.median(init)
    scale=max(np.ptp(np.quantile(init,[.25,.75])),init.std()*1e-4,1e-6)
    state=gp_state(x,y,seen,pool,ref,scale,budget)
    support,query=[],[]
    fast=None
    while len(seen)<budget:
        if len(seen)==48:
            if not adapted:
                fast=model.theta.detach()
            elif inner is not None:
                fast=inner(model,support,task).detach()
            else:
                fast=adapt(model,model.theta,support,task,track=False).detach()
        if fast is None:
            # Uniform sampling without replacement from shuffled pool.
            act=0
        else:
            act=int(model.scores(state,task,fast).argmax())
        old=np.nanmin(y[seen])
        new=pool.pop(act)
        reward=max(0.,(old-y[new])/scale) if np.isfinite(y[new]) else -.1
        seen.append(new)
        terminal=len(seen)==budget
        nxt=(np.zeros((1,4),dtype='float32') if terminal else
             gp_state(x,y,seen,pool,ref,scale,budget))
        (support if fast is None else query).append((state,act,reward,nxt,terminal))
        state=nxt
    stats=dict(charged=len(seen),unique=len(set(seen)),
               repeat_requests=0,billable=len(seen),
               infeasible_charged=sum(1 for j in seen if not np.isfinite(y[j])),
               initial_observed=32,adapted=bool(adapted))
    return support,query,seen,stats


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--source',type=Path,default=Path('runs/source'))
    p.add_argument('--model',choices=['fsaf','tc'],required=True)
    p.add_argument('--batches',type=int,choices=range(1,5),default=4)
    p.add_argument('--steps',type=int,default=100)
    p.add_argument('--seed',type=int,default=SEED)
    p.add_argument('--theta710',type=Path)
    p.add_argument('--scratch',action='store_true')
    p.add_argument('--output',type=Path)
    p.add_argument('--execute',action='store_true')
    a=p.parse_args()
    verify()
    if not a.execute:
        print(f'Dry run: {a.model}, {8*a.batches} source tasks, 96 fit rows each. No training.')
        return
    if bool(a.theta710)==a.scratch or not a.output or a.steps<1:
        p.error('Select --theta710 FILE or --scratch, plus --output RUN_DIRECTORY and positive --steps')
    data,digest=load_sources(a.source,a.batches)
    torch.manual_seed(a.seed)
    torch.set_num_threads(1)
    base=Ensemble(latent=0)
    if a.theta710:
        base.initialize_710(a.theta710)
    model=base
    if a.model=='tc':
        model=Ensemble(latent=8)
        model.expand(base.theta.detach())
    opt=torch.optim.Adam(model.parameters(),lr=1e-4)
    cfg=dict(seed=a.seed,model=a.model,latent=model.latent,source_sha256=digest,
             source_ids=list(data),task_order=T,init='scratch' if a.scratch else 'theta710',
             budget=64,version=VERSION,meta_batch=4,evaluator=MODEL,
             implementation=[hashlib.sha256(Path(__file__).with_name(f).read_bytes()).hexdigest()
                             for f in ('policy.py','meta.py','design.py','collect.py')])
    a.output.mkdir(parents=True,exist_ok=True)
    final=a.output/'latest.pt'
    start=0
    if final.exists():
        old=torch.load(final,map_location='cpu',weights_only=True)
        if old['config']!=cfg:
            raise ValueError('Checkpoint configuration mismatch')
        model.load_state_dict(old['model'])
        opt.load_state_dict(old['optim'])
        start=old['step']
    for i in range(start,a.steps):
        rng=np.random.default_rng([a.seed,i])
        ids=rng.choice(list(data),size=4,replace=False).tolist()
        opt.zero_grad(set_to_none=True)
        value=0.
        totals={}
        for key in ids:
            t,x,y=data[key]
            s,q,_,stats=episode(model,t,x,y,int(rng.integers(2**31)),adapted=True)
            loss=chaser(model,t,s,q)/len(ids)
            loss.backward()
            value+=float(loss.detach())
            for kk,vv in stats.items():
                if isinstance(vv,(int,float)):
                    totals[kk]=totals.get(kk,0)+vv
        norm=torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True)
        opt.step()
        if not all(torch.isfinite(w).all() for w in model.parameters()):
            raise FloatingPointError('Invalid parameters')
        tmp=final.with_suffix('.tmp')
        torch.save(dict(step=i+1,model=model.state_dict(),optim=opt.state_dict(),config=cfg),tmp)
        tmp.replace(final)
        info=dict(step=i+1,loss=value,grad_norm=float(norm),tasks=ids,episode_stats=totals)
        with (a.output/'metrics.jsonl').open('a') as f:
            f.write(json.dumps(info)+'\n')
        print(info,flush=True)


if __name__=='__main__':
    main()
