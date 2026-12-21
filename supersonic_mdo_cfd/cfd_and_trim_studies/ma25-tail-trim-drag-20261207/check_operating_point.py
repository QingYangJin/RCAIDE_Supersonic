from pathlib import Path
from statistics import mean
import argparse
import csv
import json
import os
import shutil
import subprocess

from run import HERE, wing

def direct_check(name, alpha, iterations, ranks):
    folder = HERE/name
    case = wing.study.case_path(folder, 3.5, alpha)
    source = min(case.parent.glob('M3.5-a*/result.json'),
             key=lambda p: abs(json.loads(p.read_text())['alpha_deg']-alpha)).parent
    data = json.loads((source/'result.json').read_text())
    if not data['stable']:
        raise RuntimeError('Warm restart source did not pass force checks')
    case.mkdir(parents=True, exist_ok=True)
    near = case/'input.dat'
    if not near.exists():
        os.link(source/'restart.dat', near)
    else:
        if not os.path.samefile(near, source/'restart.dat'):
            raise ValueError('Unexpected restart source')
    config = {line.split('=',1)[0].strip():line.split('=',1)[1].strip()
              for line in (source/'case.cfg').read_text().splitlines()
              if line.strip() and not line.startswith('%') and '=' in line}
    config.update(AOA=str(alpha), ITER=str(iterations), RESTART_SOL='YES', SOLUTION_FILENAME='input.dat')
    (case/'case.cfg').write_text(''.join(f'{key}= {value}\n' for key,value in config.items()))
    command = [shutil.which('mpiexec'),'-n',str(ranks),
               str(wing.study.exp.solve.SU2),'-t','1','case.cfg']
    with (case/'solver.log').open('w') as log:
        p = subprocess.run(command,cwd=case,stdout=log,stderr=subprocess.STDOUT)
    p.check_returncode()
    row = dict(mach=3.5, alpha_deg=alpha, iter_limit=iterations, exit_code=p.returncode,
               mesh='coarse', order=1, restart_source=str(source))
    wing.study.read_history(case/'history.csv',row,True)
    with (case/'history.csv').open(newline='') as stream:
        reader = csv.reader(stream,skipinitialspace=True)
        headers = [value.strip() for value in next(reader)]
        records = list(reader)[-30:]
        row['cfz'] = mean(float(record[headers.index('CFz')]) for record in records)
    row['stable'] = (row['cd_p']>0 and max(row[f'{key}_span'] for key in ('cl','cd','cm')) <= .0001)
    row['check_method'] = 'Warm start at a nearby incidence with last 30 iteration variation <= 0.0001'
    (case/'direct-check.json').write_text(json.dumps(row,indent=2))
    print(json.dumps(row,indent=2),flush=True)

if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('name')
    cli.add_argument('alpha',type=float)
    cli.add_argument('--iterations',type=int,default=180)
    cli.add_argument('--ranks',type=int,default=5)
    args = cli.parse_args()
    direct_check(args.name,args.alpha,args.iterations,args.ranks)

