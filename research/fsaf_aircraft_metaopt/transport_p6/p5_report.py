"""Reproducible in-pool checks, not independent migration results."""
from pathlib import Path
import argparse,copy,hashlib,json
import numpy as np
import torch
from p5_train import pilot,rollout,sha,ROOT
from policy import Ensemble


def report(tc,fsaf):
    torch.set_num_threads(1)
    data,digest=pilot()
    out=dict(scope='8 tasks, 8 coverage designs, retrospective development only',
             source_sha=digest,feasible={k:int(np.isfinite(v[2]).sum()) for k,v in data.items()})
    shared=None
    for key,path in [('tc',tc),('fsaf',fsaf)]:
        raw=path/'latest.pt'
        checkpoint=torch.load(raw,map_location='cpu',weights_only=True)
        cfg=checkpoint['config']
        history=checkpoint['history']
        cs=hashlib.sha256(raw.read_bytes()).hexdigest()
        if (cfg['model']!=key or cfg['source_sha']!=digest or
            any(sha(ROOT/k)!=v for k,v in cfg['files'].items()) or
            json.loads((path/'receipt.json').read_text())['checkpoint_sha256']!=cs):
            raise ValueError('Checkpoint mismatch')
        rows=[(k,r) for h in history for k,r in h['tasks'].items()]
        prefixes=[(k,r['seed'],r['order'][:4]) for k,r in rows]
        if shared is not None and prefixes!=shared:
            raise ValueError('Unpaired training')
        shared=prefixes
        model=Ensemble(8 if key=='tc' else 0,features=5)
        target=copy.deepcopy(model).requires_grad_(False)
        model.load_state_dict(checkpoint['model'])
        target.load_state_dict(checkpoint['target'])
        stats=dict(sha256=cs,steps=len(history),episodes=len(rows),init=cfg['init'],
                   charged=sum(r['charged'] for k,r in rows),seconds=sum(r['step_seconds'] for r in history),
                   encoder_delta=history[-1]['encoder_delta'],max_grad=max(h['grad'] for h in history),
                   per_task_episodes={t:sum(k==t for k,r in rows) for t in data})
        for adapted in (False,True):
            changes=0
            hits=[]
            for i,(task,item) in enumerate(data.items()):
                t,_,y,v=item
                other=list(data.values())[(i+1)%len(data)][0]
                for seed in range(3):
                    _,q,fast,seq=rollout(model,target,item,113+seed,5,adapted)
                    s=q[0][0]
                    changes+=int(model.scores(s,t,fast).argmax()!=model.scores(s,other,fast).argmax())
                    good=[j+1 for j,k in enumerate(seq) if np.isfinite(y[k])]
                    hits.append((task,good[0] if good else None,float(min(v[seq]))))
            times=[i for _,i,_ in hits if i is not None]
            stats['adapted' if adapted else 'frozen']=dict(episodes=len(hits),first_query_condition_swap_changes=changes,
                found_feasible=len(times),mean_first_feasible_if_found=float(np.mean(times)),
                mean_min_violation=float(np.mean([v for _,_,v in hits])))
        out[key]=stats
    return out


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('tc',type=Path)
    p.add_argument('fsaf',type=Path)
    args=p.parse_args()
    print(json.dumps(report(args.tc,args.fsaf),indent=2,allow_nan=False))
