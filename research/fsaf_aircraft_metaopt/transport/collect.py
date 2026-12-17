"""Single-worker CLI. No solver on import, no implicit production sweep."""
import os
for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):
    os.environ[k]='1'
import argparse,hashlib,json,math,time
from pathlib import Path
from importlib.metadata import version
from design import verify,manifest,read,values,T,X,X0,VERSION,ROOT
from sizing import MODEL,ANCHORS,seed_fuel,close_mass
from backend import G2,TUTORIAL,setup,solve
from evaluate import evaluate


def metadata():
    files=[G2,G2.with_name('wing_tank.py'),TUTORIAL]+[ROOT/(f+'.py') for f in
                 ('backend','calibration','design','evaluate','sizing','profile4','collect')]
    hashes={f.name:hashlib.sha256(f.read_bytes().replace(b'\r\n',b'\n')).hexdigest() for f in files}
    return dict(version=VERSION,model=MODEL,tables=manifest(),files=hashes,
                packages={p:version(p) for p in ['rcaide-leads','numpy','scipy','trimesh','shapely']})


def clean(v):
    if isinstance(v,dict):
        return {k:clean(z) for k,z in v.items()}
    if isinstance(v,(list,tuple)):
        return [clean(z) for z in v]
    return None if isinstance(v,float) and not math.isfinite(v) else v


def write(path,data):
    raw=json.dumps(clean(data),allow_nan=False,indent=2)
    with path.open('x',encoding='utf8') as stream:
        stream.write(raw+'\n')


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--folder',type=Path,required=True)
    choose=p.add_mutually_exclusive_group(required=True)
    choose.add_argument('--job',help='One source job_id, e.g. S4_01_X000')
    choose.add_argument('--probe',help='One W01..W74 at reference geometry')
    choose.add_argument('--anchor',type=int,choices=(1,2,3))
    choose.add_argument('--demo',action='store_true')
    choose.add_argument('--large',action='store_true')
    choose.add_argument('--baseline',action='store_true')
    p.add_argument('--first-only',action='store_true',help='Anchor diagnostic, no objective')
    p.add_argument('--execute',action='store_true')
    a=p.parse_args()
    verify()
    if a.first_only and not a.anchor:
        p.error('--first-only requires --anchor')
    row=None
    x=X0
    if a.job:
        row=next((r for r in read('source_jobs') if r['job_id']==a.job and
                  r['split']=='source'),None)
        if row is None:
            p.error('Unknown source job')
        t,x,key=values(row,T),values(row,X),a.job
    elif a.probe:
        row=next((r for r in read('tasks') if r['task_id']==a.probe and
                  r['split'] in ('probe','edge')),None)
        if row is None:
            p.error('Unknown probe')
        t,key=values(row,T),a.probe
    elif a.anchor:
        t=ANCHORS[a.anchor-1]
        key=f'anchor{a.anchor}'+('_first' if a.first_only else '')
    elif a.large:
        t,x,key=dict(zip(T,[.78,6500.,55000.,9650.])),dict(X0,x1=460.,x15=.40),'large'
    elif a.demo:
        t,x,key=dict(zip(T,[.71,900.,18000.,8800.])),dict(X0,x15=.39),'demo'
    else:
        t,x,key=ANCHORS[0],None,'tutorial_baseline'
    print(key,t,x,flush=True)
    if not a.execute:
        return
    folder=a.folder
    folder.mkdir(exist_ok=True,parents=True)
    info=folder/'run.json'
    if not info.exists():
        write(info,metadata())
    if json.loads(info.read_text())!=metadata():
        raise ValueError('Different environment or model. Use a new folder.')
    path=folder/(key+'.json')
    if path.exists():
        raise FileExistsError(path)
    g=setup(folder)
    if a.baseline:
        rec=g.evaluate_aircraft(g.X0,g.TASK_MATRIX['T01'],use_cache=False)
        rec['vlm_calls']=g.vlm_call_count()
    elif a.first_only:
        start=time.perf_counter()
        rec=dict(task=t,x=x,outcome='DIAGNOSTIC',objective_fuel_kg=None,mission_calls=0)
        try:
            d=close_mass(t,x,seed_fuel(t,x))
            rec['design']=d
            solve(g,t,d,rec)
        except Exception as exc:
            rec.update(outcome='ERROR',error=repr(exc))
        rec.update(vlm_calls=g.vlm_call_count(),wall_s=time.perf_counter()-start)
    else:
        rec=evaluate(g,t,x)
    write(path,dict(job=row,record=rec))
    print(key,rec['outcome'],rec.get('failure_codes'),path)
    if rec['outcome']=='ERROR':
        raise SystemExit(1)


if __name__=='__main__':
    main()
