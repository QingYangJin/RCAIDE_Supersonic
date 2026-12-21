"""Reduce current wing sweeps at fixed altitude and weight; no alpha extrapolation."""
from pathlib import Path
import csv
import json
import math
import sys
import numpy as np

HERE=Path(__file__).resolve().parent
OUT=HERE.parent
PREV=OUT/'ma25-cruise-45deg-20261205'
sys.path.insert(0,str(PREV))
from reduce_screen import QREF,TREF,LAPSE,R,G,S,W,MASS,MAC,CG0,CG_LOW,XREF,C,PROP,CF
H=24.30
Q=QREF*((TREF+1000*LAPSE*(H-26))/TREF)**(-G/(R*LAPSE))
TARGET=W/(Q*S)
XC=55.20
keys=('cl','cd_p','cm','cfz')
BASE_PATH=OUT/'ma25-cruise-altitude-trim-20261205/elevator+0.00'
labels={'base-main':'基准（主网格）','base-check':'基准（独立网格）','outboard':'只减外翼',
    'graded':'逐段减小','uniform275':'全翼 +2.75°','root275':'只减翼根','check-outboard':'只减外翼（复核）',
    'check-graded':'逐段减小（复核）','check-uniform275':'全翼 +2.75°（复核）','check-root275':'只减翼根（复核）'}
def geo(folder):
    with np.load(folder/'tagged-source-surface.npz') as a:
        p=a['points'][a['triangles']]
        n=np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0])/2
        wing=a['regions']=='main_wing'
        return np.linalg.norm(n,axis=1).sum(),np.abs(n[wing,2]).sum()/2
def read(root):
    values=[]
    for f in sorted(root.glob('airframe/coarse/*/result.json')):
        v=json.loads(f.read_text())
        if (v.get('stable') and v.get('exit_code')==0 and all(k in v for k in keys)
            and max(v.get(k,1) for k in ('cl_span','cm_span','cd_span'))<=3e-4):
            values.append(v)
    return sorted(values,key=lambda v:v['alpha_deg'])
def brackets(samples, key, val):
    return next(((a,b) for a,b in zip(samples,samples[1:]) if a[key] <= val <= b[key]),None)
def write(path,rows):
    if not rows:
        return
    with (HERE/path).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader()
        w.writerows(rows)
def eval_at(t,wet,cl,cd,cm,cfz,alpha,neutral):
    qs=Q*S
    normal=qs*cfz
    m0=qs*cm*C/1000+PROP
    cg=XREF-1000*m0/normal
    aero_m_at_nom=m0+(XC-XREF)*normal/1000
    m_at_limit=m0+(CG0-XREF)*normal/1000
    tank=(CG0-cg)*MASS/18.5
    dp=qs*cd
    ds=Q*CF*wet
    return dict(operating_alpha_deg=alpha,cl=cl,cd_pressure=cd,cm_reference=cm,cfz=cfz,
                lift_kN=cl*qs,normal_kN=normal,pitch_at_55p20_MNm=aero_m_at_nom,pitch_at_cg_aft_limit_MNm=m_at_limit,
                prop_pitch_required_at_cg_aft_limit_MNm=PROP-m_at_limit,
                trim_cg_m=cg,trim_cg_in_fuel_envelope=CG_LOW<=cg<=CG0,
                rear_to_middle_t=tank if 0<=tank<=34.1 else None,
                pressure_drag_kN=dp,skin_drag_kN=ds,total_drag_kN=dp+ds,
                l_over_d=cl*qs/(dp+ds),neutral_m=neutral,static_margin_at_55p20_pct=100*(neutral-XC)/MAC,
                static_margin_when_cg_trimmed_pct=100*(neutral-cg)/MAC,
                minimum_static_margin_in_fuel_envelope_pct=100*(neutral-CG0)/MAC,
                cg_at_5pct_m=neutral-.05*MAC, cg_at_3pct_m=neutral-.03*MAC)
