from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import sys

output = Path(__file__).resolve().parent
outputs = output.parent
source = outputs / "ma25-ch04-sec02-uniform3-20261130"
geometry_input = output / "control-input"
geometry_input.mkdir(exist_ok=True)
for filename in ("geometry.json", "tagged-source-surface.npz"):
    if not (geometry_input / filename).exists():
        shutil.copy2(source / filename, geometry_input / filename)
directories = [
    outputs / "ma35-m02-incidence-limited-20261130",
    outputs / "ma35-cst-exposed-wing-20261129" / "forebody-wing-incidence",
]
sys.path[:0] = list(map(str, directories))
import study
import control_case

study.HERE = output
angle = float(sys.argv[1])
root = control_case.build_control(geometry_input, -angle)
study.geom.build_mesh(root)
with ThreadPoolExecutor(max_workers=2) as pool:
    jobs = [pool.submit(study.run_case, root, 3.5, a, 300, 5) for a in (4.5, 5.0)]
    for job in jobs:
        job.result()
