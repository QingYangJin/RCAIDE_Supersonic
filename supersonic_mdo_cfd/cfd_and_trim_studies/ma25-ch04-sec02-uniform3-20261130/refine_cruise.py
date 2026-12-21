from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from hashlib import sha256
import sys, os

run = Path(__file__).resolve().parent
outputs = run.parent
source = outputs / "ma35-wing-incidence-cap3-20261130/cases/fore-0.5_wing+3.0"
sys.path.insert(0, str(outputs / "ma35-m02-incidence-limited-20261130"))
import study

study.HERE = run
for name in ("with-v-tail.stl", "tagged-source-surface.npz", "geometry.json"):
    dst = run / name
    if not dst.exists():
        os.link(source / name, dst)
    assert sha256(dst.read_bytes()).digest() == sha256((source / name).read_bytes()).digest()

study.geom.build_mesh(run, "refined")
with ThreadPoolExecutor(max_workers=3) as pool:
    work = [pool.submit(study.run_case, run, 3.5, a, 350, 8, "refined") for a in (4., 4.5, 5.)]
    for job in work:
        job.result()