def reduce():
    tags=list(labels)
    roots=dict.fromkeys(tags)
    for k in roots:
        roots[k]=PREV/('main-zero' if k=='base-main' else 'check-zero') if k.startswith('base-') else HERE/k
    out=[]
    pts=[]
    at45=[]
    alpha_factors=[]
    base_wet,base_area=geo(BASE_PATH)
    for tag,root in roots.items():
        samples=read(root)
        if not samples:
            continue
        d=json.loads((root/'geometry.json').read_text()) if not tag.startswith('base-') else {}
        iroot,ikink,itip,_=d.get('wing_local_incidence_deg',[3.]*4)
        wet,area=geo(root if not tag.startswith('base-') else BASE_PATH)
        meta=dict(tag=tag,root_deg=iroot,kink_deg=ikink,tip_deg=itip,max_local_inc_deg=max(map(abs,(iroot,ikink,itip))),
                  wet_m2=wet,projected_wing_m2=area,projected_wing_change_pct=100*(area-base_area)/base_area)
        for s in samples:
            pts.append(dict(**meta,**{k:s[k] for k in (*keys,'alpha_deg','residual_drop','cl_span','cd_span','cm_span')}))
        for mode,key,val,dest in [('equal_lift','cl',TARGET,out),('fixed_alpha','alpha_deg',4.5,at45)]:
            bounds=brackets(samples,key,val)
            if bounds is None:
                continue
            a,b=bounds
            f=(val-a[key])/(b[key]-a[key])
            cc,cd,cm,cfz=[a[k]+f*(b[k]-a[k]) for k in keys]
            alpha=a['alpha_deg']+f*(b['alpha_deg']-a['alpha_deg'])
            neutral=XREF-C*(b['cm']-a['cm'])/(b['cfz']-a['cfz'])
            r=dict(**meta,mode=mode,h_km=H,q_kpa=Q,cl_required=TARGET,lo_alpha_deg=a['alpha_deg'],hi_alpha_deg=b['alpha_deg'],
                   **eval_at(tag,wet,cc,cd,cm,cfz,alpha,neutral))
            r['meets_4_to_5deg']=4.<=alpha<=5. and mode=='equal_lift'
            r['static_margin_meets_3_to_5']=3.<=r['static_margin_when_cg_trimmed_pct']<=5.
            r['lift_residual_kN']=r['lift_kN']-W
            dest.append(r)
    baseline=next((r for r in out if r['tag']=='base-main'),None)
    check=next((r for r in out if r['tag']=='base-check'),None)
    for r in out:
        if baseline and check:
            r['drag_delta_vs_base_main_kN']=r['total_drag_kN']-baseline['total_drag_kN']
            r['drag_delta_vs_base_check_kN']=r['total_drag_kN']-check['total_drag_kN']
            paired=baseline if r['tag']=='base-main' or r['tag'].startswith('check-') else check
            r['comparison_baseline']=paired['tag']
            for name,field in [('alpha','operating_alpha_deg'),('drag','total_drag_kN'),
                               ('moment','pitch_at_55p20_MNm'),('neutral','neutral_m'),
                               ('static_margin','static_margin_at_55p20_pct')]:
                r['paired_delta_'+name]=r[field]-paired[field]
    write('equal-lift.csv',out)
    write('fixed-4p5.csv',at45)
    write('direct-wing-polars.csv',pts)
    (HERE/'screen.json').write_text(json.dumps(dict(height_km=H,target_cl=TARGET,q_kpa=Q,rows=out),indent=2))
    print(f'Altitude={H} km, q={Q:.5f} kPa, CL={TARGET:.6f}')
    for r in out:
        print(r['tag'],*[f'{r[k]:.4g}' for k in ('operating_alpha_deg','total_drag_kN','pitch_at_55p20_MNm','trim_cg_m','neutral_m','static_margin_when_cg_trimmed_pct')])
    return out,at45,pts
if __name__=='__main__':
    reduce()

