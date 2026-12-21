from concurrent.futures import ThreadPoolExecutor
from batch import ROOT, solve

def work(name):
    base=ROOT/name
    return solve(name+'-continued', base, {'ITER':'850','CFL_NUMBER':'1.0','LINEAR_SOLVER_ITER':'12'}, restart=base/'restart.dat', ranks=4)

with ThreadPoolExecutor(max_workers=2) as pool:
    list(pool.map(work, ('m085-a250','m120-a150')))
