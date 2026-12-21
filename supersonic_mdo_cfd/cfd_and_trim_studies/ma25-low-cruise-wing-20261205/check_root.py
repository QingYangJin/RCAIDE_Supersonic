from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import os
import shutil
from run_wing import HERE,run
target=HERE/'check-root275'
target.mkdir(exist_ok=True)
for name in ('geometry.json','airframe.stl','tagged-source-surface.npz'):
    f=target/name
    if not f.exists():
        os.link(HERE/'root275'/name,f)
import mesh
orig=mesh.gmsh.option.setNumber
def setting(k,v):
    if k=='Mesh.OptimizeThreshold':
        v=.003
    orig(k,v)
mesh.gmsh.option.setNumber=setting
mesh.HERE=mesh.SOURCE=target
if not (target/'airframe/coarse/fluid.su2').exists():
    mesh.build('airframe','coarse',skin_decimation_error=0.)
with ThreadPoolExecutor(max_workers=2) as p:
    for r in p.map(lambda a:run(target.name,a,3,395),(4.3,4.7)):
        print(r,flush=True)
