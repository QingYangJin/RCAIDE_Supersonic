"""Paired in-sample diagnostics only. Never infer aircraft benefit from this output."""
from pathlib import Path
import argparse,hashlib,json
import numpy as np
import torch
from design import XB
from meta import gp_state
from p4_train import synthetic,Ensemble


def load(folder,name):
    path=folder/'latest.pt'
    obj=torch.load(path,map_location='cpu',weights_only=True)
    cfg=obj['config']
    if cfg['mode']!='synthetic' or cfg['model']!=name:
        raise ValueError('Synthetic runs only')
    model=Ensemble(8 if name=='tc' else 0)
    model.load_state_dict(obj['model'])
    return obj,model,hashlib.sha256(path.read_bytes()).hexdigest()


def summary(tc,base):
    torch.set_num_threads(1)
    runs=[load(tc,'tc'),load(base,'fsaf')]
    a,b=[r[0] for r in runs]
    if a['step']!=b['step'] or any(v!=b['config'][k] for k,v in a['config'].items() if k!='model'):
        raise ValueError('Different training conditions')
    for h,j in zip(a['history'],b['history'],strict=True):
        if h['tasks'].keys()!=j['tasks'].keys() or any(
            x['prefix_hash']!=j['tasks'][k]['prefix_hash'] or x['seed']!=j['tasks'][k]['seed']
            for k,x in h['tasks'].items()):
            raise ValueError('Unpaired prefix')
    data=list(synthetic(len(a['config']['source_ids'])//8).values())
    result={'scope':'synthetic source only, no holdout or aircraft results',
            'setup':a['config'],'steps':a['step']}
    # Descriptive training traces only. The two policies change after every step.
    delta=[x['best64']-j['tasks'][k]['best64'] for h,j in zip(a['history'],b['history'])
           for k,x in h['tasks'].items()]
    result['paired_best64_counts']=dict(tc_lower=sum(d<0 for d in delta),
                                        equal=sum(d==0 for d in delta),
                                        fsaf_lower=sum(d>0 for d in delta))
    for obj,net,digest in runs:
        history=obj['history']
        rows=[v for h in history for v in h['tasks'].values()]
        differences=[]
        for i,(task,x,y) in enumerate(data):
            order=np.random.default_rng(749+i).permutation(len(x))
            init=y[order[:32]]
            init=init[np.isfinite(init)]
            state=gp_state((x-XB[:,0])/np.ptp(XB,axis=1),y,order[:48],order[48:],
                           np.median(init),np.ptp(np.quantile(init,[.25,.75])),64)
            q=net.scores(state,task)
            p=net.scores(state,data[(i+1)%len(data)][0])
            differences.append([int(q.argmax()!=p.argmax()),int(not np.array_equal(q.argsort(),p.argsort())),
                                float(np.std(q-p))])
        result[obj['config']['model']]=dict(sha256=digest,episodes=len(rows),
            source_tasks_seen=len({k for h in history for k in h['tasks']}),
            total_charged=sum(r['charged'] for r in rows),infeasible_charged=sum(r['infeasible'] for r in rows),
            mean_query_td=float(np.mean([r['query_td'] for r in rows])),
            max_grad=max(h['grad'] for h in history),encoder_delta=history[-1]['encoder_delta'],
            seconds=sum(h['step_seconds'] for h in history),condition_swaps=len(data),
            winner_changes=sum(v[0] for v in differences),order_changes=sum(v[1] for v in differences),
            average_std_change=float(np.mean([v[2] for v in differences])))
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('tc',type=Path)
    p.add_argument('base',type=Path)
    a=p.parse_args()
    print(json.dumps(summary(a.tc,a.base),allow_nan=False,indent=2))
