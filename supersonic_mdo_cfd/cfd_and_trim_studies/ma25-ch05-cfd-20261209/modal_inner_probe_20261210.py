
"""Compare the first extra physical step from identical two-level restarts."""
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from batch import MPI, SU2, ROOT, config


def one(kind):
    source = ROOT / f"cruise-h24.3-direct-{kind}-unsteady"
    target = ROOT / f"modal24-probe-{kind}-step256"
    target.mkdir()
    for name in ("fluid.su2", "restart_00254.dat", "restart_00255.dat"):
        os.link(source/name, target/name)
    cfg = config(source/"case.cfg")
    cfg.update(RESTART_SOL="YES", SOLUTION_FILENAME="restart.dat",
               RESTART_ITER="256", TIME_ITER="257", INNER_ITER="180",
               SCREEN_WRT_FREQ_INNER="1",
               SCREEN_OUTPUT="( INNER_ITER, RMS_DENSITY, LIFT, DRAG, MOMENT_X, MOMENT_Y, MOMENT_Z )")
    (target/"case.cfg").write_text("".join(f"{k}= {v}\n" for k,v in cfg.items()), encoding="ascii")
    with (target/"solver.log").open("w") as out, (target/"solver.err").open("w") as err:
        run = subprocess.run([str(MPI),"-n","2",str(SU2),"-t","1","case.cfg"],
            cwd=target, stdout=out, stderr=err, creationflags=subprocess.CREATE_NO_WINDOW)
    (target/"solver-exit.json").write_text(json.dumps({"returncode":run.returncode}), encoding="ascii")
    print(kind, run.returncode, flush=True)


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(one, ("pitch","heave","roll","yaw")))
