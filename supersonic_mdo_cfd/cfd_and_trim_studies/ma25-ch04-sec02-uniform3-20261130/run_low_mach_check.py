"""Low-speed incompressible cross-check where the compressible iteration stalled."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import math
import shutil
import subprocess
import sys

run = Path(__file__).resolve().parent
sys.path.insert(0,str(run.parent / "ma35-m02-incidence-limited-20261130"))
import study

grid = run / "with-v-tail/coarse"
base = dict(tuple(v.strip() for v in l.split("=",1))
            for l in (grid/"chapter4-M0.25-a+0.00/case.cfg").read_text().splitlines()
            if "=" in l)
for k in ("REF_DIMENSIONALIZATION","FREESTREAM_TEMPERATURE","FREESTREAM_PRESSURE"):
    del base[k]
speed = .25*math.sqrt(1.4*287.05*288.15)
def do_case(alpha):
    folder = grid / f"chapter4-lowMach-M0.25-a{alpha:+05.2f}"
    folder.mkdir(exist_ok=True)
    rad = math.radians(alpha)
    cfg = dict(base, SOLVER="INC_EULER", AOA=alpha, CONV_NUM_METHOD_FLOW="FDS",
               INC_DENSITY_INIT=1.225, INC_TEMPERATURE_INIT=288.15,
               INC_NONDIM="INITIAL_VALUES", REF_VELOCITY=speed,
               INC_VELOCITY_INIT=f"( {speed*math.cos(rad)}, 0, {speed*math.sin(rad)} )",
               SCREEN_OUTPUT="( INNER_ITER, RMS_PRESSURE, LIFT, DRAG, MOMENT_Y )",
               CFL_NUMBER=8.0, ITER=420)
    (folder/"case.cfg").write_text("".join(f"{k}= {v}\n" for k,v in cfg.items()))
    print("START",alpha,flush=True)
    with (folder/"solver.log").open("w") as stream:
        rc=subprocess.run([str(study.exp.solve.SU2),"-t","1","case.cfg"],stdout=stream,
                          stderr=subprocess.STDOUT,cwd=folder).returncode
    rec=dict(mach=.25,alpha_deg=alpha,exit_code=rc,stable=False)
    if rc == 0:
        study.read_history(folder/"history.csv",rec,False)
    study.exp.write_json(folder/"result.json",rec)
    print(rec,flush=True)
with ThreadPoolExecutor(max_workers=3) as pool:
    list(pool.map(do_case,(0.,3.,6.)))
