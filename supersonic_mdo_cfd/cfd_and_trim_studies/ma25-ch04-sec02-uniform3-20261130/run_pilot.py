from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import os
import sys

root = Path(__file__).resolve().parents[4]
outputs = root / "Softwares/RCAIDE/outputs"
approved = outputs / "ma35-wing-incidence-cap3-20261130/cases/fore-0.5_wing+3.0"
run = outputs / "ma25-ch04-sec02-uniform3-20261130"
sys.path.insert(0, str(outputs / "ma35-m02-incidence-limited-20261130"))
import study

study.HERE = run
source_grid = approved / "with-v-tail/coarse/fluid.su2"
pilot_grid = run / "with-v-tail/coarse/fluid.su2"
assert sha256(source_grid.read_bytes()).hexdigest() == "ec3d3aa119e2f85e60d2e7c756f9abbd996fdd8f456450549827e9996477a407"
pilot_grid.parent.mkdir(parents=True, exist_ok=True)
if not pilot_grid.exists():
    os.link(source_grid, pilot_grid)
assert os.path.samefile(source_grid, pilot_grid)
warm = pilot_grid.parent / "M3.5-a+4.50"
warm.mkdir(exist_ok=True)
warm_src = source_grid.parent / "M3.5-a+4.50/restart.dat"
if not (warm / "restart.dat").exists():
    os.link(warm_src, warm / "restart.dat")
with ThreadPoolExecutor(max_workers=4) as pool:
    jobs = [pool.submit(study.run_case, run, 3.5, a, 300, 4) for a in (-3., -2., 0.)]
    jobs.append(pool.submit(study.run_case, run, 3.5, 4.5, 350, 4, "coarse", True))
    for job in jobs:
        job.result()
