"""CPU reference implementation. Particle layout matches theta_710 at latent=0."""
import hashlib,io,math
from pathlib import Path
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F
from design import BOUNDS,T


class Ensemble(nn.Module):
    def __init__(self,latent=8,width=200,particles=5,features=4):
        super().__init__()
        self.features=features
        self.latent=latent
        self.width=width
        self.particles=particles
        self.encoder=(nn.Sequential(nn.Linear(4,32),nn.SiLU(),nn.Linear(32,32),
                      nn.SiLU(),nn.Linear(32,latent)) if latent else None)
        self.register_buffer('lo',torch.tensor(BOUNDS[:,0],dtype=torch.float32))
        self.register_buffer('span',torch.tensor(np.ptp(BOUNDS,axis=1),dtype=torch.float32))
        rows=[]
        for _ in range(particles):
            layers=[]
            for n in [features+latent,2+latent]:
                dims=[n]+[width]*4+[1]
                for a,b in zip(dims,dims[1:]):
                    layers.extend(p.detach().flatten() for p in nn.Linear(a,b).parameters())
            rows.append(torch.cat(layers))
        self.theta=nn.Parameter(torch.stack(rows))

    def layout(self,z,features=None):
        for n in ((features or self.features)+z,2+z):
            dims=[n]+[self.width]*4+[1]
            for a,b in zip(dims,dims[1:]):
                yield (b,a)
                yield (b,)

    @torch.no_grad()
    def initialize_710(self,path):
        if self.width!=200 or self.particles!=5:
            raise ValueError('710 requires 5 particles and 200 hidden units')
        raw = Path(path).read_bytes()
        if hashlib.sha256(raw).hexdigest() != '2179ae9337fefb6ad620287f95c4ed61f135f00ac7f6998e7779d57c0cafebf0':
            raise ValueError('Unexpected theta_710 hash')
        loaded = torch.load(io.BytesIO(raw), map_location='cpu', weights_only=True)
        if loaded.dtype != torch.float32 or tuple(loaded.shape) != (self.particles, sum(map(math.prod, self.layout(0,4)))):
            raise ValueError('Unexpected theta_710 dtype/shape')
        self.expand(loaded)

    @torch.no_grad()
    def expand(self,base):
        # Zero new columns preserve the four-feature model exactly before training.
        if base.shape!=(self.particles,sum(map(math.prod,self.layout(0,4)))):
            raise ValueError('Incompatible base weights')
        offset=0
        pieces=[]
        for a,b in zip(self.layout(0,4),self.layout(self.latent)):
            n=math.prod(a)
            x=base[:,offset:offset+n].reshape(self.particles,*a)
            if a!=b:
                x=F.pad(x,(0,b[1]-a[1]))
            pieces.append(x.flatten(1))
            offset+=n
        self.theta.copy_(torch.cat(pieces,1))

    def forward(self,states,task,theta=None,mask=None):
        # [batch,candidates,features], [batch,4] in physical units; result [particles,batch,N].
        w=self.theta if theta is None else theta
        b,n,_=states.shape
        if task.shape!=(b,4) or states.shape[-1]!=self.features or n==0:
            raise ValueError('Invalid input dimensions')
        if mask is None:
            mask=torch.ones((b,n),device=states.device,dtype=torch.bool)
        if not mask.any(-1).all():
            raise ValueError('Empty action set')
        # Explicit indices. The value branch never reads latent columns as budget.
        v=states[:,:1,2:4]
        if self.encoder is not None:
            z=self.encoder(2*(task-self.lo)/self.span-1).unsqueeze(1)
            states=torch.cat((states,z.expand(-1,n,-1)),dim=-1)
            v=torch.cat((v,z),dim=-1)
        offset=0
        def mlp(x):
            nonlocal offset
            x=x.reshape(1,-1,x.shape[-1]).expand(len(w),-1,-1)
            for layer,d in enumerate([self.width]*4+[1]):
                end=offset+d*x.shape[-1]
                weight=w[:,offset:end].reshape(len(w),d,-1)
                bias=w[:,end:end+d].unsqueeze(1)
                x=x.bmm(weight.transpose(1,2))+bias
                if layer<4:
                    x=F.relu(x)
                offset=end+d
            return x.reshape(len(w),b,-1)
        advantage=mlp(states)
        value=mlp(v)
        centered=advantage-(advantage*mask).sum(-1,keepdim=True)/mask.sum(-1,keepdim=True)
        return (value+centered).masked_fill(~mask,-torch.inf)

    @torch.no_grad()
    def scores(self,state,task,theta=None):
        s=torch.as_tensor(state,dtype=self.theta.dtype).unsqueeze(0)
        t=torch.tensor([[task[k] for k in T]],dtype=self.theta.dtype)
        return self(s,t,theta).mean(0)[0].numpy()


def pad(states):
    n=max(map(len,states))
    x=np.zeros((len(states),n,states[0].shape[-1]),dtype='float32')
    mask=np.zeros((len(states),n),dtype=bool)
    for j,s in enumerate(states):
        x[j,:len(s)]=s
        mask[j,:len(s)]=True
    return torch.from_numpy(x),torch.from_numpy(mask)


def adapt(model,theta,steps,task,lr=.01,track=True,gamma=.98):
    """One differentiable SVGD step on Double-DQN transitions; fixed pre-step target."""
    x,m=pad([s[0] for s in steps])
    xn,mn=pad([s[3] for s in steps])
    a=torch.tensor([s[1] for s in steps],dtype=torch.long)
    if (a<0).any() or (a>=m.sum(1)).any():
        raise ValueError('Invalid action')
    r=torch.tensor([s[2] for s in steps],dtype=x.dtype)
    done=torch.tensor([s[4] for s in steps])
    tau=torch.tensor([[task[k] for k in T]],dtype=x.dtype).expand(len(steps),-1)
    idx=torch.arange(len(steps))
    current=model(x,tau,theta,m)[:,idx,a]
    with torch.no_grad():
        online=model(xn,tau,theta,mn)
        target=model(xn,tau,model.theta.detach(),mn)
        next_q=target.gather(-1,online.argmax(-1,keepdim=True)).squeeze(-1)
        y=r+gamma*(~done.bool())*next_q
    loss=F.smooth_l1_loss(current,y,reduction='none').mean(1).sum()
    grad,=torch.autograd.grad(loss,theta,create_graph=track)
    p=len(theta)
    if p<2:
        raise ValueError('Ensemble requires at least two particles')
    # Avoid pdist double-backward limitations.
    i,j=torch.triu_indices(p,p,1)
    dist=(theta[i]-theta[j]).square().sum(-1)
    h=(dist.detach().median()/math.log(p+1)).clamp_min(1e-8)
    d=theta.new_zeros((p,p)).index_put((i,j),dist)
    k=torch.exp(-(d+d.T)/h)
    repulse=2*(theta*k.sum(1,keepdim=True)-k@theta)/h
    update=(k@grad-repulse)/p
    if not torch.isfinite(update).all():
        raise FloatingPointError('Nonfinite SVGD update')
    return theta-lr*update


def chaser(model,task,support,query):
    """Support -> chaser. Additional support+query -> detached leader."""
    fast=adapt(model,model.theta,support,task)
    leader=adapt(model,fast.detach().requires_grad_(),support+query,task,track=False)
    return (fast-leader.detach()).square().sum()/model.particles
