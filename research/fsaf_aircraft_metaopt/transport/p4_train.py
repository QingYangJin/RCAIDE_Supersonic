"""P4 finite-pool TC training. Synthetic and measured runs have incompatible signatures."""
import os
for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[key]='1'
import argparse,copy,hashlib,json,math,time
from pathlib import Path
import numpy as np
import torch
from torch.nn import functional as F
from design import BOUNDS,X,XB,T,SEED,ROOT,read,values,verify,manifest
from meta import episode,load_sources
from policy import Ensemble,pad


def synthetic(batches):
    """Task-conditioned shifted quadratics with constraints, no aircraft labels."""
    x=np.array([[float(r[k]) for k in X] for r in read('wings') if r['use']=='fit'])
    u=(x-XB[:,0])/np.ptp(XB,axis=1)
    rng=np.random.default_rng(2817)
    W=rng.normal(size=(4,len(X)))
    data={}
    for row in read('tasks'):
        if row['split']!='source' or int(row['batch'])>batches:
            continue
        task=values(row,T)
        t=2*(np.array([task[k] for k in T])-BOUNDS[:,0])/np.ptp(BOUNDS,axis=1)-1
        centre=.5+.39*np.tanh(t@W)
        y=1+((u-centre)**2*(1+centre)).sum(1)
        y[u[:,0]+u[:,1] < .48+.14*t[0]]=np.nan
        data[row['task_id']]=(task,x,y)
    return data


def td(model,target,theta,transitions,task):
    """Per particle Double-DQN Huber loss using a frozen target including its encoder."""
    x,mask=pad([z[0] for z in transitions])
    nxt,nmask=pad([z[3] for z in transitions])
    actions=torch.tensor([z[1] for z in transitions],dtype=torch.long)
    if (actions<0).any() or (actions>=mask.sum(1)).any():
        raise ValueError('Action outside unpadded pool')
    tau=torch.tensor([[task[k] for k in T]],dtype=x.dtype).expand(len(x),-1)
    curr=model(x,tau,theta,mask)[:,torch.arange(len(x)),actions]
    with torch.no_grad():
        act=model(nxt,tau,theta,nmask).argmax(-1,keepdim=True)
        q=target(nxt,tau,mask=nmask).gather(-1,act).squeeze(-1)
        rewards=torch.tensor([z[2] for z in transitions],dtype=x.dtype)
        alive=torch.tensor([not z[4] for z in transitions],dtype=x.dtype)
        expected=rewards+.98*alive*q
    return F.smooth_l1_loss(curr,expected,reduction='none').mean(1),expected


@torch.no_grad()
def direction(theta,grad,n_tensors):
    # Match scripts/fsaf_svgd.py (original FSAF kernel, not the P3 RBF heuristic).
    p=len(theta)
    dist=F.pdist(theta)
    h=dist.mean().square()/math.log(p)
    if not torch.isfinite(h) or h<=0:
        raise FloatingPointError('Particle collapse')
    i,j=torch.triu_indices(p,p,1)
    d=theta.new_zeros((p,p))
    d[i,j]=dist
    k=torch.exp(-(d+d.T)/(h+1))
    repulse=(theta*k.sum(1,keepdim=True)-k@theta)/h
    return (k@grad-repulse)/n_tensors


def inner_loop(model,target,support,task,steps):
    q=model.theta.detach()
    for _ in range(steps):
        q=q.detach().requires_grad_()
        loss,_=td(model,target,q,support,task)
        g,=torch.autograd.grad(loss.sum(),q)
        q=q.detach()-.01*direction(q,g,len(list(model.layout(model.latent))))
        if not torch.isfinite(q).all():
            raise FloatingPointError('Invalid adapted particles')
    return q


def one_task(model,target,item,seed,inner_steps):
    task,x,y=item
    cache=[]
    def inner(net,support,t):
        cache.append(inner_loop(net,target,support,t,inner_steps))
        return cache[0]
    _,query,seen,stats=episode(model,task,x,y,seed,inner=inner)
    fast,=cache
    # Chaser targets a detached adapted ensemble. Encoder is shared, outside theta.
    # Its only meta-gradient comes from the query TD loss with detached particles.
    chase=(model.theta-fast).square().sum()/model.particles
    query_td=td(model,target,fast,query,task)[0].mean()
    objective=chase+query_td
    info=dict(seed=seed,charged=stats['charged'],infeasible=stats['infeasible_charged'],
              unique=stats['unique'],chaser=chase.detach().item(),query_td=query_td.detach().item(),
              best48=float(np.nanmin(y[seen[:48]])),best64=float(np.nanmin(y[seen])),
              prefix_hash=hashlib.sha256(bytes(seen[:48])).hexdigest())
    return objective,info


