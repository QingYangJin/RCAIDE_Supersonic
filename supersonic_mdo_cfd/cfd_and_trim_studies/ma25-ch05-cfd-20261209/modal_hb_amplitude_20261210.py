
"""Run a matched harmonic-balance pitch/heave pair with a second amplitude."""
import argparse
import json
import math
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from batch import ROOT, MPI, SU2, config


def run(kind, scale, refined=False):
    source = ROOT / f"cruise-h24.3-direct-{kind}-unsteady"
    steady = ROOT / ("cruise-h24.3-direct-refined" if refined else "cruise-h24.3-direct")
    suffix = "-refined" if refined else f"-amp{scale}"
    target = ROOT / f"modalhb24-{kind}-3phase{suffix}"
    iterations = "450" if refined else "360"
    ranks = "4" if refined else "2"
    target.mkdir()
    os.link(steady/"fluid.su2" if refined else source/"fluid.su2",target/"fluid.su2")
    for i in range(3):
        os.link(steady/"restart.dat",target/f"input_{i}.dat")
    cfg = config(source/"case.cfg")
    key = "PITCHING" if kind == "pitch" else "PLUNGING"
    freq = max(abs(float(x)) for x in cfg[key+"_OMEGA"].split())
    cfg[key+"_AMPL"] = " ".join(f"{float(x)*scale:.12g}" for x in cfg[key+"_AMPL"].split())
    cfg.update(TIME_MARCHING="HARMONIC_BALANCE",TIME_DOMAIN="NO",
               INNER_ITER=iterations,ITER=iterations,TIME_INSTANCES="3",HB_PRECONDITION="YES",
               HB_PERIOD=f"{2*math.pi/freq:.12g}", OMEGA_HB=f"( 0, {freq}, {-freq} )",
               RESTART_SOL="YES",SOLUTION_FILENAME="input.dat",
               OUTPUT_WRT_FREQ=iterations,SCREEN_WRT_FREQ_INNER="20",
               CONV_FIELD="( LIFT, DRAG, MOMENT_Y )",CONV_STARTITER="60",
               CONV_CAUCHY_ELEMS="30",CONV_CAUCHY_EPS="1e-8")
    (target/"case.cfg").write_text("".join(f"{k}= {v}\n" for k,v in cfg.items()),encoding="ascii")
    print("START",target.name,flush=True)
    with (target/"solver.log").open("w") as out, (target/"solver.err").open("w") as err:
        proc = subprocess.run([str(MPI),"-n",ranks,str(SU2),"-t","1","case.cfg"],
            cwd=target, stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW)
    (target/"solver-exit.json").write_text(json.dumps({"returncode":proc.returncode}),encoding="ascii")
    print(kind, scale, proc.returncode, flush=True)
    return proc.returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--refined", action="store_true")
    refined = parser.parse_args().refined
    settings = [("pitch",1.),("heave",1.)] if refined else [("pitch",.5),("heave",1.),("heave",.5)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        pending = [pool.submit(run,*s,refined=refined) for s in settings]
        results = [worker.result() for worker in pending]
    raise SystemExit(int(any(results)))
