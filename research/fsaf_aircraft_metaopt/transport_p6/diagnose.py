"""Compute paired task diagnostics on source fit data, without reading holdouts."""
import argparse,csv,itertools,math
from pathlib import Path
import numpy as np
from scipy.stats import spearmanr
from meta import load_sources


def compare(data):
    for a,b in itertools.combinations(data,2):
        _,x,y=data[a]
        _,x2,v=data[b]
        if not np.array_equal(x,x2):
            raise ValueError('Different geometry order')
        f,g=np.isfinite(y),np.isfinite(v)
        ok=f&g
        n=int(ok.sum())
        row=dict(source_a=a,source_b=b,common_feasible=n,
                 feasible_a=int(f.sum()),feasible_b=int(g.sum()),
                 feasible_jaccard=n/max(1,int((f|g).sum())),
                 rho=None,top10_overlap=None)
        if n>=10 and np.ptp(y[ok])>0 and np.ptp(v[ok])>0:
            row['rho']=float(spearmanr(y[ok],v[ok]).statistic)
            k=math.ceil(.1*n)
            ia=set(np.argsort(y[ok])[:k])
            ib=set(np.argsort(v[ok])[:k])
            row['top10_overlap']=len(ia&ib)/k
        yield row


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--source',type=Path,default=Path('runs/source'))
    p.add_argument('--batches',type=int,choices=range(1,5),default=4)
    a=p.parse_args()
    data,digest=load_sources(a.source,a.batches)
    pairs=list(compare(data))
    path=a.source/f'pairs_{digest[:12]}.csv'
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(pairs[0]))
        w.writeheader()
        w.writerows(pairs)
    print(len(pairs),'pairs in',path)
