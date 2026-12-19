"""Separate P5 diagnostic store. No mutations to the old design table or source ledger."""
import os
for key in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS'):
    os.environ[key]='1'
import argparse,csv
from pathlib import Path
import numpy as np
from design import ROOT,read,T,X,XB,values,verify,sliced,scale
from backend import setup
from collect import metadata,write
from evaluate import evaluate


def proposals():
    # Independent LHS strata. A paired thrust-only diagnostic comes first.
    for parent in ('X093','X022'):
        x=values(next(r for r in read('wings') if r['design_id']==parent),X)
        yield dict(design_id='D'+parent[1:],stratum='paired_x15',**dict(x,x15=.40))
    # Secondary one-variable sensitivity point, excluded from the LHS.
    ref=values(next(r for r in read('wings') if r['design_id']=='X093'),X)
    yield dict(design_id='M093',stratum='paired_x15',**dict(ref,x15=.39))
    for prefix,n in [('H',32),('G',16)]:
        bounds=XB.copy()
        if prefix=='H':
            bounds[0]=[400,520]
            bounds[14]=[.375,.40]
        for i,u in enumerate(sliced(8,n//8,17,20261218+n)):
            yield dict(design_id=f'{prefix}{i+1:03}',stratum='focused' if prefix=='H' else 'global',
                       **dict(zip(X,np.round(scale(u,bounds),11))))


def trace_segment(r,s,area):
    # In RCAIDE LEADS 1.5 compute_thurst.py FD2 is linear in throttle at fixed
    # conditions. Reconstruct full-throttle thrust per engine at each solved point.
    th=np.array(list(r['throttle_by_engine'].values()))
    force=np.array([r['thrust_by_engine'][k] for k in r['throttle_by_engine']])
    if len(th)!=2 or not np.allclose(force.sum(0),r['thrust'],rtol=1e-5,atol=.1):
        raise ValueError('Engine thrust accounting failed')
    q=np.asarray(s.state.conditions.freestream.dynamic_pressure).ravel()
    drag=q*area*np.array(r['cd'])
    accel=np.gradient(r['tas'],r['t'])
    rows=[]
    for i in range(len(q)):
        req=float(r['thrust'][i])
        full=[float(f/u) if u>1e-8 else None for f,u in zip(force[:,i],th[:,i])]
        avail=sum(full) if None not in full else None
        rows.append(dict(tag=r['tag'],i=i,alt_m=r['alt'][i],tas_ms=r['tas'][i],mach=r['mach'][i],
                         mass_kg=r['mass'][i],time_s=r['t'][i],tas_rate_ms2=float(accel[i]),
                         drag_N=float(drag[i]),required_body_x_N=req,throttle=float(th[:,i].max()),
                         full_per_engine_N=full,margin_N=None if avail is None else avail-req))
    return rows


def run(task_id,design_id,out):
    verify()
    row=next(r for r in read('tasks') if r['task_id']==task_id and r['split']=='source')
    designs={r['design_id']:r for r in [*proposals(),*[w for w in read('wings') if w['use']=='fit']]}
    x=values(designs[design_id],X)
    out.mkdir(parents=True,exist_ok=False)
    g=setup(out)
    original=g.extract
    fix=g.fix_mass
    areas=[]
    def save_area(an,oew):
        areas.append(float(an["cruise"].vehicle.reference_area))
        return fix(an,oew)
    g.fix_mass=save_area
    history=[]
    def capture(result):
        recs=original(result)
        points=[z for r,s in zip(recs,result.segments,strict=True) for z in trace_segment(r,s,areas[-1])]
        history.append(points)
        return recs
    g.extract=capture
    record=evaluate(g,values(row,T),x)
    obj=dict(task_id=task_id,design_id=design_id,metadata=metadata(),record=record,
             peaks=[max(rr,key=lambda r:r['throttle']) for rr in history])
    write(out/'summary.json',obj)
    write(out/'points.json',history)
    print(task_id,design_id,record['outcome'],record['failure_codes'],obj['peaks'][-1:] or record.get('traceback'))
    if record['outcome']!='SOLVED':
        raise SystemExit(1)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--plan',action='store_true')
    p.add_argument('--task')
    p.add_argument('--design')
    p.add_argument('--out',type=Path)
    args=p.parse_args()
    if args.plan:
        rows=list(proposals())
        with (ROOT/'validation/p5_designs.csv').open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
            w.writeheader()
            w.writerows(rows)
    elif args.out and args.task and args.design:
        run(args.task,args.design,args.out)
    else:
        p.error('Specify --plan or --task --design --out')
