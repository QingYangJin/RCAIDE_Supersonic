import csv
import json
from pressure_check import *
study.HERE=HERE
for folder in sorted((HERE/'without-tail'/'airframe'/'coarse').glob('M3.5-*')):
    r=dict(mach=3.5,alpha_deg=float(folder.name.split('a')[1]),iter_limit=280,exit_code=0,
           stable=False,mesh='coarse',order=1,case=str(folder.relative_to(HERE)))
    study.read_history(folder/'history.csv',r,True)
    (folder/'result.json').write_text(json.dumps(r,indent=2))
    print(r)
