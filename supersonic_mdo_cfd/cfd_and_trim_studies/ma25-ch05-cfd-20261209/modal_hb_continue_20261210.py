
"""Continue the three-phase pitch calculation with a longer inner loop."""
import json
import os
import subprocess
from batch import ROOT, MPI, SU2, config

source = ROOT / "modalhb24-pitch-3phase"
target = ROOT / "modalhb24-pitch-3phase-continued"
target.mkdir()
os.link(source/"fluid.su2",target/"fluid.su2")
for i in range(3):
    os.link(source/f"restart_{i}.dat",target/f"input_{i}.dat")
settings = config(source/"case.cfg")
settings.update(INNER_ITER="360", RESTART_SOL="YES", SOLUTION_FILENAME="input.dat",
                SCREEN_WRT_FREQ_INNER="20")
(target/"case.cfg").write_text("".join(f"{k}= {v}\n" for k,v in settings.items()), encoding="ascii")
with (target/"solver.log").open("w") as out, (target/"solver.err").open("w") as err:
    run = subprocess.run([str(MPI),"-n","2",str(SU2),"-t","1","case.cfg"],
        cwd=target, stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW)
(target/"solver-exit.json").write_text(json.dumps({"returncode":run.returncode}), encoding="ascii")
raise SystemExit(run.returncode)
