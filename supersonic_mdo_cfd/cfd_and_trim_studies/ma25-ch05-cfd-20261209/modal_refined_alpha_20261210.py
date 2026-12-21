
"""Measure refined-grid longitudinal static slopes at the cruise operating point."""
from concurrent.futures import ThreadPoolExecutor
from batch import ROOT, config, solve

base = ROOT / "cruise-h24.3-direct-refined"
alpha = float(config(base/"case.cfg")["AOA"])

def run(suffix, direction):
    changes = {"AOA": str(alpha + .4 * direction), "ITER": "1000"}
    return solve(f"modal24-fine-alpha-{suffix}",base,changes,
                 restart=base/"restart.dat",mesh=base/"fluid.su2",ranks=4)

with ThreadPoolExecutor(max_workers=2) as pool:
    jobs = [pool.submit(run,"neg",-1),pool.submit(run,"pos",1)]
    results = [job.result() for job in jobs]
raise SystemExit(int(any(results)))
