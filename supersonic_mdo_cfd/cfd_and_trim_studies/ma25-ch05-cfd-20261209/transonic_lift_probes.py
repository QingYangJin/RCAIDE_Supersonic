from concurrent.futures import ThreadPoolExecutor
from batch import ROOT, solve

def work(item):
    base, angle = item
    return solve(f'{base}-a{angle:g}', ROOT/base,
                 {'AOA':str(angle),'ITER':'1000','CFL_NUMBER':'1.0'},
                 restart=ROOT/base/'restart.dat',ranks=3)

with ThreadPoolExecutor(max_workers=2) as workers:
    list(workers.map(work,[('m085-a250',5.5),('m120-a150',4.5)]))
