
"""Run independent periodic lateral excitations from the same steady flow."""
import json
import math
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from batch import ROOT, MPI, SU2, config

BASE = ROOT/"cruise-h24.3-direct"
SOURCES = {
    "pitch": ROOT/"cruise-h24.3-direct-pitch-unsteady",
    "heave": ROOT/"cruise-h24.3-direct-heave-unsteady",
    "roll": ROOT/"cruise-h24.3-direct-roll-unsteady",
    "yaw": ROOT/"cruise-h24.3-direct-yaw-unsteady",
    "sway": ROOT/"modal24-sway-64steps-90inner",
}


def solve_motion(kind, phases, ranks):
    source = SOURCES[kind]
    target = ROOT/f"modalhb24-{kind}-{phases}phase"
    target.mkdir()
    os.link(source/"fluid.su2",target/"fluid.su2")
    for i in range(phases):
        os.link(BASE/"restart.dat",target/f"input_{i}.dat")
    cfg = config(source/"case.cfg")
    key = "PLUNGING" if kind in ("heave","sway") else "PITCHING"
    freq = max(abs(float(x)) for x in cfg[key+"_OMEGA"].split())
    harmonics = [0] + [n*freq for i in range(1,phases//2+1) for n in (i,-i)]
    omega_cfg = "( " + ", ".join(f"{x:.12g}" for x in harmonics) + " )"
    cfg.update(TIME_MARCHING="HARMONIC_BALANCE",TIME_DOMAIN="NO",INNER_ITER="450",ITER="450",
               TIME_INSTANCES=str(phases),HB_PRECONDITION="YES",HB_PERIOD=f"{2*math.pi/freq:.12g}",
               OMEGA_HB=omega_cfg,RESTART_SOL="YES",SOLUTION_FILENAME="input.dat",
               OUTPUT_WRT_FREQ="450",SCREEN_WRT_FREQ_INNER="20",CONV_FIELD="( SIDEFORCE, MOMENT_X, MOMENT_Z )",
               CONV_STARTITER="60",CONV_CAUCHY_ELEMS="30",CONV_CAUCHY_EPS="1e-8")
    (target/"case.cfg").write_text("".join(f"{k}= {v}\n" for k,v in cfg.items()),encoding="ascii")
    print("START",target.name,flush=True)
    with (target/"solver.log").open("w") as out, (target/"solver.err").open("w") as err:
        proc = subprocess.run([str(MPI),"-n",str(ranks),str(SU2),"-t","1","case.cfg"],
            cwd=target, stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW)
    (target/"solver-exit.json").write_text(json.dumps({"returncode":proc.returncode}),encoding="ascii")
    print("DONE",target.name,proc.returncode,flush=True)
    return proc.returncode


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(solve_motion,kind,5,3) for kind in SOURCES]
        results = [job.result() for job in jobs]
    raise SystemExit(int(any(results)))
