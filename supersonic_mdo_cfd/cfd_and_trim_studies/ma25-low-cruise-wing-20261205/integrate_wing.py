"""Integrate forces by span region at matched-lift interpolated conditions."""
from functools import lru_cache
import math
from pathlib import Path
import sys
import numpy as np
from scipy.spatial import cKDTree
from reduce_wing import HERE,OUT,PREV,BASE_PATH,TARGET,Q,S,C,XC,labels,reduce,write
sys.path.insert(0,str(OUT/'cst-stability-recalculation-20261129'))
import wall_loads as w
w.HERE=OUT
w.REF={'area':S,'chord':C,'span':54.}
@lru_cache(maxsize=4)
def lookup(src):
    with np.load(src/'tagged-source-surface.npz') as z:
        xyz=z['points'][z['triangles']].mean(axis=1)
        tags=z['regions'].astype('U30')
        wing=(tags=='main_wing')
        absy=np.abs(xyz[:,1])
        tags[wing & (absy<=10.5)]='wing_inboard'
        tags[wing & (absy>10.5)]='wing_outboard'
        for prefix in ('forebody','vertical_tail','ventral_fin'):
            tags[np.char.startswith(tags,prefix)]=prefix
        return cKDTree(xyz),tags
w.region_tree=lookup
def run():
    rows,aa,pts=reduce()
    all_rows=[]
    slopes=[]
    for r in rows:
        tag=r['tag']
        base=tag.startswith('base-')
        folder=PREV/('main-zero' if tag=='base-main' else 'check-zero') if base else HERE/tag
        src=BASE_PATH if base else folder
        lo,hi=r['lo_alpha_deg'],r['hi_alpha_deg']
        s=[]
        for alpha in (lo,hi):
            ar=folder/f'airframe/coarse/M3.5-a{alpha:+05.2f}'
            rec=w.integrate(ar,dict(mach=3.5,cg=XC,alpha=alpha,beta=0.,variant=src,state='cruise',level='coarse',order=1))
            s.append({x['region']:x for x in rec})
        f=(r['operating_alpha_deg']-lo)/(hi-lo)
        rad=math.radians(r['operating_alpha_deg'])
        for label in sorted(s[0]):
            cf_x,cf_z,cm=[(1-f)*s[0][label][k]+f*s[1][label][k] for k in ('CFx','CFz_up','Cm')]
            cn=cf_z*Q*S
            l=(-cf_x*math.sin(rad)+cf_z*math.cos(rad))*Q*S
            d=( cf_x*math.cos(rad)+cf_z*math.sin(rad))*Q*S
            m=cm*Q*S*C/1000
            dn=(s[1][label]['CFz_up']-s[0][label]['CFz_up'])*Q*S/(hi-lo)
            dm=(s[1][label]['Cm']-s[0][label]['Cm'])*Q*S*C/1000/(hi-lo)
            slopes.append(dict(tag=tag,region=label,nominal_cg_m=XC,lo_deg=lo,hi_deg=hi,
                               normal_slope_kN_per_deg=dn,pitch_slope_MNm_per_deg=dm))
            all_rows.append(dict(tag=tag,region=label,nominal_cg_m=XC,alpha_deg=r['operating_alpha_deg'],
                                 normal_kN=cn,lift_kN=l,pressure_drag_kN=d,pitch_MNm=m,
                                 closest_region_centroid_max_m=max(s[0][label]['nearest_centroid_max_m'],s[1][label]['nearest_centroid_max_m']),
                                 lift_integration_error_kN=l-r['lift_kN'] if label=='total' else None,
                                 drag_integration_error_kN=d-r['pressure_drag_kN'] if label=='total' else None,
                                 moment_integration_error_MNm=m-(r['pitch_at_55p20_MNm']-.8) if label=='total' else None))
    write('component-equal-lift.csv',all_rows)
    write('component-alpha-slopes.csv',slopes)
    print(f'Integrated {len(all_rows)} component records.')
if __name__=='__main__':
    run()
