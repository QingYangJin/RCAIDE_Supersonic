from concurrent.futures import ThreadPoolExecutor
import csv
from pathlib import Path
import shutil
import subprocess
import sys

run = Path(__file__).resolve().parent
sys.path.insert(0,str(run.parent / "ma35-m02-incidence-limited-20261130"))
import study
study.HERE = run

def improved_order():
    baseline = run / "with-v-tail/refined/M3.5-a+4.50"
    folder = baseline.with_name("M3.5-a+4.50-m2-limited")
    folder.mkdir(exist_ok=True)
    cfg = dict(tuple(s.strip() for s in line.split("=",1))
               for line in (baseline/"case.cfg").read_text().splitlines() if "=" in line)
    cfg.update(MUSCL_FLOW="YES", CFL_NUMBER="1.2", VENKAT_LIMITER_COEFF="0.1",
               ITER="360", RESTART_SOL="YES", SOLUTION_FILENAME="../M3.5-a+4.50/restart.dat")
    (folder/"case.cfg").write_text("".join(f"{k}= {v}\n" for k,v in cfg.items()))
    with (folder/"solver.log").open("w") as log:
        status = subprocess.run([shutil.which("mpiexec"),"-n","8",str(study.exp.solve.SU2),"-t","1","case.cfg"],
                               cwd=folder,stdout=log,stderr=subprocess.STDOUT).returncode
    record=dict(alpha_deg=4.5, mach=3.5, order=2, exit_code=status, stable=False)
    if not status:
        study.read_history(folder/"history.csv",record,True)
    study.exp.write_json(folder/"result.json",record)
    print(record,flush=True)

with ThreadPoolExecutor(max_workers=2) as pool:
    futures = [pool.submit(improved_order),
               pool.submit(study.run_case,run / "elevon-25.0",3.5,4.5,320,6)]
    for job in futures:
        job.result()
