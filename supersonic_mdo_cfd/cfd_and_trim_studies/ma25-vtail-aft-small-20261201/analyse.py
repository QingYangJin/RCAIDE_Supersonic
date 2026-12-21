"""Screen pitch loads and reduce the matched cruise pressure cases."""
import csv
import json
from pathlib import Path
import sys
import numpy as np
import trimesh
from sweep import ROOT, OLD, CG, MAC, S, B
sys.path.insert(0,str(ROOT.parent/'cst-stability-recalculation-20261129'))
import wall_loads

Q=18462.7
G=9.80665
X_REF=44.816
C_REF=34.8472212710228
PROP_MOMENT=.8
INSTALLED_THRUST=776.016
TAIL_MASS=9.93

def read_csv(path):
    with path.open(encoding='utf-8-sig',newline='') as stream:
        return list(csv.DictReader(stream,skipinitialspace=True))

def write_csv(path, rows):
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

evidence=read_json(OLD/'results.json')
current=evidence['cfd']['incidence_trim']
wb=evidence['cfd']['naked_metrics']
base_mass=evidence['candidate']['fuel']['cruise']['mass_t']
baseline=read_json(OLD/'recommended/geometry.json')['installed_surfaces']['vertical_tail']
CFZ_LIFT=wb['cx_force_ref_alpha']/wb['cl_alpha']
WING_CONTROL=.089
base_cl=evidence['cfd']['target_cl']
alpha_per_kn=1000/(Q*S*wb['cl_alpha']*np.pi/180)
component_csv=read_csv(OLD/'pressure-components.csv')
airloads=[]
for label,i in [('candidate',-16.),('incidence-adjusted',-12.5)]:
    for row in component_csv:
        if row['variant']==label and row['component']=='vtail' and float(row['beta'])==0.:
            airloads.append((1.,float(row['alpha']),i,float(row['lift_kn'])))
matrix=np.array(airloads)
tail_reg=np.linalg.lstsq(matrix[:,:3],matrix[:,3],rcond=None)[0]

def mass_and_cg(wetted,lift_x):
    tail_mass=TAIL_MASS*wetted/baseline['wetted_m2']
    mass=base_mass-TAIL_MASS+tail_mass
    cg=(base_mass*CG-TAIL_MASS*baseline['lift_x_m']+tail_mass*lift_x)/mass
    return mass,cg

def forces(row):
    vals={k:float(row[k]) for k in ('wetted','lift_x','h_area','v_area','side_x','area_m2','cant')}
    mass,cg=mass_and_cg(vals['wetted'],vals['lift_x'])
    weight=mass*G
    target=weight*1000/(Q*S)
    alpha_wb=wb['alpha']+(weight-base_mass*G)*alpha_per_kn
    mom_cg=wb['moment_mnm']+wb['cm_alpha']*C_REF*Q*S*(alpha_wb-wb['alpha'])*np.pi/180/1e6
    # Translate moment with body vertical pressure force, using the local CFz/CL slope.
    target_z=base_cl+(target-base_cl)*CFZ_LIFT
    mom_cg+=(cg-CG)*Q*S*target_z/1e6
    lever=vals['lift_x']-wb['x_neutral']
    force=1000*(-mom_cg-PROP_MOMENT-3*WING_CONTROL)/lever
    alpha=alpha_wb+force*alpha_per_kn
    normal_cl=force*1000*np.cos(np.radians(vals['cant']))/(Q*vals['h_area'])
    hr=vals['h_area']/baseline['lift_area_m2']
    ir=hr*np.cos(np.radians(35))/np.cos(np.radians(vals['cant']))
    inc=(-force-tail_reg[0]*hr-tail_reg[1]*hr*alpha)/(tail_reg[2]*ir)
    fin=read_json(OLD/'recommended/geometry.json')['installed_surfaces']['ventral_fin']
    return dict(case=row['case'],mass_t=mass,cg_m=cg,target_cl=target,
                moment_body_plus_prop_mnm=mom_cg+PROP_MOMENT,pitch_lever_m=lever,
                downforce_kn=force,normal_cl_abs=normal_cl,alpha_deg=alpha,inc_deg_screen=inc,
                vh=vals['h_area']*(vals['lift_x']-cg)/(S*MAC),
                vv=(vals['v_area']*(vals['side_x']-cg)+fin['side_area_m2']*(fin['side_x_m']-cg))/(S*B))

