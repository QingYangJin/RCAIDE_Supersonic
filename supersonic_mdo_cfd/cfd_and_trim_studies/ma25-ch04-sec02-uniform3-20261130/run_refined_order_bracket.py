"""Compare second-order forces and moments across the refined cruise bracket."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys

run = Path(__file__).resolve().parent
sys.path.insert(0, str(run.parent / "ma35-m02-incidence-limited-20261130"))
import study

def case(alpha):
    base = run / "with-v-tail/refined" / f"M3.5-a{alpha:+05.2f}"
    folder = base.with_name(base.name+"-m2-limited")
    folder.mkdir(exist_ok=True)
    cfg_path = base.parent / "M3.5-a+4.50-m2-limited/case.cfg"
    cfg = dict(tuple(x.strip() for x in line.split("=",1))
               for line in cfg_path.read_text().splitlines() if "=" in line)
    cfg.update(AOA=str(alpha), SOLUTION_FILENAME=f"../{base.name}/restart.dat")
    (folder/"case.cfg").write_text("".join(f"{k}= {v}\n" for k,v in cfg.items()))
    print("START",alpha,flush=True)
    with (folder/"solver.log").open("w") as log:
        status=subprocess.run([shutil.which("mpiexec"),"-n","5",str(study.exp.solve.SU2),
            "-t","1","case.cfg"],cwd=folder,stdout=log,stderr=subprocess.STDOUT).returncode
    record=dict(mach=3.5,alpha_deg=alpha,order=2,exit_code=status,stable=False)
    if not status:
        study.read_history(folder/"history.csv",record,True)
    study.exp.write_json(folder/"result.json",record)
    print(record,flush=True)

with ThreadPoolExecutor(max_workers=2) as pool:
    list(pool.map(case, (4.0,5.0)))
