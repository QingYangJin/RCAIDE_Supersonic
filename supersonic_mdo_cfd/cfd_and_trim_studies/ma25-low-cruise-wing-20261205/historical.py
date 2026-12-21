"""Compare historical one-angle wing changes at matched lift with their own baseline."""
from pathlib import Path
import csv
from reduce_wing import Q,S,write
p=Path(__file__).resolve().parent.parent/'ma35-wing-incidence-cap3-20261130/direct-results.csv'
with p.open(encoding='utf-8-sig') as f:
    rows=list(csv.DictReader(f))
base=sorted([r for r in rows if r['candidate']=='uniform3'],key=lambda r:float(r['cl']))
output=[]
for p in rows:
    if p['candidate']=='uniform3':
        continue
    cl=float(p['cl'])
    a,b=next((a,b) for a,b in zip(base,base[1:]) if float(a['cl'])<=cl<=float(b['cl']))
    t=(cl-float(a['cl']))/(float(b['cl'])-float(a['cl']))
    cbase=(1-t)*float(a['cd_p'])+t*float(b['cd_p'])
    delta=float(p['cd_p'])-cbase
    output.append(dict(tag=p['candidate'],target_cl_historical=cl,candidate_alpha_deg=4.5,
                  baseline_alpha_deg=(1-t)*float(a['alpha_deg'])+t*float(b['alpha_deg']),
                  cd_candidate=float(p['cd_p']),cd_baseline=cbase,delta_cd_pressure=delta,
                  scale_only_delta_drag_at_current_q_kN=delta*Q*S))
write('historical-matched-lift.csv',output)
