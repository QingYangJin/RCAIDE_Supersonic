"""Retry the unsteady low-speed screening point from its existing restart."""
import json
from pathlib import Path
import subprocess

from study import HERE, case_path, read_history, root, exp

directory = case_path(root((.8,-3.,.5)), .2, 3.)
target = directory.with_name(directory.name + "-retry")
target.mkdir(exist_ok=True)
initial = json.loads((directory/"result.json").read_text())
if not (target/"result.json").is_file():
    config = (directory/"case.cfg").read_text()
    config = config.replace("CFL_NUMBER= 8","CFL_NUMBER= 4").replace("ITER= 400","ITER= 180")
    config += f"RESTART_SOL= YES\nSOLUTION_FILENAME= ../{directory.name}/restart.dat\n"
    (target/"case.cfg").write_text(config)
    with (target/"solver.log").open("w",encoding="utf-8") as logfile:
        solver = subprocess.run(["mpiexec","-n","2",str(exp.solve.SU2),"-t","1","case.cfg"],
                                cwd=target,stdout=logfile,stderr=subprocess.STDOUT)
    reduced = dict(mach=.2,alpha_deg=3.,iter_limit=180,exit_code=solver.returncode,
                   stable=False,mesh="coarse",order=1,case=str(target.relative_to(HERE)))
    if solver.returncode == 0:
        read_history(target/"history.csv",reduced,False)
        rkey="rms[P]"
        def residuals(path):
            import csv
            with path.open() as stream:
                return [{k.strip():v for k,v in r.items()} for r in csv.DictReader(stream,skipinitialspace=True)]
        r0 = float(residuals(directory/"history.csv")[0][rkey])
        r1 = float(residuals(target/"history.csv")[-1][rkey])
        reduced["residual_drop"] = r0-r1
        reduced["restart_accepted"] = str(directory.relative_to(HERE))
        reduced["stable"] = bool(reduced["residual_drop"] >= 2.
                                 and max(reduced.get("cl_span",1.),reduced.get("cd_span",1.)) <= 3e-4)
    (target/"result.json").write_text(json.dumps(reduced,indent=2))
    print(reduced,flush=True)

