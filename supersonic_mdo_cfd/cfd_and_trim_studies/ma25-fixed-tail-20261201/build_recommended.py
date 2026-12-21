"""Generate the recommended interpolated geometry and its preliminary low-speed cases."""
import json
from geometry_build import HERE,build,design_surfaces
import screen as s
from validate import p, check
r=s.load(HERE/'screen.json')
i=check.get('incidence_trim')
if not i or not 0<=i['fraction']<=1:
    raise RuntimeError('The measured incidence pair does not bracket zero trim.')
d={**r['candidate'],'incidence':round(i['incidence_deg'],2)}
folder=HERE/'recommended'
build(folder,design_surfaces(d))
low=[]
for label,state in s.STAGES.items():
    if label=='cruise':
        continue
    f=p['fuel'][label]
    for title,e in zip(('min','max'),f['design']):
        low.append(dict(stage=label,cg_case=title,**s.solve(d,label,e['cg'],f['mass_t'])))
s.make_csv(folder/'preliminary-cases.csv',low)
(folder/'design.json').write_text(json.dumps(d,indent=2),encoding='utf-8')
print(d)
