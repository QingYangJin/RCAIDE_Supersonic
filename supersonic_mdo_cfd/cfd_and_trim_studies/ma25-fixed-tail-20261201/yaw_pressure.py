import json
from pathlib import Path
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pressure_check import HERE, study

def solve(job):
    variant, beta = job
    root = HERE/variant/'airframe'/'coarse'
    src = root/'M3.5-a+5.50'/'case.cfg'
    if not src.exists():
        src = HERE/'without-tail'/'airframe'/'coarse'/'M3.5-a+4.50'/'case.cfg'
    case = root/f'M3.5-a+5.50-b{beta:+.2f}'
    case.mkdir(exist_ok=True)
    cfg = dict(line.split('= ',1) for line in src.read_text().splitlines() if '= ' in line)
    cfg.update(AOA='5.5', SIDESLIP_ANGLE=str(beta), ITER='280')
    (case/'case.cfg').write_text(''.join(f'{k}= {v}\n' for k,v in cfg.items()))
    cmd=[shutil.which('mpiexec'),'-n','3',str(study.exp.solve.SU2),'-t','1','case.cfg']
    with (case/'solver.log').open('w') as log:
        status=subprocess.run(cmd,cwd=case,stdout=log,stderr=subprocess.STDOUT).returncode
    result=dict(mach=3.5,beta_deg=beta,alpha_deg=5.5,exit_code=status,stable=False)
    if not status:
        study.read_history(case/'history.csv',result,True)
        import csv
        import numpy as np
        with (case/'history.csv').open() as f:
            records=list(csv.DictReader(f,skipinitialspace=True))
        for raw in ('CFy','CFz','CMz','CMx'):
            vals=[float({key.strip():val for key,val in row.items()}[raw]) for row in records[-30:]]
            result[raw]=float(np.mean(vals))
            result[raw+'_span']=float(np.ptp(vals))
    (case/'result.json').write_text(json.dumps(result,indent=2))
    print(result,flush=True)
if __name__=='__main__':
    with ThreadPoolExecutor(max_workers=2) as ex:
        list(ex.map(solve,[('candidate',2.),('candidate',-2.)]))

