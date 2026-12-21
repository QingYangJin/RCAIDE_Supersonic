"""Continue a direct case from its own solution if force drift is material."""
import argparse
from statistics import mean
import json
from pathlib import Path
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
import direct

def refine(spec,iterations,ranks):
    tag,alpha=spec.split(':')
    case=direct.study.case_path(direct.HERE/tag,3.5,float(alpha))
    first=direct.history(case/'history.csv')
    old=json.loads((case/'result.json').read_text())
    n=old.get("passes",1)
    receipt=case/f'pass-{n:02d}'
    receipt.mkdir(exist_ok=False)
    for name in ('case.cfg','history.csv','solver.log','result.json','restart.dat'):
        (case/name).replace(receipt/name)
    cfg={}
    for l in (receipt/'case.cfg').read_text().splitlines():
        if '=' in l and not l.lstrip().startswith('%'):
            k,v=l.split('=',1)
            cfg[k.strip()]=v.strip()
    cfg.update(ITER=str(iterations),RESTART_SOL='YES',SOLUTION_FILENAME=f'{receipt.name}/restart.dat')
    (case/'case.cfg').write_text(''.join(f'{k}= {v}\n' for k,v in cfg.items()))
    print('CONTINUE',spec,n,flush=True)
    with (case/'solver.log').open('w') as f:
        code=subprocess.run([shutil.which('mpiexec'),'-n',str(ranks),str(direct.study.exp.solve.SU2),'-t','1','case.cfg'],
                            cwd=case,stdout=f,stderr=subprocess.STDOUT).returncode
    out=old.copy()
    out.update(exit_code=code,passes=n+1,stable=False)
    if code==0:
        direct.study.read_history(case/'history.csv',out,True)
        rows=direct.history(case/'history.csv')
        start=old.get('rms_rho_first',first[0]['rms[Rho]'])
        out.update(cfz=mean(r['CFz'] for r in rows[-30:]),rms_rho_last=rows[-1]['rms[Rho]'],
                   rms_rho_first=start,residual_drop=start-rows[-1]['rms[Rho]'],
                   iterations=old['iterations']+len(rows))
        out['stable']=bool(out['residual_drop']>=2 and
                      max(out['cl_span'],out['cd_span'],out['cm_span'])<=3e-4 and out['cd_p']>0)
    (case/'result.json').write_text(json.dumps(out,indent=2))
    print('END',spec,out,flush=True)

if __name__=='__main__':
    prs=argparse.ArgumentParser()
    prs.add_argument('cases',nargs='+')
    prs.add_argument('--iters',type=int,default=150)
    prs.add_argument('--workers',type=int,default=3)
    prs.add_argument('--ranks',type=int,default=4)
    a=prs.parse_args()
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        list(pool.map(lambda x:refine(x,a.iters,a.ranks),a.cases))
