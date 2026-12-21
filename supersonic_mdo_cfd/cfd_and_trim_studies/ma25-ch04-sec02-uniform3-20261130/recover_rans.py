"""Repeat the SA pilot on the same grid with a smaller step and line preconditioner."""
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np

run = Path(__file__).resolve().parent
sys.path.insert(0, str(run.parent / "ma35-m02-incidence-limited-20261130"))
import study
grid = run/"mesh-rans-80000-20"
first=grid/"m3.5-a+4.5-m1-sa-airframe"
folder=grid/"m3.5-a+4.5-m1-sa-hllc-low-cfl"
folder.mkdir(exist_ok=True)
cfg=dict(tuple(p.strip() for p in line.split("=",1))
         for line in (first/"case.cfg").read_text().splitlines() if "=" in line)
cfg.update(CFL_NUMBER="0.35", CFL_REDUCTION_TURB="0.2",
           CONV_NUM_METHOD_FLOW="HLLC", LINEAR_SOLVER_PREC="ILU",
           LINEAR_SOLVER_ITER="8", ITER="140")
def stats(path):
    with path.open() as stream:
        reader=csv.reader(stream,skipinitialspace=True)
        names=[name.strip() for name in next(reader)]
        arr=np.array(list(reader), dtype=float)
    rho,cl,cd,cm = [arr[:,names.index(name)] for name in ("rms[Rho]","CL","CD","CMy")]
    return dict(iterations=len(arr), first_density_residual=float(rho[0]),
                final_density_residual=float(rho[-1]), density_drop=float(rho[0]-rho[-1]),
                last_cl=float(cl[-1]),last_cd=float(cd[-1]),last_cm=float(cm[-1]),
                last30_cl_span=float(np.ptp(cl[-30:])), last30_cd_span=float(np.ptp(cd[-30:])))
summary=stats(first/"history.csv")
study.exp.write_json(first/"diagnostic.json",dict(status="terminated_after_divergence",**summary))
(folder/"case.cfg").write_text("".join(f"{k}= {v}\n" for k,v in cfg.items()))
print("START safe SA",flush=True)
with (folder/"solver.log").open("w") as stream:
    rc=subprocess.run([shutil.which("mpiexec"),"-n","8",str(study.exp.solve.SU2),"-t","1","case.cfg"],
                      stdout=stream,stderr=subprocess.STDOUT,cwd=folder).returncode
rec=dict(status="completed" if rc == 0 else "solver_failed",exit_code=rc)
if (folder/"history.csv").exists() and (folder/"history.csv").stat().st_size > 1000:
    rec.update(stats(folder/"history.csv"))
study.exp.write_json(folder/"diagnostic.json",rec)
print(rec,flush=True)

