# -*- coding: utf-8 -*-
"""P5 16-task extension runner: common33 x S4_09-S4_16 = 264 jobs (v0.3)."""
import os, sys, json, time, subprocess, argparse, csv
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
ROOT = Path(__file__).resolve().parent
TASKS = ['S4_09','S4_10','S4_11','S4_12','S4_13','S4_14','S4_15','S4_16']
def design_ids():
    with (ROOT/'validation/p5_designs_common33.csv').open(encoding='utf-8-sig', newline='') as f:
        return [r['design_id'] for r in csv.DictReader(f)]
def run_job(task, design, folder, logdir):
    out=logdir/(task+'_'+design+'.out'); err=logdir/(task+'_'+design+'.err'); t0=time.time()
    cmd=[sys.executable, str(ROOT/'p5_ext_probe.py'), '--task', task, '--design', design, '--out', str(folder/(task+'_'+design))]
    env=dict(os.environ)
    for k in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'): env[k]='1'
    env['MPLBACKEND']='Agg'; env['PYTHONIOENCODING']='utf-8'
    with open(out,'w',encoding='utf-8') as fo, open(err,'w',encoding='utf-8') as fe:
        rc=subprocess.run(cmd,cwd=str(ROOT),stdout=fo,stderr=fe,env=env).returncode
    return task, design, rc, time.time()-t0
if __name__=='__main__':
    ap=argparse.ArgumentParser(); ap.add_argument('--workers',type=int,default=8); a=ap.parse_args()
    folder=ROOT/'runs/p5_16task'; logdir=folder/'_logs'; logdir.mkdir(parents=True,exist_ok=True)
    todo=[]
    for t in TASKS:
        for d in design_ids():
            if not (folder/(t+'_'+d)/'summary.json').exists(): todo.append((t,d))
    print('todo',len(todo),'workers',a.workers,flush=True)
    t0=time.time(); ok=0; results=[]
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs={ex.submit(run_job,t,d,folder,logdir):(t,d) for t,d in todo}
        for f in as_completed(futs):
            t,d,rc,dt=f.result(); results.append(dict(task=t,design=d,rc=rc,seconds=dt)); ok+=rc==0
            print('done',len(results),'/',len(todo),t,d,'rc',rc,'dt',round(dt,1),'elapsed',round(time.time()-t0,1),flush=True)
    json.dump(dict(ok=ok,total=len(todo),wall_s=time.time()-t0,results=results),open(folder/'_runner_summary.json','w'),indent=1)
    print('SUMMARY',ok,'/',len(todo),'wall',round(time.time()-t0,1))