from dataclasses import replace
import json
from pathlib import Path
import sys
import numpy as np

ROOT=Path(__file__).resolve().parent
OLD=ROOT.parent/'ma25-fixed-tail-20261201'
sys.path.insert(0,str(OLD))
from geometry_build import build,design_surfaces
from screen import make_csv

baseline=json.loads((OLD/'recommended/design.json').read_text(encoding='utf-8'))
CG=55.295331161883
S=1200.
B=53.9602565
MAC=34.79946436537119

def sample(folder,dx,area,cant,incidence):
    k=np.sqrt(area/270.7788)
    d=dict(baseline,x_v=baseline['x_v']+dx,span=baseline['span']*k,
           chord=baseline['chord']*k,cant=cant,incidence=incidence)
    v,f=design_surfaces(d)
    v=replace(v,leading_x_m=tuple(k*x for x in v.leading_x_m))
    geometry=build(folder,(v,f))
    record=dict(d,dx=dx,area_m2=area)
    (folder/'design.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    h=geometry['installed_surfaces']['vertical_tail']
    fin=geometry['installed_surfaces']['ventral_fin']
    return dict(**record, tail_tailmost=h['bounds_m'][1][0],
                lift_x=h['lift_x_m'],side_x=h['side_x_m'],h_area=h['lift_area_m2'],
                v_area=h['side_area_m2'], wetted=h['wetted_m2'],
                vh=h['lift_area_m2']*(h['lift_x_m']-CG)/(S*MAC),
                vv=(h['side_area_m2']*(h['side_x_m']-CG)+fin['side_area_m2']*(fin['side_x_m']-CG))/(S*B),
                allowed=h['bounds_m'][1][0]<=90.,
                max_root_extension=geometry['root_checks']['vertical_tail']['max_root_extension_m'])

if __name__=='__main__':
    rows=[]
    for dx in (0,1,2,3,4,5):
        for area,cant,inc in ((270.7788,35.,-13.33),(165.,44.,-19.),(135.,48.,-24.)):
            folder=ROOT/f'area-{area:.0f}-aft-{dx:d}'
            try:
                row=sample(folder,dx,area,cant,inc)
                print(folder.name,row['h_area'],row['lift_x'],row['tail_tailmost'],flush=True)
                rows.append(dict(case=folder.name,**row))
            except ValueError as exc:
                print(folder.name,exc,flush=True)
    make_csv(ROOT/'geometry-sweep.csv',rows)

