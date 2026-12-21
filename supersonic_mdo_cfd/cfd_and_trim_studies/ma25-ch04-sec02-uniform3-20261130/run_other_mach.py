"""Run fixed-control Euler screening points at the four report Mach numbers."""
from concurrent.futures import ThreadPoolExecutor
import csv
from pathlib import Path
import shutil
import subprocess
import sys

run = Path(__file__).resolve().parent
sys.path.insert(0, str(run.parent / "ma35-m02-incidence-limited-20261130"))
import study

grid = run / "with-v-tail/coarse"
reference = grid / "M3.5-a+4.50-m2/case.cfg"
base = dict(tuple(x.strip() for x in line.split("=", 1))
            for line in reference.read_text().splitlines() if "=" in line)
for k in ("RESTART_SOL", "SOLUTION_FILENAME"):
    del base[k]

# ISA values at the chapter's sea level, 11 km, 12.5 km, and 20 km stations.
conditions = {
    0.25: (101325., 288.15, (0., 3., 6.)),
    0.85: (22632.06, 216.65, (0., 3., 6.)),
    1.20: (17864.05, 216.65, (0., 3., 6.)),
    2.50: (5474.889, 216.65, (0., 3., 6.)),
}

def execute(mach, pressure, temperature, alpha):
    folder = grid / f"chapter4-M{mach:g}-a{alpha:+05.2f}"
    folder.mkdir(exist_ok=True)
    cfg = dict(base, MACH_NUMBER=mach, AOA=alpha, FREESTREAM_PRESSURE=pressure,
               FREESTREAM_TEMPERATURE=temperature, ITER=320, CFL_NUMBER=2.0,
               MUSCL_FLOW="NO")
    (folder/"case.cfg").write_text("".join(f"{k}= {v}\n" for k, v in cfg.items()))
    command = [shutil.which("mpiexec"), "-n", "2", str(study.exp.solve.SU2), "-t", "1", "case.cfg"]
    print("START", mach, alpha, flush=True)
    with (folder/"solver.log").open("w") as log:
        status = subprocess.run(command, cwd=folder, stdout=log, stderr=subprocess.STDOUT).returncode
    report = dict(mach=mach, alpha_deg=alpha, exit_code=status, stable=False)
    if not status:
        study.read_history(folder/"history.csv", report, True)
    study.exp.write_json(folder/"result.json", report)
    print("END", mach, alpha, report, flush=True)

with ThreadPoolExecutor(max_workers=4) as pool:
    jobs = [pool.submit(execute, mach, pressure, temperature, a)
            for mach, (pressure, temperature, angles) in conditions.items() for a in angles]
    for job in jobs:
        job.result()
