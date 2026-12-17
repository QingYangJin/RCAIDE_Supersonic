"""Plan / diagnose a partial source batch without relaxing meta.load_sources."""
import argparse,json,math
from pathlib import Path
from collections import Counter
import numpy as np
from design import read,values,T,X,verify
from collect import metadata,MODEL
from diagnose import compare


def plan(n):
    if not 4<=n<=96:
        raise ValueError('Expected 4..96 fit designs')
    verify()
    ids=['X000']+[r['design_id'] for r in read('wings') if r['use']=='fit'][:n]
    jobs=[r for r in read('source_jobs') if r['split']=='source' and r['batch']=='1'
          and r['design_id'] in ids and r['use'] in ('reference','fit')]
    if len({r['job_id'] for r in jobs})!=8*(n+1):
        raise ValueError('Incomplete design')
    return jobs


def audit(folder,jobs):
    if json.loads((folder/'run.json').read_text())!=metadata():
        raise ValueError('Collector version mismatch')
    counts=Counter()
    codes=Counter()
    missing=[]
    data={}
    requests=set()
    for row in jobs:
        task_id=row['task_id']
        group=data.setdefault(task_id,dict(feasible=0,invalid=0,infeasible=0,fit={},reference=None))
        path=folder/(row['job_id']+'.json')
        if not path.is_file():
            missing.append(row['job_id'])
            continue
        d=json.loads(path.read_text())
        r=d['record']
        if (d['job']!=row or r['model_version']!=MODEL or r['task']!=values(row,T)
                or r['x']!=values(row,X) or not r['billable'] or r['cache_hit']
                or not r['request_id'] or r['request_id'] in requests):
            raise ValueError('Invalid or duplicate record '+row['job_id'])
        requests.add(r['request_id'])
        counts['mission_calls']+=r['n_mission_calls']
        counts['vlm_calls']+=r['vlm_calls']
        codes.update(r['failure_codes'])
        if r['outcome']!='SOLVED' or r['termination']!='CONVERGED':
            group['invalid']+=1
            continue
        y=r['objective_fuel_kg']
        if r['feasible']:
            if y is None or not math.isfinite(y) or y<=0 or r['failure_codes']:
                raise ValueError(row['job_id'])
            group['feasible']+=1
        else:
            if y is not None or not r['failure_codes']:
                raise ValueError(row['job_id'])
            group['infeasible']+=1
        if row['use']=='reference':
            group['reference']=r['feasible']
        else:
            group['fit'][row['design_id']]=y
    # Pair statistics use only matched solved designs. Missing or numerical errors
    # must not be silently treated as physical infeasibility or removed per pair.
    pairs=[]
    if not missing and not any(g['invalid'] for g in data.values()):
        groups={}
        for k,g in data.items():
            ids=sorted(g['fit'])
            groups[k]=(None,np.array(ids),np.array([g['fit'][i] for i in ids],float))
        pairs=list(compare(groups))
    return dict(planned=len(jobs),records=len(requests),missing=missing,counts=dict(counts),
                reasons=dict(codes),tasks=data,pairs=pairs)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--fit',type=int,default=8)
    p.add_argument('--folder',type=Path)
    a=p.parse_args()
    jobs=plan(a.fit)
    if a.folder:
        print(json.dumps(audit(a.folder,jobs),allow_nan=False,indent=2))
    else:
        print('\n'.join(r['job_id'] for r in jobs))
