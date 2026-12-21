from __future__ import annotations

import argparse
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from reduce import ROOT, config, read_case

MPI = Path("C:/Program Files/Microsoft MPI/Bin/mpiexec.exe")
SU2 = Path("D:/Program Files/CFD/SU2-v8.5.0-win64-mpi/win64-mpi/bin/SU2_CFD.exe")
SOURCE = ROOT.parent / "ma25-tail-trim-drag-20261207" / "tail-plus-1deg-outer-washout" / "airframe" / "coarse"
RANKS = 5
ITERATIONS = 1000


def solve(name, source, changes, *, restart=None, mesh=None, ranks=RANKS):
    target = ROOT / name
    target.mkdir(exist_ok=False)
    os.link(mesh or SOURCE / "fluid.su2", target / "fluid.su2")
    settings = config(source / "case.cfg")
    settings.update(MESH_FILENAME="fluid.su2", ITER=str(ITERATIONS), RESTART_SOL="NO")
    if restart is not None:
        os.link(restart, target / "input.dat")
        settings.update(RESTART_SOL="YES", SOLUTION_FILENAME="input.dat")
    settings.update(changes)
    if settings.get("TIME_DOMAIN") == "YES":
        settings.pop("ITER", None)
    (target / "case.cfg").write_text(
        "".join(f"{key}= {value}\n" for key, value in settings.items()), encoding="ascii")
    print("START", name, flush=True)
    with (target / "solver.log").open("w") as stdout, (target / "solver.err").open("w") as stderr:
        proc = subprocess.run([str(MPI), "-n", str(ranks), str(SU2), "-t", "1", "case.cfg"],
                              cwd=target, stdout=stdout, stderr=stderr,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    receipt = target / "solver-exit.json"
    receipt.write_text(json.dumps({"returncode": proc.returncode}) + "\n", encoding="ascii")
    state = read_case(target)
    print("DONE", name, proc.returncode, state["state"], state["iterations"], flush=True)
    return proc.returncode


def move_case(base_name, axis, sign, step):
    design = ROOT / base_name
    settings = config(design / "case.cfg")
    source_result = read_case(design)
    if source_result["state"] != "PASSED_WINDOW":
        print("HOLD", base_name, source_result["state"], flush=True)
        return
    key = dict(alpha="AOA", beta="SIDESLIP_ANGLE", mach="MACH_NUMBER")[axis]
    solve(f"{base_name}-{axis}{sign:+d}", design,
          {key: f"{float(settings[key])+sign*step:.8f}"},
          restart=design / "restart.dat")


def solve_with_restart(name, source, changes):
    return solve(name, source, changes, restart=source / "restart.dat")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--lower-alpha", action="store_true")
    ap.add_argument("--wait-then-static", action="store_true")
    args = ap.parse_args()
    if args.lower_alpha:
        solve("m350-a380", ROOT / "m350-a463", {"AOA": "3.8"},
              restart=SOURCE / "M3.5-a+3.80" / "restart.dat", ranks=3)
    if args.wait_then_static:
        import time
        from reduce import reduce_cruise
        import json

        baseline_names = ("m0288-a500", "m0319-a200", "m085-a250", "m120-a150",
                          "m350-a380", "m350-a463", "m350-a550", "m350-a630")
        for _ in range(360):
            ready = True
            for name in baseline_names:
                folder = ROOT / name
                try:
                    message = (folder / "solver.log").read_text(errors="replace")
                except OSError:
                    ready = False
                    break
                if ("Exit Success (SU2_CFD)" not in message
                        and "MPI_ABORT" not in message and "Error in" not in message):
                    ready = False
                    break
            if ready:
                break
            time.sleep(15)
        records = [read_case(ROOT / name) for name in baseline_names]
        mass = json.loads((ROOT.parent / "ma25-cg-static-recheck-20261207" /
                           "复算结果.json").read_text(encoding="utf-8-sig"))
        tasks = [(move_case, (base, axis, sign, step))
                 for base in baseline_names[:4]
                 for axis, step in (("alpha", .5), ("beta", 1.), ("mach", .02))
                 for sign in (-1, 1)]
        for lift in reduce_cruise(records, mass):
            if lift["state"] == "INTERPOLATED_LIFT_ONLY":
                alpha = lift["alpha_deg"]
                nearest = min((lift["lo"], lift["hi"]), key=lambda name:
                              abs(read_case(ROOT / name)["alpha_deg"] - alpha))
                source = ROOT / nearest
                name = f"m350-h{lift['altitude_km']:04.1f}-lift"
                tasks.insert(0, (solve_with_restart, (name, source, {"AOA": str(alpha)})))
                print("LIFT POINT", name, alpha, "conditional pitch",
                      lift["pitch_residual_mnm"], flush=True)
        with ThreadPoolExecutor(max_workers=5) as pool:
            for result in pool.map(lambda x: x[0](*x[1]), tasks):
                pass
        subprocess.run([os.sys.executable, "-B", str(ROOT / "reduce.py")], check=True)

