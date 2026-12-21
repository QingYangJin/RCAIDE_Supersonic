"""Compute shortlisted wing designs using the existing coarse SU2 protocol."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ma35-m02-incidence-limited-20261130"))
import study

CASES = HERE / "cases"
CASES.mkdir(exist_ok=True)
study.HERE = HERE
study.HERE = HERE
study.HERE = HERE
study.RUNS = study.exp.HERE = CASES
DESIGNS = {
    "uniform3": ((3.0, 0.0, 0.0), (3.5, 4., 4.5, 5., 5.5)),
    "outer2": ((3.0, 0.0, -1.0), (4.5,)),
    "root2p5": ((2.5, 0.5, 0.5), (4.5,)),
}


def build(x):
    folder = study.root(x)
    result = study.geom.build_design(study.FORE, *x)
    if result["status"] != "passed":
        raise ValueError(result)
    with (folder / "mesh.log").open("w", encoding="utf-8") as log:
        subprocess.run([sys.executable, "-B", __file__, "--mesh", str(folder)],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    return folder


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path)
    args = parser.parse_args()
    if args.mesh is not None:
        study.geom.build_mesh(args.mesh)
        return
    with ThreadPoolExecutor(max_workers=3) as meshers, ThreadPoolExecutor(max_workers=7) as solvers:
        jobs = {meshers.submit(build, x): (label, angles) for label, (x, angles) in DESIGNS.items()}
        solves = {}
        for job in as_completed(jobs):
            label, angles = jobs[job]
            folder = job.result()
            print(f"Mesh ready: {label}", flush=True)
            for alpha in angles:
                solves[solvers.submit(study.run_case, folder, 3.5, alpha)] = (label, alpha)
        for solved in as_completed(solves):
            record = solved.result()
            if not record["stable"]:
                print(f"Result missed force stability screen: {solves[solved]}", flush=True)


if __name__ == "__main__":
    main()

