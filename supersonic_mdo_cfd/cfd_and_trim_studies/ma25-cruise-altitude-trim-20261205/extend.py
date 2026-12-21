"""Extend a completed run on the same mesh; preserve the original receipt."""
from concurrent.futures import ThreadPoolExecutor
import json, pathlib, shutil, subprocess, sys
import run_polar as p
def restart(pair):
  delta,alpha=pair
  d=p.study.case_path(p.folder(delta),3.5,alpha)
  if not (d/'restart.dat').is_file():
    raise FileNotFoundError(d/'restart.dat')
  old=json.loads((d/'result.json').read_text())
  if old['stable']:
    return
  for name in ('case.cfg','result.json','history.csv','solver.log'):
    shutil.copy2(d/name, d/(name+'.initial'))
  (d/'restart.dat').rename(d/'initial-restart.dat')
  cfg=(d/'case.cfg').read_text().replace('ITER= 280','ITER= 125')
  cfg+='RESTART_SOL= YES\nSOLUTION_FILENAME= initial-restart.dat\n'
  (d/'case.cfg').write_text(cfg)
  with (d/'solver.log').open('w') as f:
    proc=subprocess.run([shutil.which('mpiexec'),'-n','4',str(p.study.exp.solve.SU2),'-t','1','case.cfg'],cwd=d,stdout=f,stderr=subprocess.STDOUT)
  out=dict(old,exit_code=proc.returncode,stable=False)
  if proc.returncode==0:
    p.study.read_history(d/'history.csv',out,True)
    def get(data):
      import csv
      with data.open(newline='') as ff:
        rr=csv.reader(ff,skipinitialspace=True)
        cols=[x.strip() for x in next(rr)]
        return cols,list(rr)
    cols,initial=get(d/'history.csv.initial')
    _,last=get(d/'history.csv')
    r=cols.index('rms[Rho]')
    out['restart_residual_drop']=out['residual_drop']
    out['residual_drop']=float(initial[0][r])-float(last[-1][r])
    out['iterations']=len(initial)+len(last)
    out['iter_limit']=405
    out['stable']=bool(out['residual_drop']>=2 and out['cl_span']<=3e-4 and out['cd_span']<=3e-4 and out['cm_span']<=3e-4 and out['cd_p']>0)
  (d/'result.json').write_text(json.dumps(out,indent=2))
  print(d,out,flush=True)
if __name__=='__main__':
  delta=float(sys.argv[1])
  with ThreadPoolExecutor(max_workers=2) as pool:
    list(pool.map(restart,[(delta,4.65),(delta,5.6)]))
