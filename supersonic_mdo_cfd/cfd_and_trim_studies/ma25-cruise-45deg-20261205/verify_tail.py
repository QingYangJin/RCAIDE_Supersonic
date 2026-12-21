"""Re-mesh the -17 degree CAD then run the direct cross-check."""
import json
from pathlib import Path
import os
import shutil
import sys

HERE=Path(__file__).resolve().parent
n = sys.argv[1] if len(sys.argv)>1 else '17'
ORIG=HERE.parent/'ma25-vtail-aft-small-20261201'/f'area-165-aft-3-inc-{n}'
DEST=HERE/f'check-inc{n}'
DEST.mkdir(exist_ok=True)
for name in ('airframe.stl','design.json','geometry.json'):
    if not (DEST/name).exists():
        shutil.copy2(ORIG/name,DEST/name)
import direct
import mesh
mesh.HERE = mesh.SOURCE = DEST
base_option = mesh.gmsh.option.setNumber
def set_option(name,value):
    base_option(name,.003 if name=='Mesh.OptimizeThreshold' else value)
mesh.gmsh.option.setNumber = set_option
if not (DEST/'airframe/coarse/fluid.su2').is_file():
    mesh.build('airframe','coarse',skin_decimation_error=.00005)
result=direct.study.run_case(DEST,3.5,4.5,430,4)
case=direct.study.case_path(DEST,3.5,4.5)
from statistics import mean
hist=direct.history(case/'history.csv')
result.update(tag=DEST.name,cfz=mean(r['CFz'] for r in hist[-30:]),warm_start=False,
              rms_rho_last=hist[-1]['rms[Rho]'],source=str(ORIG))
result['stable']=result['stable'] and result['cm_span']<=3e-4
(case/'result.json').write_text(json.dumps(result,indent=2))

