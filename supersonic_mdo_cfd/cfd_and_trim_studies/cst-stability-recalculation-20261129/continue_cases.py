"""Replay the remaining static cases and refresh the data at each batch."""
import argparse
import json
import subprocess
import sys
import time

from solve import HERE, CONDITIONS, VARIANTS


def run_script(*arguments):
    command = [sys.executable, "-u", *arguments]
    print(" ".join(command[2:]), flush=True)
    result = subprocess.run(command, cwd=HERE)
    if result.returncode:
        print(f"Batch returned {result.returncode}", flush=True)
    return result.returncode


def existing_case(state, alpha, beta, variant):
    return (HERE / variant / "coarse" /
            f"{state}-a{alpha:+.3f}-b{beta:+.3f}-o1" / "exit.json")


def wait_for_cases(state, alpha, beta=0., timeout=1800):
    deadline = time.monotonic() + timeout
    paths = [existing_case(state,alpha,beta,variant) for variant in VARIANTS]
    while time.monotonic() < deadline:
        if all(path.is_file() for path in paths):
            return all(json.loads(path.read_text())["exit_code"] == 0 for path in paths)
        time.sleep(8)
    print(f"Timed out waiting for first batch: {state} {alpha} {beta}", flush=True)
    return False


def run(state, alpha, flow, iterations, workers, order=1, level="coarse", step=1.):
    run_script("solve.py", state, "--alpha", str(alpha), "--flow", flow, "--iterations",
               str(iterations), "--workers", str(workers), "--order", str(order),
               "--level", level, "--step", str(step))
    run_script("postprocess.py")
    if state == "C":
        run_script("wall_loads.py", "--state", "C")
        run_script("plot_cruise.py")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group",choices=("flight","cruise"))
    group = parser.parse_args().group
    if group=="flight":
        if wait_for_cases("B",8.):
            run("B",4.7,"all",230,4)
        for state in ("A","E"):
            angle = CONDITIONS[state]["alpha"]
            if wait_for_cases(state,angle):
                for axis in ("alpha","beta"):
                    run(state,angle,axis,230,4)
    elif all(wait_for_cases("C",angle,beta) for angle,beta in
             [(4.6,1.),(4.6,-1.),(3.6,0.),(5.6,0.),(4.6,0.)]):
        run_script("postprocess.py")
        run_script("wall_loads.py", "--state", "C")
        if wait_for_cases("C",8.35):
            for axis in ("alpha","beta"):
                run("C",8.35,axis,220,4)
        run("C",4.6,"all",200,5,order=2)
        run("C",4.6,"all",240,5,level="refined")


if __name__=="__main__":
    main()

