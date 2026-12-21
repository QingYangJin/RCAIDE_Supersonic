import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
sys.path.insert(0, "Softwares/RCAIDE/outputs/ma35-wing-incidence-cap3-20261130")
import run_candidates as candidates

# The first design is the screening minimum-pressure-drag nominal-lift point.
# The second quantifies retaining the earlier two-degree wing-root limit.
with ThreadPoolExecutor(max_workers=2) as pool, ThreadPoolExecutor(max_workers=2) as solvers:
    tasks = {pool.submit(candidates.build, x): x for x in ((3., 0., -.2), (2., 1., 1.))}
    runs = []
    for task in as_completed(tasks):
        folder = task.result()
        runs.append(solvers.submit(candidates.study.run_case, folder, 3.5, 4.5))
    for run in as_completed(runs):
        if not run.result()["stable"]:
            raise RuntimeError(run.result())

