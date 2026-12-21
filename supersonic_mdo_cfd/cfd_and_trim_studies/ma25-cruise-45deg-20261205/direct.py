"""Direct Mach 3.5 Euler cases around body alpha=4.5 degrees."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import csv
import hashlib
import json
import os
import shutil
from statistics import mean
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ARCH = HERE.parent / 'ma25-cruise-altitude-trim-20261205'
TAIL = HERE.parent / 'ma25-vtail-aft-small-20261201'
sys.path.insert(0, str(HERE.parent/'ma35-m02-incidence-limited-20261130'))
import study
study.HERE = HERE
study.exp.VARIANT = 'airframe'
sources = {
    'main-zero': (ARCH/'elevator+0.00',4.65),
    'check-zero': (ARCH/'verification/elevator+0.00',4.95),
    'check-up5': (ARCH/'verification/elevator+5.00',4.95),
    'check-down5': (ARCH/'verification/elevator-5.00',4.95),
    'main-up5': (ARCH/'elevator+5.00',4.65),
    'fixed-inc17': (TAIL/'area-165-aft-3-inc-17',5.0),
    'fixed-inc18': (TAIL/'area-165-aft-3-inc-18',5.0),
}
def history(file):
    with file.open(newline='') as f:
        r=csv.reader(f,skipinitialspace=True)
        names=[x.strip() for x in next(r)]
        return list(dict(zip(names,map(float,row))) for row in r)

def run(pair,ranks=4,iters=205):
    tag,alpha=pair
    original,a0=sources[tag]
    source=study.case_path(original,3.5,a0)
    folder=HERE/tag
    dest=study.case_path(folder,3.5,alpha)
    dest.mkdir(parents=True,exist_ok=True)
    mesh=source.parent/'fluid.su2'
    link=dest.parent/'fluid.su2'
    try:
        os.link(mesh,link)
    except FileExistsError:
        pass
    if not os.path.samefile(mesh,link):
        raise RuntimeError(f'Unexpected mesh at {link}')
    if not (folder/'design.json').exists() and (original/'design.json').is_file():
        shutil.copy2(original/'design.json',folder/'design.json')
    cfg={}
    for line in (source/'case.cfg').read_text().splitlines():
        if '=' in line and not line.lstrip().startswith('%'):
            k,v=line.split('=',1)
            cfg[k.strip()]=v.strip()
    cfg.update(AOA=f'{alpha:g}',ITER=str(iters))
    restart=source/'restart.dat'
    if restart.exists():
        warm_file=dest/'input.dat'
        try:
            os.link(restart,warm_file)
        except FileExistsError:
            if not os.path.samefile(restart,warm_file):
                raise
        cfg.update(RESTART_SOL='YES',SOLUTION_FILENAME='input.dat')
    else:
        cfg.pop('RESTART_SOL',None)
        cfg.pop('SOLUTION_FILENAME',None)
        cfg['ITER']='435'
    (dest/'case.cfg').write_text(''.join(f'{k}= {v}\n' for k,v in cfg.items()))
    print('START',tag,alpha,flush=True)
    with (dest/'solver.log').open('w') as f:
        code=subprocess.run([shutil.which('mpiexec'),'-n',str(ranks),str(study.exp.solve.SU2),'-t','1','case.cfg'],
                       cwd=dest,stdout=f,stderr=subprocess.STDOUT).returncode
    out=dict(tag=tag,alpha_deg=alpha,exit_code=code,warm_start=restart.exists(),source=str(source))
    if code == 0:
        study.read_history(dest/'history.csv',out,True)
        rows=history(dest/'history.csv')
        out.update(cfz=mean(row['CFz'] for row in rows[-30:]),rms_rho_last=rows[-1]['rms[Rho]'])
        out['stable']=bool(out['residual_drop']>=2 and
                    max(out['cl_span'],out['cd_span'],out['cm_span'])<=3e-4 and out['cd_p']>0)
    (dest/'result.json').write_text(json.dumps(out,indent=2))
    print('END',tag,alpha,out,flush=True)

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument('cases',nargs='+')
    p.add_argument('--workers',type=int,default=5)
    p.add_argument('--ranks',type=int,default=4)
    p.add_argument('--iters',type=int,default=205)
    args=p.parse_args()
    pairs=[(t,float(a)) for t,a in (x.split(':') for x in args.cases)]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for result in pool.map(lambda x:run(x,args.ranks,args.iters), pairs):
            pass
