"""Conditional sealed-elevon effectiveness at two angles on the accepted airframe."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

run = Path(__file__).resolve().parent
sys.path.insert(0, str(run.parent / "ma35-m02-incidence-limited-20261130"))
import study
import control_case

study.HERE = run
case = control_case.build_control(run, -25.)
study.geom.build_mesh(case)
with ThreadPoolExecutor(max_workers=2) as pool:
    jobs = [pool.submit(study.run_case, case, 3.5, a, 320, 4) for a in (5.5, 6.5)]
    for job in jobs:
        job.result()
