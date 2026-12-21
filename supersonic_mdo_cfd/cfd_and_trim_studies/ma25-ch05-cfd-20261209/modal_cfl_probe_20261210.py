
"""A single-step pitch convergence check at a lower pseudo-time CFL."""
import json
import os
import subprocess
from batch import MPI, SU2, ROOT, config

source = ROOT / "cruise-h24.3-direct-pitch-unsteady"
probe = ROOT / "modal24-probe-pitch-step256"
target = ROOT / "modal24-probe-pitch-lowcfl-step256"
target.mkdir()
for filename in ("fluid.su2", "restart_00254.dat", "restart_00255.dat"):
    os.link(source/filename, target/filename)
settings = config(probe/"case.cfg")
settings.update(CFL_NUMBER="0.5")
(target/"case.cfg").write_text("".join(f"{k}= {v}\n" for k,v in settings.items()), encoding="ascii")
with (target/"solver.log").open("w") as out, (target/"solver.err").open("w") as err:
    run = subprocess.run([str(MPI),"-n","2",str(SU2),"-t","1","case.cfg"],
        cwd=target, stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW)
(target/"solver-exit.json").write_text(json.dumps({"returncode":run.returncode}), encoding="ascii")
raise SystemExit(run.returncode)