def pressure(folder,design):
    wall_loads.HERE=ROOT
    wall_loads.REF={'area':S,'chord':C_REF,'span':B}
    cg=design['cg_m']
    runs=[]
    components=[]
    for path in sorted((folder/'airframe'/'coarse').glob('M3.5-*/result.json')):
        result=read_json(path)
        if not result['stable']:
            continue
        a=result['alpha_deg']
        alpha=np.deg2rad(a)
        row={
            'alpha_deg':a,
            **{key:result[key] for key in ('cl','cm','cd_p','residual_drop')},
        }
        hist=read_csv(path.parent/'history.csv')[-30:]
        row['cfz']=float(np.mean([float({k.strip():v for k,v in rec.items()}['CFz']) for rec in hist]))
        row['moment_mnm']=(row['cm']*C_REF+row['cfz']*(cg-X_REF))*Q*S/1e6
        row['pressure_kn']=row['cd_p']*Q*S/1000
        runs.append(row)
        inputs=dict(mach=3.5,cg=cg,alpha=a,beta=0.,variant=folder.name,state='cruise',level='coarse',order=1)
        loads=wall_loads.integrate(path.parent,inputs)
        for part, prefixes in {'vtail':('vertical_tail',),'fins':('ventral_fin',),
                               'wing_body':('main_wing','forebody','wing_body','fuselage'),
                               'total':('total',)}.items():
            vals=[x for x in loads if x['region'].startswith(prefixes)]
            fz,fx,cm=(sum(x[k] for x in vals) for k in ('CFz_up','CFx','Cm'))
            lift=(fz*np.cos(alpha)-fx*np.sin(alpha))*Q*S/1000
            if part=='total' and abs(lift*1000/(Q*S)-result['cl'])>3e-4:
                raise ValueError('Surface load check failed')
            components.append(dict(alpha=a,part=part,lift_kn=lift,
                                   pressure_kn=(fz*np.sin(alpha)+fx*np.cos(alpha))*Q*S/1000,
                                   moment_mnm=cm*Q*S*C_REF/1e6))
    summary={}
    if len(runs)>=2:
        target=design['target_cl']
        m=[row['cl'] for row in runs]
        idx=int(np.clip(np.searchsorted(m,target),1,len(runs)-1))
        lo,hi=runs[idx-1:idx+1]
        frac=(target-lo['cl'])/(hi['cl']-lo['cl'])
        equal={k:lo[k]+frac*(hi[k]-lo[k]) for k in ('alpha_deg','moment_mnm','pressure_kn')}
        nd=X_REF-C_REF*(hi['cm']-lo['cm'])/(hi['cfz']-lo['cfz'])
        frac_common=(base_cl-lo['cl'])/(hi['cl']-lo['cl'])
        common=lo['pressure_kn']+frac_common*(hi['pressure_kn']-lo['pressure_kn'])
        flux=[]
        for part in ('vtail','fins','wing_body','total'):
            aa,bb=[v for v in components if v['part']==part and v['alpha'] in (lo['alpha_deg'],hi['alpha_deg'])]
            flux.append(dict(part=part,**{k:aa[k]+frac*(bb[k]-aa[k]) for k in ('lift_kn','pressure_kn','moment_mnm')}))
        wet=trimesh.load(folder/'airframe.stl').area
        skin=wet*Q*.00115/1000
        m_total=equal['moment_mnm']+PROP_MOMENT
        summary=dict(**equal,bracketed=bool(0.<=frac<=1.),xnp_m=nd,sm_pct=100*(nd-cg)/MAC,
                     moment_after_prop_mnm=m_total,wet_m2=wet,skin_kn=skin,
                     pressure_common_cl_kn=common,delta_pressure_at_common_cl_kn=common-current['pressure_kn'],
                     pressure_plus_skin_kn=equal['pressure_kn']+skin,
                     zero_control_thrust_margin_kn=INSTALLED_THRUST-equal['pressure_kn']-skin,
                     eq_components=flux)
    if components:
        write_csv(folder/'pressure-components.csv',components)
    return dict(runs=runs,equal_lift=summary)

if __name__=='__main__':
    trade=[forces(row) for row in read_csv(ROOT/'geometry-sweep.csv')]
    write_csv(ROOT/'pitch-sizing.csv',trade)
    cases={}
    for name in ('area-165-aft-5','area-135-aft-5'):
        result=next(x for x in trade if x['case']==name)
        cases[name]={'sizing':result,'pressure':pressure(ROOT/name,result)}
    (ROOT/'results.json').write_text(json.dumps(cases,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps(cases,indent=2,allow_nan=False))
