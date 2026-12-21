"""Integrate pressure on each installed component and verify the sum."""
import csv
import json
from pathlib import Path
import sys
import numpy as np
import screen as s

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'cst-stability-recalculation-20261129'))
import wall_loads as w
w.HERE=ROOT
w.REF={'area':s.S,'chord':s.CREF,'span':s.B}
from validate import check
cg=check['cg']
records=[]
for variant in ('without-tail','candidate','tail-up','incidence-adjusted'):
    for result in sorted((ROOT/variant/'airframe'/'coarse').glob('M3.5-*/result.json')):
        r=s.load(result)
        if not r['stable']:
            continue
        a=r['alpha_deg']
        beta=r.get('beta_deg',0.)
        inputs=dict(mach=3.5,cg=cg,alpha=a,beta=beta,variant=variant,state='cruise',level='coarse',order=1)
        values=w.integrate(result.parent,inputs)
        theta=np.radians(a)
        groups=dict(front=('forebody_upper','forebody_transition','forebody_lower'),
                    wing=('main_wing','wing_body_fairing'),body=('fuselage',),
                    vtail=('vertical_tail_left','vertical_tail_right'),
                    fins=('ventral_fin_left','ventral_fin_right'),total=('total',))
        for label,tags in groups.items():
            rows=[row for row in values if row['region'] in tags]
            fx=sum(row['CFx'] for row in rows)
            fz=sum(row['CFz_up'] for row in rows)
            cy=sum(row['CY'] for row in rows)
            cm=sum(row['Cm'] for row in rows)
            cn=sum(row['Cn'] for row in rows)
            cl=fz*np.cos(theta)-fx*np.sin(theta)
            cd=fz*np.sin(theta)+fx*np.cos(theta)
            records.append(dict(variant=variant,alpha=a,beta=beta,component=label,lift_kn=cl*s.QS*s.S/1000,
                                drag_kn=cd*s.QS*s.S/1000,moment_mnm=cm*s.QS*s.S*s.CREF/1e6,
                                side_force_kn=cy*s.QS*s.S/1000,yaw_m_mnm=cn*s.QS*s.S*s.B/1e6,
                                cl_closure=cl-r['cl'] if label=='total' and beta==0. else None))
if records:
    s.make_csv(ROOT/'pressure-components.csv',records)
