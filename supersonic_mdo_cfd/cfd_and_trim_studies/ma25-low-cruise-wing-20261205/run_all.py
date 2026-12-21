from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess,sys
here=Path(__file__).resolve().parent
def run(tag):
    with (here/(tag+'.log')).open('w') as f:
        return tag,subprocess.run([sys.executable,'run_wing.py',tag,'--geometry'],cwd=here,stdout=f,stderr=subprocess.STDOUT).returncode
with ThreadPoolExecutor(max_workers=4) as p:
    for r in p.map(run,('outboard','graded','uniform275','root275')):
        print(r,flush=True)