def encvec(net):
    if net.encoder is None:
        return torch.zeros(1)
    return torch.nn.utils.parameters_to_vector(net.encoder.parameters()).detach().clone()


def train(data,cfg,out,steps,theta710=None,*,task_fn=one_task,features=4):
    torch.set_num_threads(1)
    torch.manual_seed(cfg['seed'])
    base=Ensemble(0)
    if theta710:
        base.initialize_710(theta710)
    net=base
    if cfg['model']=='tc' or features!=4:
        net=Ensemble(8 if cfg['model']=='tc' else 0,features=features)
        net.expand(base.theta.detach())
    initial=encvec(net)
    target=copy.deepcopy(net).requires_grad_(False).eval()
    optim=torch.optim.Adam(net.parameters(),lr=.001)
    out.mkdir(parents=True,exist_ok=True)
    ckpt=out/'latest.pt'
    history=[]
    if ckpt.is_file():
        old=torch.load(ckpt,map_location='cpu',weights_only=True)
        if old['config']!=cfg:
            raise ValueError('Incompatible checkpoint. Use a fresh output directory.')
        net.load_state_dict(old['model'])
        target.load_state_dict(old['target'])
        optim.load_state_dict(old['optimizer'])
        history=old['history']
        if len(history)!=old['step'] or steps<len(history):
            raise ValueError('Invalid resume step')
    elif any(out.iterdir()):
        raise ValueError('Nonempty output with no checkpoint')
    for i in range(len(history),steps):
        start=time.perf_counter()
        if i%5==0:
            target.load_state_dict(net.state_dict())
        rng=np.random.default_rng([cfg['seed'],i])
        keys=rng.choice(list(data),3,replace=False).tolist()
        optim.zero_grad(set_to_none=True)
        rows={}
        for key in keys:
            try:
                loss,rows[key]=task_fn(net,target,data[key],int(rng.integers(2**31)),cfg['inner'])
            except Exception as e:
                raise RuntimeError(f'Failed source {key} at step {i+1}') from e
            (loss/len(keys)).backward()
        norm=torch.nn.utils.clip_grad_norm_(net.parameters(),1.,error_if_nonfinite=True)
        optim.step()
        if not all(torch.isfinite(v).all() for v in net.parameters()):
            raise FloatingPointError('Nonfinite weights')
        info=dict(step=i+1,target_version=i-i%5,tasks=rows,grad=float(norm),
                  encoder_delta=float((encvec(net)-initial).norm()),
                  particle_delta=float((net.theta-target.theta).detach().norm()),
                  step_seconds=time.perf_counter()-start)
        history.append(info)
        tmp=ckpt.with_suffix('.tmp')
        torch.save(dict(config=cfg,step=i+1,model=net.state_dict(),target=target.state_dict(),
                        optimizer=optim.state_dict(),history=history),tmp)
        tmp.replace(ckpt)
        print(i+1,keys,'encoder',info['encoder_delta'],'grad',float(norm),
              'seconds',round(info['step_seconds'],2),flush=True)
    receipt=dict(config=cfg,history=history,checkpoint_sha256=hashlib.sha256(ckpt.read_bytes()).hexdigest())
    (out/'receipt.json').write_text(json.dumps(receipt,allow_nan=False,indent=2)+'\n')
    return net,target


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--mode',choices=('synthetic','aircraft'),required=True)
    p.add_argument('--model',choices=('tc','fsaf'),default='tc')
    p.add_argument('--batches',type=int,choices=range(1,5),default=1)
    p.add_argument('--inner',type=int,choices=range(1,11),default=5)
    p.add_argument('--seed',type=int,default=SEED)
    p.add_argument('--steps',type=int,default=2)
    p.add_argument('--theta710',type=Path)
    p.add_argument('--source',type=Path)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    verify()
    if a.steps<1:
        p.error('Positive steps required')
    if a.mode=='aircraft':
        if not a.source or not a.theta710:
            p.error('Aircraft mode requires --source and verified --theta710')
        data,digest=load_sources(a.source,a.batches)
    else:
        if a.source:
            p.error('Synthetic runs never read aircraft labels')
        data=synthetic(a.batches)
        digest='synthetic-quadratic-v1'
    cfg=dict(mode=a.mode,model=a.model,seed=a.seed,inner=a.inner,source_ids=list(data),
             task_order=T,source_digest=digest,tables=manifest(),target_interval=5,
             init='scratch' if not a.theta710 else hashlib.sha256(a.theta710.read_bytes()).hexdigest(),
             torch_version=str(torch.__version__),numpy_version=np.__version__,
             files={f:hashlib.sha256((ROOT/f).read_bytes().replace(b'\r\n',b'\n')).hexdigest()
                    for f in ('p4_train.py','meta.py','policy.py','design.py')})
    train(data,cfg,a.output,a.steps,a.theta710)


if __name__=='__main__':
    main()
